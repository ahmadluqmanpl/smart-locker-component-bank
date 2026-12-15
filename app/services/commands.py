"""Staff-issued one-shot controller commands: open the bay, tare or calibrate.

These exist for the case the RFID reader cannot be used: a verified staff member
opens the bay from the portal instead. A command is delivered once on a status
reply, expires quickly, and the controller reports the outcome back.
"""
from datetime import timedelta
import math
from uuid import uuid4

from app.extensions import db
from app.models import AuditEvent, DevicePresence, Locker, LockerCommand, User
from app.services.maintenance import active_bays, current, recently_locked
from app.services.presence import utc

COMMAND_TTL = timedelta(seconds=15)
KINDS = ('open', 'tare', 'calibrate')


def outstanding(device_id, clock):
    command = db.session.get(LockerCommand, device_id)
    return command if current(command, clock) else None


def _queue(actor, device_id, locker, kind, clock, grams=None):
    device = db.session.get(DevicePresence, device_id)
    if not recently_locked(device, locker, clock):
        raise ValueError('The bay must report a fresh, closed reading before a command is queued.')
    if device.fault is True or device.halted is True:
        raise ValueError('Clear the controller fault before issuing commands.')
    if locker.id in active_bays():
        raise ValueError('The bay has an active access session.')
    pending = outstanding(device_id, clock)
    if pending is not None:
        raise ValueError('A controller command is already pending for this device.')
    command = db.session.get(LockerCommand, device_id)
    if command is None:
        command = LockerCommand(device_id=device_id)
        db.session.add(command)
    command.kind, command.locker_id, command.grams = kind, locker.id, grams
    command.requested_by_id = actor.id
    command.token, command.expires_at, command.delivered_at = uuid4(), clock + COMMAND_TTL, None
    db.session.add(AuditEvent(actor_id=actor.id, device_id=device_id,
        action='CONTROLLER_COMMAND_' + kind.upper(), entity_type='locker', entity_reference=locker.code,
        details={'grams': grams} if grams is not None else {}))
    return command


def queue_open(actor, device_id, locker, clock):
    return _queue(actor, device_id, locker, 'open', clock)


def queue_tare(actor, device_id, locker, clock):
    return _queue(actor, device_id, locker, 'tare', clock)


def queue_calibrate(actor, device_id, locker, clock, grams):
    if not 0 < grams <= 5000:
        raise ValueError('Enter a known mass between 1 and 5000 grams.')
    return _queue(actor, device_id, locker, 'calibrate', clock, grams)


def deliver(payload, result, clock):
    """Attach the outstanding command to a status reply; drop it when stale."""
    command = db.session.get(LockerCommand, payload['device_id'])
    if command is None:
        return
    if payload['boot'] or clock >= utc(command.expires_at):
        db.session.delete(command)
        return
    if command.delivered_at is not None:
        return
    locker = db.session.get(Locker, command.locker_id)
    if locker is None:
        db.session.delete(command)
        return
    # Safety can change while a command waits for the next heartbeat: deliver only
    # when this very report shows a healthy, closed, idle bay, as the queue check did.
    if (payload.get('fault') is not False or payload.get('halted') is not False
            or payload['doors'].get(locker.code) != 'CLOSED'
            or locker.inspection_fault or locker.id in active_bays()):
        db.session.delete(command)
        return
    command.delivered_at = clock
    result.update(command_token=str(command.token), command_kind=command.kind, command_locker_id=locker.code)
    if command.grams is not None:
        result['command_grams'] = command.grams


def acknowledge(payload, clock):
    """Consume the controller's report for the delivered command."""
    token = payload.get('command_token')
    if not token:
        return
    command = db.session.get(LockerCommand, payload['device_id'])
    if command is None or str(command.token) != token or command.delivered_at is None:
        return
    locker = db.session.get(Locker, command.locker_id)
    kind, ok = command.kind, payload.get('command_ok') is True
    factor = payload.get('cal_factor')
    if (ok and kind == 'calibrate' and type(factor) in (int, float)
            and math.isfinite(factor) and factor != 0):
        locker.cal_factor = float(factor)
    if locker is not None:
        db.session.add(AuditEvent(actor_id=command.requested_by_id, device_id=payload['device_id'],
            action='CONTROLLER_COMMAND_RESULT', entity_type='locker', entity_reference=locker.code,
            details={'kind': kind, 'ok': ok, 'cal_factor': locker and locker.cal_factor}, created_at=clock))
    if ok and kind == 'open' and locker is not None:
        # The controller runs a portal open as the same "anytime" maintenance cycle as a
        # staff card tap and reports its OPEN/CLOSED observations under
        # maintenance_access_id = command token. Record that maintenance access here so
        # maintenance_observation() matches the cycle instead of flagging a breach.
        from app.esp32 import record_maintenance
        requester = db.session.get(User, command.requested_by_id)
        record_maintenance(payload['device_id'], str(command.token), requester, locker.state.value,
                           'online', clock, portal=True)
    db.session.delete(command)
