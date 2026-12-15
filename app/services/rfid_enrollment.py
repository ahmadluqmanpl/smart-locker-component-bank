"""RFID enrollment for students and staff, with no locker access or inventory side effects."""
from datetime import timedelta
from math import ceil

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import (AccessSession, AccessState, AuditEvent, DevicePresence, DoorState, Locker,
                        RFIDEnrollmentSession, Role, User, now)
from app.services.bays import is_commissioned
from app.services.maintenance import recently_locked
from app.services.presence import fresh, utc
from app.services.rfid import is_uid_conflict, normalize_uid, uid_owner
from app.services.security import eligible
from app.services.workflows import locked, transaction_guard

WINDOW_SECONDS = 60


def reader_code():
    # The current API provisions one authenticated device with one physical reader.
    # Legacy firmware sends no locker_id on scan; use that device's configured bay.
    return current_app.config['ESP32_READER_LOCKER_ID']


def reader(locker_code, *, for_update=False):
    query = db.select(Locker).filter_by(code=locker_code)
    return db.session.scalar(query.with_for_update() if for_update else query)


def readiness(locker, clock):
    if not locker or not is_commissioned(locker):
        return 'unavailable'
    presence = db.session.get(DevicePresence, current_app.config['ESP32_DEVICE_ID'])
    if not presence or not fresh(presence.last_heartbeat_at, clock):
        return 'offline'
    if (not recently_locked(presence, locker, clock) or presence.fault or presence.halted
            or locker.inspection_fault or locker.door_state != DoorState.CLOSED):
        return 'unavailable'
    if db.session.scalar(db.select(AccessSession.id).where(AccessSession.locker_id == locker.id,
            AccessSession.state.in_((AccessState.AUTHORIZED, AccessState.OPENED))).limit(1)) is not None:
        return 'unavailable'
    return 'online'


def pending(locker, clock):
    if not locker:
        return None
    session = db.session.scalar(db.select(RFIDEnrollmentSession).filter_by(locker_id=locker.id, status='pending'))
    if session and utc(session.expires_at) <= clock:
        session.status = 'expired'
        session.error_code = 'TIMED_OUT'
        session.failure_reason = 'Registration timed out. Start a new window to try again.'
        db.session.flush()
        return None
    return session


def snapshot(user, locker, clock, active):
    latest = db.session.scalar(db.select(RFIDEnrollmentSession).filter_by(user_id=user.id)
                              .order_by(RFIDEnrollmentSession.id.desc()).limit(1))
    state = readiness(locker, clock)
    if state == 'online' and active and active.user_id != user.id:
        state = 'busy'
    session = None
    if latest:
        status = latest.status
        remaining = ceil((utc(latest.expires_at) - clock).total_seconds()) if status == 'pending' else 0
        session = dict(id=latest.id, status=status, remaining_seconds=max(0, remaining),
                       error_code=latest.error_code, failure_reason=latest.failure_reason)
    return dict(registered=bool(user.rfid_uid), locker_id=reader_code(), reader_readiness=state, session=session)


def student_operation(user, operation, session_id=None):
    transaction_guard()
    locker = reader(reader_code(), for_update=True)
    user = locked(User, user.id)
    if not eligible(user) or user.role not in (Role.STUDENT, Role.STAFF):
        return {}, 403
    clock = now()
    active = pending(locker, clock)
    message, status = None, 200
    if operation == 'start':
        state = readiness(locker, clock)
        if user.rfid_uid:
            message = 'A card is already registered. Contact lab staff to replace it.'
        elif active and active.user_id != user.id:
            message = 'Busy with another student. Please wait and try again.'
        elif state != 'online':
            message = 'Reader offline. Please try again when it is online.' if state == 'offline' else 'Reader unavailable. Check the locker or see lab staff.'
        elif not active:
            try:
                with db.session.begin_nested():
                    active = RFIDEnrollmentSession(user_id=user.id, actor_id=user.id, staff_managed=False,
                                                   locker_id=locker.id, created_at=clock,
                                                   expires_at=clock + timedelta(seconds=WINDOW_SECONDS))
                    db.session.add(active)
                    db.session.flush()
                status = 201
            except IntegrityError as exc:
                name = getattr(getattr(exc.orig, 'diag', None), 'constraint_name', None)
                if name != 'uq_pending_rfid_enrollment_locker' and str(exc.orig) != (
                        'UNIQUE constraint failed: rfid_enrollment_sessions.locker_id'):
                    raise
                active = pending(locker, clock)
                message = 'The reader is busy. Please wait and try again.'
    elif operation == 'cancel':
        if active and active.user_id == user.id and active.id == session_id:
            active.status = 'cancelled'
            active = None
        else:
            message = 'There is no matching active registration to cancel.'
    data = snapshot(user, locker, clock, active)
    db.session.commit()
    if message:
        return dict(data, message=message), 409
    return data, status


