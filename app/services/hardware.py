"""Hardware transactions. Lock order: components, request, locker, assignment, sessions."""
from datetime import timedelta
from flask import current_app
from app.extensions import db
from app.models import *
from app.services.workflows import locked, movement, audit, record_borrowed_items
from app.services.notifications import enqueue
from app.services.presence import utc


def context(assignment):
    items = db.session.execute(db.select(RequestItem).filter_by(request_id=assignment.request_id).order_by(RequestItem.component_id)).scalars().all()
    components = {i.component_id: locked(Component, i.component_id) for i in items}
    order = locked(ComponentRequest, assignment.request_id)
    locker = locked(Locker, assignment.locker_id)
    assignment = locked(LockerAssignment, assignment.id)
    sessions = db.session.execute(db.select(AccessSession).where(AccessSession.locker_id == locker.id,
        AccessSession.state.in_([AccessState.AUTHORIZED, AccessState.OPENED])).order_by(AccessSession.id).with_for_update()).scalars().all()
    return order, locker, assignment, sessions, items, components


def abandon(order, sessions, clock):
    for session in sessions:
        if session.state == AccessState.AUTHORIZED and clock >= utc(session.authorization_deadline):
            session.state = AccessState.EXPIRED
            if session.purpose == AccessPurpose.LOAD:
                order.status = RequestStatus.APPROVED_PENDING_PACKING
    db.session.flush()


def clearance_requested(assignment):
    return db.session.execute(db.select(AuditEvent.id).where(AuditEvent.action == 'CLEARANCE_REQUESTED',
        AuditEvent.entity_reference == str(assignment.id), AuditEvent.actor_id == assignment.assigned_staff_id)).first() is not None


DENIALS = {
    'CARD_NOT_KNOWN': ('Card not registered', 'See staff'),
    'CARD_NOT_VERIFIED': ('Email not verified', 'Check your inbox'),
    'LOCKER_FAULT': ('Locker fault', 'Staff must clear'),
    'DOOR_NOT_CLOSED': ('Close the door', 'Then tap again'),
    'BAY_BUSY': ('Bay in use', 'Wait and retry'),
    'NOT_COMMISSIONED': ('Bay not in use', 'See staff'),
    'NO_ELIGIBLE_ORDER': ('Nothing to open', 'Check your requests'),
}


def denied(reason='NO_ELIGIBLE_ORDER'):
    line1, line2 = DENIALS.get(reason, ('Access denied', 'See staff'))
    return dict(ok=True, decision='DENY', action='NONE', reason=reason, lcd=dict(line1=line1, line2=line2))


