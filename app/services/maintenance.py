"""Supervised inspection clearance; never changes an access cycle or stock."""
from datetime import timedelta
from uuid import uuid4

from app.extensions import db
from app.models import (AccessSession, AccessState, AuditEvent, DevicePresence, DoorState, LockerFaultClearance,
                        Role, User)
from app.services.presence import fresh, utc
from app.services.security import eligible

COMMAND_TTL = timedelta(seconds=45)


def staff_cards():
    return db.session.execute(db.select(User).where(User.role == Role.STAFF,
        User.is_active.is_(True), User.email_verified_at.is_not(None), User.rfid_uid.is_not(None))
        .order_by(User.rfid_uid)).scalars().all()


def active_bays():
    return set(db.session.scalars(db.select(AccessSession.locker_id).where(
        AccessSession.state.in_((AccessState.AUTHORIZED, AccessState.OPENED)))))


def current(command, clock):
    return command is not None and clock < utc(command.expires_at)


def recently_locked(device, locker, clock):
    return (device is not None and fresh(device.last_status_at, clock) and
            locker.observed_at == device.last_status_at and locker.observed_door_state == DoorState.CLOSED)


def can_queue(device, locker, command, active, clock):
    return (recently_locked(device, locker, clock) and (device.fault is True or device.halted is True)
            and locker.id not in active and not current(command, clock))


def queue(actor, device_id, locker, clock):
    device = db.session.get(DevicePresence, device_id)
    command = db.session.get(LockerFaultClearance, device_id)
    if not can_queue(device, locker, command, active_bays(), clock):
        raise ValueError('Cannot request controller clearance: a fresh locked, faulted bay with no active session or clearance is required.')
    if command is None:
        command = LockerFaultClearance(device_id=device_id)
        db.session.add(command)
    command.locker_id, command.requested_by_id = locker.id, actor.id
    command.token, command.expires_at, command.delivered_at = uuid4(), clock + COMMAND_TTL, None
    # Block new authorizations while awaiting a confirmed clean snapshot.
    locker.inspection_fault, locker.door_state = True, DoorState.UNKNOWN
    db.session.add(AuditEvent(actor_id=actor.id, device_id=device_id, action='REQUEST_CONTROLLER_FAULT_CLEARANCE',
        entity_type='locker', entity_reference=locker.code, details={}))


def acknowledge_recorded(payload, result):
    receipt_id = payload.get('maintenance_clearance_id')
    if receipt_id and db.session.scalar(db.select(AuditEvent.id).filter_by(device_id=payload['device_id'],
            action='MAINTENANCE_FAULT_CLEARED', entity_type='maintenance_clearance', entity_reference=receipt_id).limit(1)):
        result['maintenance_clearance_id'] = receipt_id
        return True
    return False


def acknowledge_physical(payload, result, observed, staff, clock):
    uid = payload.get('maintenance_cleared_uid')
    if uid is None or acknowledge_recorded(payload, result):
        return
    device_id = payload['device_id']
    receipt_id = payload.get('maintenance_clearance_id')
    actor = next((user for user in staff if user.rfid_uid == uid), None)
    # A maintenance receipt does not carry a bay code. Only accept when the reported
    # physical bay is unambiguous; unpopulated slots report UNKNOWN.
    known_bays = [entry for entry in observed if entry[1] != 'UNKNOWN']
    if actor is None or len(known_bays) != 1 or payload.get('fault') is not False or payload.get('halted') is not False:
        return
    locker, state, sessions = known_bays[0]
    if state != 'CLOSED' or sessions:
        return
    locker.inspection_fault, locker.door_state = False, DoorState.CLOSED
    db.session.add(AuditEvent(actor_id=actor.id, device_id=device_id, action='MAINTENANCE_FAULT_CLEARED',
        entity_type='maintenance_clearance' if receipt_id else 'locker', entity_reference=receipt_id or locker.code,
        details={'locker': locker.code}, created_at=clock))
    if receipt_id:
        result['maintenance_clearance_id'] = receipt_id


def update_command(payload, result, observed, clock):
    device_id = payload['device_id']
    command = db.session.get(LockerFaultClearance, device_id)
    if command is None:
        return
    if not current(command, clock) or payload['boot']:
        db.session.delete(command)
        return
    target = next((entry for entry in observed if entry[0].id == command.locker_id), None)
    if not target:
        return
    locker, state, sessions = target
    if state != 'CLOSED' or sessions:
        db.session.delete(command)
        return
    faulted = payload.get('fault') is True or payload.get('halted') is True
    clean = payload.get('fault') is False and payload.get('halted') is False
    if clean:
        if command.delivered_at is not None:
            locker.inspection_fault, locker.door_state = False, DoorState.CLOSED
            db.session.add(AuditEvent(actor_id=command.requested_by_id, device_id=device_id,
                action='CLEAR_LOCKER_INSPECTION', entity_type='locker', entity_reference=locker.code,
                details={'method': 'supervised_controller'}))
        db.session.delete(command)
    elif faulted and command.delivered_at is None:
        requester = db.session.get(User, command.requested_by_id)
        if not eligible(requester) or requester.role != Role.STAFF:
            db.session.delete(command)
            return
        command.delivered_at = clock
        result.update(clear_fault_token=str(command.token), clear_fault_locker_id=locker.code)
