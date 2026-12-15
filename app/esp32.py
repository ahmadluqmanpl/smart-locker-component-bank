"""Authenticated, bounded, replay-safe device API."""
import hashlib
import hmac
import json
import math
import threading
import time
from uuid import UUID
from flask import Blueprint, current_app, request, jsonify
from sqlalchemy import text
from werkzeug.exceptions import HTTPException
from app.extensions import db
from app.models import *
from app.services import commands, hardware, maintenance, rfid, rfid_enrollment

bp = Blueprint('esp32', __name__, url_prefix='/api/esp32')


class APIError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code


def error(status, code):
    return jsonify(ok=False, error=dict(code=code, message='Device request could not be processed', retryable=status in (429, 503))), status


def uuid(value):
    if not isinstance(value, str):
        raise ValueError()
    return UUID(value)


STAFF_CACHE_BYTES = 3400
STATUS_RESPONSE_BYTES = 8192
BENCH_BAY = 'L01'
MAINTENANCE_ACTION = 'STAFF_MAINTENANCE_UNLOCK'
MAX_MAINTENANCE_RECEIPTS = 8


def status_response(result, status):
    response = jsonify(result)
    if 'staff_uids' in result and response.calculate_content_length() > STATUS_RESPONSE_BYTES:
        response = jsonify({key: value for key, value in result.items() if key != 'staff_uids'})
    response.cache_control.no_store = True
    return response, status


def with_staff_uids(result, staff):
    uids = [user.rfid_uid for user in staff]
    # Firmware needs a trailing newline per UID and one byte for the NUL.
    if sum(len(uid) + 1 for uid in uids) < STAFF_CACHE_BYTES:
        result['staff_uids'] = uids
    return result


def init_api(app):
    app.register_blueprint(bp)
    app.extensions['csrf'].exempt(bp)
    app.extensions['esp32_rate'] = (threading.Lock(), [])


@bp.before_request
def guard():
    key = current_app.config['ESP32_API_KEY']
    if not key or not hmac.compare_digest(request.headers.get('X-API-Key', '').encode(), key.encode()):
        raise APIError(401, 'UNAUTHORIZED')
    request.max_content_length = current_app.config['ESP32_MAX_BODY_BYTES']
    if request.content_length and request.content_length > request.max_content_length:
        raise APIError(413, 'BODY_TOO_LARGE')
    if request.mimetype != 'application/json':
        raise APIError(415, 'JSON_REQUIRED')
    lock, bucket = current_app.extensions['esp32_rate']
    with lock:
        clock = time.monotonic()
        bucket[:] = [t for t in bucket if clock - t < 60]
        if len(bucket) >= current_app.config['ESP32_RATE_LIMIT']:
            raise APIError(429, 'RATE_LIMITED')
        bucket.append(clock)


@bp.errorhandler(Exception)
def failure(exc):
    db.session.rollback()
    if isinstance(exc, APIError):
        return error(exc.status, exc.code)
    if isinstance(exc, HTTPException):
        return error(exc.code, 'INVALID_REQUEST')
    if isinstance(exc, (ValueError, TypeError, KeyError)):
        return error(400, 'INVALID_PAYLOAD')
    current_app.logger.error('Device API failure: %s', type(exc).__name__)
    return error(503, 'SERVICE_UNAVAILABLE')


def normalize_uid(uid):
    normalized = rfid.normalize_uid(uid)
    if not normalized:
        raise ValueError()
    return normalized