def scan(uid, clock, window, unlock, *, bench_staff=None, exclude_staff_bay=None):
    deny = denied()
    actor = db.session.execute(db.select(User).filter_by(rfid_uid=uid, is_active=True)).scalar_one_or_none()
    if not actor:
        return denied('CARD_NOT_KNOWN')
    if not actor.email_verified_at:
        return denied('CARD_NOT_VERIFIED')
    reasons = set()
    query = db.select(LockerAssignment).join(ComponentRequest, ComponentRequest.id == LockerAssignment.request_id).where(LockerAssignment.released_at.is_(None))
    if actor.role == Role.STUDENT:
        query = query.where(ComponentRequest.student_id == actor.id).order_by(ComponentRequest.ready_at, ComponentRequest.id)
    elif actor.role == Role.STAFF:
        query = query.where(LockerAssignment.assigned_staff_id == actor.id).order_by(LockerAssignment.assigned_at, ComponentRequest.id)
    else:
        return deny
    if actor.role == Role.STAFF and bench_staff is not None:
        query = query.where(LockerAssignment.locker_id == bench_staff.id)
    if actor.role == Role.STAFF and exclude_staff_bay is not None:
        query = query.join(Locker, Locker.id == LockerAssignment.locker_id).where(
            Locker.id != exclude_staff_bay.id, Locker.code.in_(current_app.config['COMMISSIONED_LOCKERS']))
    for candidate in db.session.execute(query).scalars().all():
        order, locker, assignment, sessions, _, _ = context(candidate)
        abandon(order, sessions, clock)
        if assignment.released_at:
            continue
        if locker.inspection_fault:
            reasons.add('LOCKER_FAULT')
            continue
        if locker.door_state != DoorState.CLOSED:
            reasons.add('DOOR_NOT_CLOSED')
            continue
        if (sessions and actor.role == Role.STAFF and assignment.assigned_staff_id == actor.id
                and all(s.state == AccessState.AUTHORIZED and s.purpose == AccessPurpose.LOAD for s in sessions)):
            # The operator tapped again before the door opened, for example because the
            # first pulse did not release a stiff lock. Re-pulse and extend the window.
            session = sessions[0]
            session.authorization_deadline = clock + timedelta(seconds=window)
            return dict(ok=True, decision='ALLOW', action='UNLOCK', purpose=session.purpose.value,
                locker_id=locker.code, access_session_id=str(session.id), unlock_ms=unlock,
                authorization_expires_at=session.authorization_deadline.isoformat(),
                lcd=dict(line1=f'{session.purpose.value[:7]}: {locker.code}', line2='Open then close'))
        if any(s.state in (AccessState.AUTHORIZED, AccessState.OPENED) for s in sessions):
            reasons.add('BAY_BUSY')
            continue
        purpose = None
        if actor.role == Role.STUDENT and order.student_id == actor.id and order.status == RequestStatus.READY_FOR_COLLECTION and clock < utc(order.expires_at) and locker.state == LockerState.OCCUPIED:
            purpose = AccessPurpose.COLLECT
        elif actor.role == Role.STAFF and assignment.assigned_staff_id == actor.id:
            if order.status == RequestStatus.APPROVED_PENDING_PACKING and locker.state == LockerState.RESERVED_FOR_LOADING:
                purpose = AccessPurpose.LOAD
                order.status, order.loading_at = RequestStatus.LOADING_IN_PROGRESS, clock
            elif order.status == RequestStatus.EXPIRED_UNCLAIMED and locker.state == LockerState.OCCUPIED_EXPIRED and not assignment.clearance_confirmed_at and clearance_requested(assignment):
                purpose = AccessPurpose.CLEAR_EXPIRED
        if not purpose:
            reasons.add('NO_ELIGIBLE_ORDER')
            continue
        session = AccessSession(assignment_id=assignment.id, locker_id=locker.id, actor_id=actor.id, purpose=purpose,
            created_at=clock, authorization_deadline=clock + timedelta(seconds=window))
        db.session.add(session)
        db.session.flush()
        result = dict(ok=True, decision='ALLOW', action='UNLOCK', purpose=purpose.value, locker_id=locker.code,
            access_session_id=str(session.id), unlock_ms=unlock, authorization_expires_at=session.authorization_deadline.isoformat(),
            lcd=dict(line1=f'{purpose.value[:7]}: {locker.code}', line2='Open then close'))
        if purpose == AccessPurpose.COLLECT:
            count = db.session.scalar(db.select(db.func.count()).select_from(ComponentRequest).where(ComponentRequest.student_id == actor.id,
                ComponentRequest.status == RequestStatus.READY_FOR_COLLECTION, ComponentRequest.expires_at > clock)) - 1
            result['remaining_ready_count'] = count
            result['lcd']['line2'] = f'More ready: {count}'
        return result
    return denied(reasons.pop() if len(reasons) == 1 else 'NO_ELIGIBLE_ORDER')