def staff_operation(actor, target, operation, session_id=None):
    """A staff member opens (or cancels) a tap-enrollment window for another account.

    The window is recorded against the target account (user_id) with actor_id set
    to the staff member, so capture() can allow replacing an existing card and
    audit the action as a staff-mediated bind.
    """
    transaction_guard()
    locker = reader(reader_code(), for_update=True)
    actor = locked(User, actor.id)
    target = locked(User, target.id)
    if not eligible(actor) or actor.role != Role.STAFF:
        return {}, 403
    if not eligible(target) or target.role not in (Role.STUDENT, Role.STAFF):
        return {}, 400
    clock = now()
    active = pending(locker, clock)
    message, status = None, 200
    if operation == 'start':
        state = readiness(locker, clock)
        if active and active.user_id != target.id:
            message = 'The reader is busy with another registration. Please wait and try again.'
        elif state != 'online':
            message = 'Reader offline. Please try again when it is online.' if state == 'offline' else 'Reader unavailable. Check the locker or see lab staff.'
        elif not active:
            try:
                with db.session.begin_nested():
                    active = RFIDEnrollmentSession(user_id=target.id, actor_id=actor.id, staff_managed=True,
                                                   locker_id=locker.id, created_at=clock,
                                                   expires_at=clock + timedelta(seconds=WINDOW_SECONDS))
                    db.session.add(active)
                    db.session.flush()
                status = 201
            except IntegrityError as exc:
                name = getattr(getattr(exc.orig, 'diag', None), 'constraint_name', None)
                if name != 'uq_pending_rfid_enrollment_locker' and str(exc.orig) != (
                        'UNIQUE constraint failed: rfid_enrollment_sessions.locker_id'):
                    raise
                active = pending(locker, clock)
                message = 'The reader is busy. Please wait and try again.'
    elif operation == 'cancel':
        if (active and active.user_id == target.id and active.actor_id == actor.id
                and active.id == session_id):
            active.status = 'cancelled'
            active = None
        else:
            message = 'There is no matching active registration to cancel.'
    data = snapshot(target, locker, clock, active)
    db.session.commit()
    if message:
        return dict(data, message=message), 409
    return data, status


def capture(locker_code, raw_uid, device_id, clock):
    """Handle a scan only while a registration window is active. Caller commits."""
    locker = reader(locker_code, for_update=True)
    session = pending(locker, clock)
    if not session:
        return None

    def response(line1, line2):
        # Keep the legacy decision/action fields: firmware uses these to select its no-pulse path.
        return dict(ok=True, grant=False, decision='DENY', action='NONE', unlock_ms=0,
                    lcd=dict(line1=line1, line2=line2))

    def reject(code, message):
        session.status = 'failed'
        session.error_code = code
        session.failure_reason = message
        return response('Card unavailable', 'See staff')

    # A bay may become unsafe after the window starts. Never fall through to a grant.
    if readiness(locker, clock) != 'online':
        return reject('READER_UNAVAILABLE', 'The reader is no longer available. Try again when it is ready.')
    user = locked(User, session.user_id)
    # Explicit mode, not inferred from unequal ids: a staff member may replace their
    # own card from Accounts, where actor_id == user_id.
    staff_managed = bool(session.staff_managed)
    if not eligible(user) or user.role not in (Role.STUDENT, Role.STAFF):
        return reject('ACCOUNT_UNAVAILABLE', 'This account cannot register a card. Contact lab staff.')
    if user.rfid_uid and not staff_managed:
        return reject('ACCOUNT_UNAVAILABLE', 'This account cannot register a card. Contact lab staff.')
    uid = normalize_uid(raw_uid)
    if not uid:
        return reject('INVALID_UID', 'This card could not be read. Try again or see lab staff.')
    owner = uid_owner(uid)
    if owner is not None and owner.id != user.id:
        return reject('CARD_ALREADY_LINKED', 'Card already linked to another account. See lab staff.')
    try:
        with db.session.begin_nested():
            previous_uid = user.rfid_uid
            user.rfid_uid = uid
            session.status, session.completed_at = 'completed', clock
            if staff_managed:
                action = 'ACCOUNT_RFID_REPLACE' if previous_uid else 'ACCOUNT_RFID_BIND'
                actor_id = session.actor_id
            else:
                action = 'RFID_SELF_REGISTER'
                actor_id = user.id
            db.session.add(AuditEvent(actor_id=actor_id, device_id=device_id, action=action,
                entity_type='user', entity_reference=str(user.id), created_at=clock,
                details=dict(target_user_id=user.id, locker_id=locker.code)))
            db.session.flush()
    except IntegrityError as exc:
        if not is_uid_conflict(exc):
            raise
        return reject('CARD_ALREADY_LINKED', 'Card already linked to another account. See lab staff.')
    return response('Card registered!', 'Registration done')
