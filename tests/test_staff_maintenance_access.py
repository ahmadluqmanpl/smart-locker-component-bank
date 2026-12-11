from uuid import uuid4

import pytest

from app.extensions import db
from app.models import AccessSession, AuditEvent, InventoryMovement, Locker, LockerState, Role, User, now
from app.services.hardware import expire, utc
from tests.test_locker_operations import status
from tests.test_phase3 import load, post, rig, scan


@pytest.mark.parametrize('bay_state', ['AVAILABLE', 'OCCUPIED', 'OCCUPIED_EXPIRED', 'RESERVED_FOR_LOADING'])
def test_maintenance_access_is_observational(rig, bay_state):
    client, order, component, owner, assignment = rig
    locker = db.session.get(Locker, assignment.locker_id)
    staff = owner
    if bay_state == 'AVAILABLE':
        # Release the assignment without changing the order's reservations.
        assignment.released_at, locker.state = now(), LockerState.AVAILABLE
        db.session.commit()
    elif bay_state in ('OCCUPIED', 'OCCUPIED_EXPIRED'):
        load(client)
        if bay_state == 'OCCUPIED_EXPIRED':
            expire(utc(order.expires_at))
    else:
        staff = User(full_name='Other staff', institutional_id='other-staff', email='other@utem.edu.my',
            role=Role.STAFF, rfid_uid='AABB1122', password_hash='unused', email_verified_at=now())
        db.session.add(staff)
        db.session.commit()

    def snapshot():
        return (order.status, order.loading_at, order.ready_at, order.collected_at, locker.state, assignment.released_at,
                assignment.clearance_confirmed_at, component.physical_stock, component.reserved_stock,
                db.session.query(InventoryMovement).count(), db.session.query(AccessSession).count())

    before = snapshot()
    access_id = str(uuid4())
    response = post(client, 'rfid-scan', uid=staff.rfid_uid, event_id=access_id).get_json()
    assert response['action'] == 'staff_maintenance_unlock'
    assert (response['staff_id'], response['locker_id'], response['state']) == (staff.id, 'L01', bay_state)
    assert 'access_session_id' not in response
    assert post(client, 'rfid-scan', uid=staff.rfid_uid, event_id=access_id).get_json() == response
    assert not status(client, 'OPEN', maintenance_access_id=access_id).get_json()['lockers'][0]['inspection_required']
    assert not status(client, 'CLOSED', maintenance_access_id=access_id).get_json()['lockers'][0]['inspection_required']
    assert snapshot() == before
    audit = db.session.query(AuditEvent).filter_by(action='STAFF_MAINTENANCE_UNLOCK').one()
    assert audit.actor_id == staff.id
    assert audit.details == dict(staff_id=staff.id, locker_id='L01', bay_state=bay_state, mode='online', opened=True, closed=True)
    # The same authorization cannot account for an unrelated opening.
    assert status(client, 'OPEN', maintenance_access_id=access_id).get_json()['lockers'][0]['inspection_required']


def test_offline_receipts_are_delivered_once_and_do_not_change_orders(rig):
    client, order, component, staff, assignment = rig
    load(client)
    clock = utc(order.expires_at)
    expire(clock)
    known, local = str(uuid4()), str(uuid4())
    receipts = [dict(receipt_id=known, uid='11:22:33:44', locker_id='L01', state='OCCUPIED'),
                dict(receipt_id=local, uid='AABB0000', locker_id='L01', state='UNKNOWN')]
    request_id = str(uuid4())
    report = dict(offline_maintenance_receipts=receipts, maintenance_access_id=local)
    for event_id in (request_id, request_id, str(uuid4())):
        body = status(client, 'OPEN', event_id=event_id, **report).get_json()
        assert body['acknowledged_maintenance_receipts'] == [known, local]
        assert body['lockers'][0]['bay_state'] == 'OCCUPIED_EXPIRED'
        assert not body['lockers'][0]['inspection_required']
    assert status(client, **report).status_code == 200
    audits = {entry.entity_reference: entry for entry in db.session.query(AuditEvent).filter_by(action='STAFF_MAINTENANCE_UNLOCK')}
    assert set(audits) == {known, local}
    assert audits[known].details == dict(staff_id=staff.id, locker_id='L01', bay_state='OCCUPIED', mode='offline')
    assert audits[local].details['uid'] == 'AABB0000' and audits[local].actor_id is None
    assert order.status.value == 'EXPIRED_UNCLAIMED' and component.reserved_stock == 2 and component.physical_stock == 10
    assert assignment.released_at is None and assignment.clearance_confirmed_at is None
    assert db.session.query(AccessSession).count() == 1


def test_invalid_offline_receipts_do_not_record_audit(rig):
    client, *_ = rig
    receipt = dict(receipt_id=str(uuid4()), uid='11223344', locker_id='L01', state='UNKNOWN')
    for receipts in ([receipt, receipt], [dict(receipt, locker_id='L02')], [dict(receipt, state='OPEN')],
                     [dict(receipt, receipt_id=str(uuid4())) for _ in range(9)]):
        assert status(client, offline_maintenance_receipts=receipts).status_code == 400
    assert not db.session.query(AuditEvent).filter_by(action='STAFF_MAINTENANCE_UNLOCK').count()


def test_staff_cannot_maintenance_unlock_during_collection(rig):
    client, _, _, staff, _ = rig
    load(client)
    assert scan(client, 'AABBCCDD')['purpose'] == 'COLLECT'
    assert scan(client, staff.rfid_uid)['decision'] == 'DENY'
    assert not db.session.query(AuditEvent).filter_by(action='STAFF_MAINTENANCE_UNLOCK').count()