def door(session, assignment, state, sequence, clock):
    from app.esp32 import APIError
    order, locker, assignment, sessions, items, components = context(assignment)
    session = locked(AccessSession, session.id)
    if assignment.released_at or session.state not in (AccessState.AUTHORIZED, AccessState.OPENED):
        raise APIError(409, 'INVALID_TRANSITION')
    if state == 'OPEN':
        if sequence != 1 or session.state != AccessState.AUTHORIZED or clock >= utc(session.authorization_deadline):
            raise APIError(409, 'INVALID_SEQUENCE')
        session.state, session.opened_at = AccessState.OPENED, clock
    else:
        if sequence != 2 or session.state != AccessState.OPENED or not session.opened_at:
            raise APIError(409, 'INVALID_SEQUENCE')
        session.state, session.closed_at = AccessState.COMPLETED, clock
        actor = db.session.get(User, session.actor_id)
        if session.purpose == AccessPurpose.LOAD:
            if order.status != RequestStatus.LOADING_IN_PROGRESS:
                raise APIError(409, 'INVALID_TRANSITION')
            order.status, locker.state = RequestStatus.READY_FOR_COLLECTION, LockerState.OCCUPIED
            order.ready_at, order.expires_at = clock, clock + timedelta(hours=24)
            enqueue(f'request:{order.id}:ready', order.student_id, 'ready', dict(reference=order.public_reference, expires_at=order.expires_at.isoformat(), locker=locker.code))
        elif session.purpose == AccessPurpose.COLLECT:
            if order.status != RequestStatus.READY_FOR_COLLECTION:
                raise APIError(409, 'INVALID_TRANSITION')
            for item in items:
                movement(components[item.component_id], actor, -item.quantity, -item.quantity, 'COLLECTION', order.id)
            order.status, order.collected_at = RequestStatus.COLLECTED, clock
            locker.state, assignment.released_at = LockerState.AVAILABLE, clock
            record_borrowed_items(order)
            enqueue(f'request:{order.id}:receipt', order.student_id, 'receipt', dict(reference=receipt(order)))
        else:
            if order.status != RequestStatus.EXPIRED_UNCLAIMED:
                raise APIError(409, 'INVALID_TRANSITION')
            assignment.clearance_confirmed_at = clock
        audit(actor, session.purpose.value + '_CLOSED', 'request', order.id)
    locker.door_state, locker.last_event_at = DoorState(state), clock
    locker.observed_door_state, locker.observed_at = DoorState(state), clock
    result = dict(ok=True, accepted=True, session_state=session.state.value, request_status=order.status.value, locker_state=locker.state.value)
    if order.status == RequestStatus.COLLECTED:
        result['receipt_reference'] = receipt(order)
    return result


def receipt(order):
    return f'RCPT-{order.id:06d}'


def expire(clock):
    from app.services.workflows import transaction_guard
    transaction_guard()
    candidates = db.session.execute(db.select(LockerAssignment).where(LockerAssignment.released_at.is_(None)).order_by(LockerAssignment.request_id)).scalars().all()
    for candidate in candidates:
        order, locker, assignment, sessions, _, _ = context(candidate)
        abandon(order, sessions, clock)
        if order.status != RequestStatus.READY_FOR_COLLECTION or clock < utc(order.expires_at):
            continue
        if any(s.purpose == AccessPurpose.COLLECT and utc(s.created_at) < utc(order.expires_at) and
               (s.state == AccessState.OPENED or s.state == AccessState.AUTHORIZED and clock < utc(s.authorization_deadline)) for s in sessions):
            continue
        order.status, locker.state = RequestStatus.EXPIRED_UNCLAIMED, LockerState.OCCUPIED_EXPIRED
        for recipient, template in [(order.student_id, 'expired_student'), (assignment.assigned_staff_id, 'expired_staff')]:
            enqueue(f'request:{order.id}:{template}', recipient, template, dict(reference=order.public_reference, locker=locker.code))
        db.session.add(AuditEvent(action='REQUEST_EXPIRED', entity_type='request', entity_reference=str(order.id), details={}))
        db.session.flush()
    db.session.commit()
