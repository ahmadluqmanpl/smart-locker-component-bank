"""Phase 2 transactions. Callers commit once; failures roll back the complete unit."""
from uuid import uuid4
from flask import abort
from app.extensions import db
from app.models import *
from app.services.bays import is_assignable, is_commissioned
from app.services.security import eligible
from app.services.notifications import enqueue
from app.services.cart_validation import (CartError, MAX_CART_LINES, MAX_PURPOSE_LENGTH,
    MAX_TITLE_LENGTH, check_stock, component_id, parse_quantity, request_text)


def locked(model, identity):
    transaction_guard()
    return db.session.execute(db.select(model).where(model.id == identity).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()


def transaction_guard():
    """Serialize small-bank mutations before row locks, including legacy portal paths.

    The coarse PostgreSQL guard prevents cross-workflow lock inversion; row locks
    and unique constraints remain the integrity backstops. SQLite tests are serial.
    """
    if db.engine.dialect.name == 'postgresql':
        from sqlalchemy import text
        db.session.execute(text('SELECT pg_advisory_xact_lock(734240032)'))


def audit(actor, action, entity, identity, **details):
    db.session.add(AuditEvent(actor_id=actor.id, action=action, entity_type=entity,
                              entity_reference=str(identity), details=details))


def movement(component, actor, physical, reserved, reason, request_id=None):
    component.physical_stock += physical
    component.reserved_stock += reserved
    if component.physical_stock < component.reserved_stock or component.reserved_stock < 0:
        raise ValueError('Stock cannot fall below reservations')
    db.session.add(InventoryMovement(component_id=component.id, actor_id=actor.id,
        physical_delta=physical, reserved_delta=reserved, reason=reason, request_id=request_id,
        resulting_physical=component.physical_stock, resulting_reserved=component.reserved_stock))


def checkout(student, cart, lecturer_id, title, purpose, *, checkout_token=None):
    title = request_text(title, 'Project title', MAX_TITLE_LENGTH)
    purpose = request_text(purpose, 'Purpose', MAX_PURPOSE_LENGTH)
    if not cart or len(cart) > MAX_CART_LINES:
        raise CartError(f'Add between 1 and {MAX_CART_LINES} distinct cart items.')
    quantities = sorted((component_id(key), parse_quantity(value, minimum=1)) for key, value in cart.items())
    lecturer = locked(User, lecturer_id)
    if not eligible(lecturer) or lecturer.role != Role.LECTURER:
        raise CartError('Choose a verified eligible lecturer.')
    order = ComponentRequest(public_reference='REQ-' + uuid4().hex[:20].upper(), student_id=student.id,
        lecturer_id=lecturer.id, project_title=title, purpose=purpose, checkout_token=checkout_token)
    db.session.add(order)
    db.session.flush()
    for identity, quantity in quantities:
        component = locked(Component, identity)
        check_stock(component, quantity)
        movement(component, student, 0, quantity, 'CHECKOUT', order.id)
        db.session.add(RequestItem(request_id=order.id, component_id=component.id, quantity=quantity,
            snapshot_sku=component.sku, snapshot_name=component.name,
            snapshot_specification=component.specification, snapshot_item_type=component.item_type))
    audit(student, 'CHECKOUT', 'request', order.id)
    enqueue(f'request:{order.id}:submitted', lecturer.id, 'lecturer_alert', {'reference': order.public_reference, 'request_id': order.id})
    return order


def decide(actor, identity, approve, reason=''):
    order = locked(ComponentRequest, identity)
    if not order or order.lecturer_id != actor.id:
        abort(404)
    if not eligible(actor):
        abort(403)
    target = RequestStatus.APPROVED_PENDING_PACKING if approve else RequestStatus.REJECTED
    if order.status == target:
        return order
    if order.status != RequestStatus.PENDING_APPROVAL:
        raise ValueError('Request already decided')
    if not approve:
        for item in sorted(order.items, key=lambda item: item.component_id):
            movement(locked(Component, item.component_id), actor, 0, -item.quantity, 'REJECTION', order.id)
        order.rejection_reason = reason
    order.status, order.decided_at = target, now()
    audit(actor, target.value, 'request', order.id)
    enqueue(f'request:{order.id}:decision', order.student_id, 'approval' if approve else 'rejection',
            {'reference': order.public_reference, 'reason': reason})
    return order


def assign(actor, identity, locker_id):
    order = locked(ComponentRequest, identity)
    if not order or order.status != RequestStatus.APPROVED_PENDING_PACKING:
        raise ValueError('Request is not awaiting packing')
    locker = locked(Locker, locker_id)
    if not locker:
        raise ValueError('Locker is unavailable')
    if not is_commissioned(locker):
        raise ValueError(f'Locker {locker.code} is not commissioned')
    existing = db.session.execute(db.select(LockerAssignment).filter_by(request_id=identity, released_at=None)).scalar_one_or_none()
    if existing:
        return existing
    if not is_assignable(locker):
        raise ValueError('Locker is unavailable')
    locker.state = LockerState.RESERVED_FOR_LOADING
    assignment = LockerAssignment(locker_id=locker.id, request_id=order.id, assigned_staff_id=actor.id)
    db.session.add(assignment)
    audit(actor, 'ASSIGN_LOCKER', 'request', identity, locker=locker.code)
    return assignment


def reset_assignment(actor, identity):
    from app.services.hardware import abandon, context
    transaction_guard()
    candidate = db.session.get(LockerAssignment, identity)
    if not candidate or candidate.released_at:
        raise ValueError('This locker assignment is no longer active')
    order, locker, assignment, sessions, _, _ = context(candidate)
    clock = now()
    abandon(order, sessions, clock)
    if (assignment.released_at or locker.state != LockerState.RESERVED_FOR_LOADING
            or order.status != RequestStatus.APPROVED_PENDING_PACKING
            or any(s.state in (AccessState.AUTHORIZED, AccessState.OPENED) for s in sessions)
            or locker.door_state != DoorState.CLOSED
            or locker.observed_door_state == DoorState.OPEN):
        raise ValueError('Only idle bays reserved for loading can be unassigned. Inspect and secure the bay first.')
    assignment.released_at, locker.state, order.loading_at = clock, LockerState.AVAILABLE, None
    audit(actor, 'RESET_LOCKER_ASSIGNMENT', 'request', order.id, locker=locker.code, assignment_id=identity)
    return locker.code


def clear_inspection(actor, identity):
    from app.services.maintenance import active_bays, recently_locked
    from flask import current_app
    locker = locked(Locker, identity)
    if not locker or not locker.inspection_fault:
        raise ValueError('No server inspection fault to clear')
    device = db.session.get(DevicePresence, current_app.config['ESP32_DEVICE_ID'])
    if (not recently_locked(device, locker, now()) or locker.id in active_bays()
            or device.fault is not False or device.halted is not False):
        raise ValueError('Cannot clear inspection: the online controller must report locked, fault-free and not halted, with no active session.')
    locker.inspection_fault, locker.door_state = False, DoorState.CLOSED
    audit(actor, 'CLEAR_LOCKER_INSPECTION', 'locker', locker.code, device_id=device.device_id)


def initiate_clearance(actor, identity):
    from app.services.hardware import context
    candidate = db.session.execute(db.select(LockerAssignment).filter_by(request_id=identity, released_at=None)).scalar_one_or_none()
    if not candidate:
        raise ValueError('No active assignment')
    order, locker, assignment, sessions, items, components = context(candidate)
    if not order or order.status != RequestStatus.EXPIRED_UNCLAIMED:
        raise ValueError('Only expired requests can be recovered')
    if sessions:
        raise ValueError('Door session is still active')
    if assignment.clearance_confirmed_at:
        if assignment.assigned_staff_id != actor.id or locker.door_state != DoorState.CLOSED:
            raise ValueError('Assigned staff and closed door required')
        for item in items:
            movement(components[item.component_id], actor, 0, -item.quantity, 'EXPIRED_RECOVERY', order.id)
        assignment.released_at, locker.state = now(), LockerState.AVAILABLE
        audit(actor, 'EXPIRED_RECOVERED', 'request', identity)
        return
    assignment.assigned_staff_id = actor.id
    audit(actor, 'CLEARANCE_REQUESTED', 'assignment', assignment.id)


def return_loan(actor, identity, quantity, note):
    loan = locked(Loan, identity)
    if not loan or quantity < 1 or quantity > loan.outstanding_quantity:
        raise ValueError('Invalid return quantity')
    item = db.session.get(RequestItem, loan.request_item_id)
    component = locked(Component, item.component_id)
    loan.returned_quantity += quantity
    movement(component, actor, quantity, 0, 'LOAN_RETURN', item.request_id)
    db.session.add(LoanReturn(loan_id=identity, quantity=quantity, receiving_staff_id=actor.id, condition_note=note))
    audit(actor, 'LOAN_RETURN', 'loan', identity, quantity=quantity)


def record_borrowed_items(order):
    """Issuance accounting interface for Phase 3's guarded collection transaction.

    Does not complete a collection, move inventory or expose a web shortcut.
    The hardware service must set COLLECTED only after an OPEN -> CLOSED cycle.
    """
    if order.status != RequestStatus.COLLECTED or not order.collected_at:
        raise ValueError('Borrowing requires a completed collection')
    for item in order.items:
        if item.snapshot_item_type == ItemType.BORROW_ONLY:
            existing = db.session.execute(db.select(Loan).filter_by(request_item_id=item.id)).scalar_one_or_none()
            if not existing:
                db.session.add(Loan(request_item_id=item.id, student_id=order.student_id,
                                    issued_quantity=item.quantity, returned_quantity=0, issued_at=order.collected_at))