def validate(payload, endpoint):
    fields = {'event_id', 'device_id'} | {'rfid-scan': {'uid'}, 'door-event': {'access_session_id', 'locker_id', 'state', 'sequence'}, 'status': {'boot', 'doors'}}[endpoint]
    optional = {'fault', 'halted', 'maintenance_cleared_uid', 'maintenance_clearance_id', 'weight_warning',
                'offline_maintenance_receipts', 'maintenance_access_id', 'command_token', 'command_kind',
                'command_ok', 'cal_factor'} if endpoint == 'status' else (
                     {'locker_id'} if endpoint == 'rfid-scan' else set())
    if not isinstance(payload, dict) or not fields <= payload.keys() <= fields | optional:
        raise ValueError()
    uuid(payload['event_id'])
    if payload['device_id'] != current_app.config['ESP32_DEVICE_ID']:
        raise APIError(401, 'UNAUTHORIZED_DEVICE')
    if endpoint == 'rfid-scan':
        if payload.get('locker_id', rfid_enrollment.reader_code()) != rfid_enrollment.reader_code():
            raise ValueError()
    elif endpoint == 'door-event':
        uuid(payload['access_session_id'])
        if payload['state'] not in ('OPEN', 'CLOSED') or type(payload['sequence']) is not int or payload['sequence'] not in (1, 2) or not isinstance(payload['locker_id'], str):
            raise ValueError()
    else:
        if (any(type(payload[key]) is not bool for key in {'boot', 'fault', 'halted', 'weight_warning'} & payload.keys())
                or not isinstance(payload['doors'], dict) or set(payload['doors']) != {'L01', 'L02', 'L03', 'L04'}
                or any(s not in ('OPEN', 'CLOSED', 'UNKNOWN') for s in payload['doors'].values())):
            raise ValueError()
        if 'maintenance_cleared_uid' in payload:
            payload['maintenance_cleared_uid'] = normalize_uid(payload['maintenance_cleared_uid'])
        if 'maintenance_clearance_id' in payload:
            if 'maintenance_cleared_uid' not in payload:
                raise ValueError()
            payload['maintenance_clearance_id'] = str(uuid(payload['maintenance_clearance_id']))
        if 'maintenance_access_id' in payload:
            payload['maintenance_access_id'] = str(uuid(payload['maintenance_access_id']))
        receipts = payload.get('offline_maintenance_receipts', [])
        if not isinstance(receipts, list) or len(receipts) > MAX_MAINTENANCE_RECEIPTS:
            raise ValueError()
        seen = set()
        for receipt in receipts:
            if not isinstance(receipt, dict) or set(receipt) != {'receipt_id', 'uid', 'locker_id', 'state'}:
                raise ValueError()
            receipt['receipt_id'] = str(uuid(receipt['receipt_id']))
            receipt['uid'] = normalize_uid(receipt['uid'])
            if (receipt['receipt_id'] in seen or receipt['locker_id'] != BENCH_BAY
                    or receipt['state'] not in ('UNKNOWN', *(state.value for state in LockerState))):
                raise ValueError()
            seen.add(receipt['receipt_id'])
        if 'command_token' in payload:
            payload['command_token'] = str(uuid(payload['command_token']))
        if 'command_kind' in payload and payload['command_kind'] not in commands.KINDS:
            raise ValueError()
        if 'command_ok' in payload and type(payload['command_ok']) is not bool:
            raise ValueError()
        if 'cal_factor' in payload:
            # Signed counts per gram are valid: some load-cell wirings invert the counts.
            factor = payload['cal_factor']
            if type(factor) not in (int, float) or not math.isfinite(factor) or factor == 0:
                raise ValueError()


@bp.post('/<endpoint>')
def dispatch(endpoint):
    if endpoint not in ('rfid-scan', 'door-event', 'status'):
        raise APIError(404, 'NOT_FOUND')
    payload = request.get_json()
    fingerprint = hashlib.sha256((endpoint + json.dumps(payload, sort_keys=True, separators=(',', ':'))).encode()).hexdigest()
    validate(payload, endpoint)
    identity = uuid(payload['event_id'])
    if db.engine.dialect.name == 'postgresql':
        db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': identity.int % (2**63 - 1)})
    from app.services.workflows import transaction_guard
    transaction_guard()
    existing = db.session.get(DeviceEvent, identity)
    if existing and existing.payload_fingerprint != fingerprint:
        raise APIError(409, 'EVENT_CONFLICT')
    clock = now()
    presence = db.session.get(DevicePresence, payload['device_id'])
    if presence is None:
        presence = DevicePresence(device_id=payload['device_id'])
        db.session.add(presence)
    presence.last_heartbeat_at = clock
    if existing:
        # A retry proves connectivity, but may carry an older hardware snapshot.
        response, status = existing.response, existing.response_status
        if endpoint == 'status' and status == 200:
            response = with_staff_uids(dict(response), maintenance.staff_cards())
            if 'maintenance_clearance_id' not in response:
                maintenance.acknowledge_recorded(payload, response)
        db.session.commit()
        if endpoint == 'status':
            return status_response(response, status)
        return jsonify(response), status
    try:
        with db.session.begin_nested():
            result = process(endpoint, payload, clock)
            if endpoint == 'status':
                presence.last_status_at = clock
                if payload['boot']:
                    presence.last_boot_at = clock
                for key in ('fault', 'halted'):
                    setattr(presence, key, payload.get(key))
        status = 200
    except APIError as exc:
        result = dict(ok=False, error=dict(code=exc.code, message='Device request could not be processed', retryable=False))
        status = exc.status
    # Controller commands are single-delivery; keep them out of the replay cache so a
    # retried status event can never re-serve an unlock long after it expired.
    replay = {key: value for key, value in result.items()
              if key not in ('clear_fault_token', 'clear_fault_locker_id', 'staff_uids',
                             'command_token', 'command_kind', 'command_locker_id', 'command_grams')}
    db.session.add(DeviceEvent(id=identity, device_id=payload['device_id'], endpoint=endpoint,
        payload_fingerprint=fingerprint, response=replay, response_status=status))
    db.session.commit()
    if endpoint == 'status':
        return status_response(result, status)
    return jsonify(result), status


def maintenance_audit(device_id, identity, mode):
    return db.session.scalar(db.select(AuditEvent).filter_by(device_id=device_id, action=MAINTENANCE_ACTION,
        entity_type='maintenance_access', entity_reference=identity).where(AuditEvent.details['mode'].as_string() == mode).limit(1))


def record_maintenance(device_id, identity, actor, state, mode, clock, **details):
    entry = AuditEvent(actor_id=actor.id if actor else None, device_id=device_id, action=MAINTENANCE_ACTION,
        entity_type='maintenance_access', entity_reference=identity, created_at=clock,
        details=dict(staff_id=actor.id if actor else None, locker_id=BENCH_BAY, bay_state=state, mode=mode, **details))
    db.session.add(entry)
    return entry


def staff_scan(payload, actor, clock, window, unlock):
    locker = db.session.scalar(db.select(Locker).filter_by(code=BENCH_BAY).with_for_update())
    device = db.session.get(DevicePresence, payload['device_id'])
    if not locker or BENCH_BAY not in current_app.config['COMMISSIONED_LOCKERS']:
        return hardware.denied('NOT_COMMISSIONED')
    if (locker.inspection_fault or (device and (device.fault or device.halted))):
        return hardware.denied('LOCKER_FAULT')
    if locker.door_state != DoorState.CLOSED:
        return hardware.denied('DOOR_NOT_CLOSED')
    assignment = db.session.scalar(db.select(LockerAssignment).filter_by(locker_id=locker.id, released_at=None))
    if (locker.state == LockerState.RESERVED_FOR_LOADING and assignment
            and assignment.assigned_staff_id == actor.id):
        return hardware.scan(payload['uid'], clock, window, unlock, bench_staff=locker)
    # Preserve regular assignment workflows for explicitly commissioned future bays.
    if current_app.config['COMMISSIONED_LOCKERS'] - {BENCH_BAY}:
        assigned = hardware.scan(payload['uid'], clock, window, unlock, exclude_staff_bay=locker)
        if assigned['decision'] == 'ALLOW':
            return assigned
    if locker.id in maintenance.active_bays():
        return hardware.denied('BAY_BUSY')
    details = {}
    if (locker.state == LockerState.OCCUPIED_EXPIRED and assignment and assignment.assigned_staff_id == actor.id
            and not assignment.clearance_confirmed_at and hardware.clearance_requested(assignment)):
        details['recovery_assignment_id'] = assignment.id
    record_maintenance(payload['device_id'], str(uuid(payload['event_id'])), actor, locker.state.value, 'online', clock, **details)
    return dict(ok=True, decision='ALLOW', action='staff_maintenance_unlock', staff_id=actor.id,
        locker_id=locker.code, state=locker.state.value, unlock_ms=unlock,
        lcd=dict(line1='Staff Maintenance', line2='Door unlocked'))


def offline_receipts(payload, clock):
    acknowledged = []
    for receipt in payload.get('offline_maintenance_receipts', []):
        identity = receipt['receipt_id']
        if not maintenance_audit(payload['device_id'], identity, 'offline'):
            # A card may have been revoked (or provisioned locally) since the tap. Preserve the receipt regardless.
            actor = db.session.scalar(db.select(User).filter_by(rfid_uid=receipt['uid'], role=Role.STAFF))
            record_maintenance(payload['device_id'], identity, actor, receipt['state'], 'offline', clock,
                **({'uid': receipt['uid']} if actor is None else {}))
        acknowledged.append(identity)
    return acknowledged


def maintenance_observation(payload, locker, state, clock):
    identity = payload.get('maintenance_access_id')
    if not identity or locker.code != BENCH_BAY or payload['boot'] or payload.get('fault') or payload.get('halted'):
        return False
    # These snapshots identify a physical maintenance cycle without using order-session edges.
    entry = maintenance_audit(payload['device_id'], identity, 'online')
    if entry is None:
        entry = maintenance_audit(payload['device_id'], identity, 'offline')
    if entry is None or entry.details.get('closed'):
        return False
    details = entry.details
    if state == 'OPEN':
        if not details.get('opened'):
            if (details['mode'] == 'online' and (clock - hardware.utc(entry.created_at)).total_seconds()
                    > current_app.config['AUTHORIZATION_WINDOW_SECONDS']):
                return False
            entry.details = dict(details, opened=True)
        return True
    if state == 'CLOSED' and details.get('opened'):
        entry.details = dict(details, closed=True)
        assignment = db.session.get(LockerAssignment, details.get('recovery_assignment_id')) if details.get('recovery_assignment_id') else None
        if (assignment and not assignment.released_at and assignment.assigned_staff_id == entry.actor_id
                and locker.state == LockerState.OCCUPIED_EXPIRED and not locker.inspection_fault):
            assignment.clearance_confirmed_at = clock
    return False


def process(endpoint, payload, clock):
    if endpoint == 'rfid-scan':
        enrollment = rfid_enrollment.capture(rfid_enrollment.reader_code(), payload['uid'], payload['device_id'], clock)
        if enrollment is not None:
            return enrollment
        payload['uid'] = normalize_uid(payload['uid'])
        window, unlock = (current_app.config[key] for key in ('AUTHORIZATION_WINDOW_SECONDS', 'UNLOCK_DURATION_MS'))
        actor = db.session.scalar(db.select(User).filter_by(rfid_uid=payload['uid'], role=Role.STAFF,
            is_active=True).where(User.email_verified_at.is_not(None)))
        if actor:
            return staff_scan(payload, actor, clock, window, unlock)
        return hardware.scan(payload['uid'], clock, window, unlock)
    if endpoint == 'door-event':
        session = db.session.get(AccessSession, uuid(payload['access_session_id']))
        locker = db.session.execute(db.select(Locker).filter_by(code=payload['locker_id'])).scalar_one_or_none()
        if not session or not locker:
            raise APIError(404, 'NOT_FOUND')
        if session.locker_id != locker.id:
            raise APIError(409, 'SESSION_LOCKER_MISMATCH')
        return hardware.door(session, db.session.get(LockerAssignment, session.assignment_id), payload['state'], payload['sequence'], clock)
    acknowledged = offline_receipts(payload, clock)
    commands.acknowledge(payload, clock)
    contexts, observed = [], []
    for code, state in sorted(payload['doors'].items()):
        locker = db.session.execute(db.select(Locker).filter_by(code=code).with_for_update()).scalar_one_or_none()
        if not locker:
            raise APIError(404, 'NOT_FOUND')
        sessions = db.session.execute(db.select(AccessSession).where(AccessSession.locker_id == locker.id,
            AccessSession.state.in_([AccessState.AUTHORIZED, AccessState.OPENED])).with_for_update()).scalars().all()
        if code == BENCH_BAY and 'weight_warning' in payload:
            locker.weight_warning = payload['weight_warning']
        intended = not sessions and maintenance_observation(payload, locker, state, clock)
        uncertain = payload['boot'] and bool(sessions) or state == 'OPEN' and not sessions and not intended
        if uncertain and not locker.inspection_fault:
            db.session.add(AuditEvent(device_id=payload['device_id'], action='DOOR_INSPECTION_REQUIRED', entity_type='locker', entity_reference=code, details={'observed': state}))
        locker.observed_door_state, locker.observed_at = DoorState(state), clock
        if uncertain:
            locker.inspection_fault = True
        elif (state == 'CLOSED' and not sessions and locker.inspection_fault
              and payload.get('fault') is False and payload.get('halted') is False):
            # Secured with nothing outstanding: release the latch so a finished cycle
            # does not keep the bay blocked until a staff visit. Only an explicit
            # healthy report (both flags present and false) can certify its own clearance.
            db.session.add(AuditEvent(device_id=payload['device_id'], action='LOCKER_INSPECTION_AUTO_CLEARED',
                entity_type='locker', entity_reference=code, details={'observed': state}))
            locker.inspection_fault = False
        locker.door_state = DoorState.UNKNOWN if locker.inspection_fault else DoorState(state)
        locker.last_event_at = clock
        contexts.append(dict(locker_id=code, bay_state=locker.state.value, inspection_required=uncertain,
            weight_check_enabled=locker.weight_check_enabled,
            sessions=[dict(access_session_id=str(s.id), state=s.state.value, purpose=s.purpose.value) for s in sessions]))
        observed.append((locker, state, sessions))
    staff = maintenance.staff_cards()
    result = with_staff_uids(dict(ok=True, lockers=contexts, server_time=clock.isoformat()), staff)
    maintenance.acknowledge_physical(payload, result, observed, staff, clock)
    maintenance.update_command(payload, result, observed, clock)
    commands.deliver(payload, result, clock)
    bench, snapshot = next((locker, snapshot) for (locker, _, _), snapshot in zip(observed, contexts)
        if locker.code == BENCH_BAY)
    result['acknowledged_maintenance_receipts'] = acknowledged
    snapshot['inspection_fault'] = bench.inspection_fault
    return result
