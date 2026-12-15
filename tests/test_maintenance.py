from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

from app.extensions import db
from app.models import (AccessSession, AccessState, AuditEvent, DoorState, Locker, RequestStatus, Role, User, now)
from tests.test_locker_operations import LIVE, PAGE, status
from tests.test_phase2 import csrf, signed
from tests.test_phase3 import event, rig, scan


def controller_url(assignment):
    return f'/staff/lockers/{assignment.locker_id}/request-controller-clearance'


def test_status_staff_cards_are_current_normalized_and_device_only(rig):
    client, _, _, staff, _ = rig
    for i, (role, active, verified, uid) in enumerate([
            (Role.STAFF, True, True, 'ab:cd-ef 12'), (Role.STAFF, False, True, 'AAAABBBB'),
            (Role.STAFF, True, False, 'BBBBCCCC'), (Role.LECTURER, True, True, 'CCCCDDDD')]):
        db.session.add(User(full_name='Test', institutional_id=f'test-{i}', email=f'test-{i}@utem.edu.my',
            role=role, is_active=active, email_verified_at=now() if verified else None, rfid_uid=uid, password_hash='unused'))
    db.session.commit()
    identity = str(uuid4())
    reply = status(client, event_id=identity)
    assert reply.cache_control.no_store
    original = reply.get_json()
    assert original['staff_uids'] == ['11223344', 'ABCDEF12']
    signed(client, staff)
    assert 'staff_uids' not in client.get(LIVE).get_json()
    staff.is_active = False
    db.session.commit()
    assert status(client, event_id=identity).get_json() == dict(original, staff_uids=['ABCDEF12'])


@pytest.mark.parametrize('count,fits', [(161, True), (162, False)])
def test_status_staff_cache_is_all_or_nothing(rig, count, fits):
    client, _, _, staff, _ = rig
    staff.rfid_uid = None
    db.session.add_all(User(full_name='Test', institutional_id=f'test-{i}', email=f'test-{i}@utem.edu.my',
        role=Role.STAFF, email_verified_at=now(), rfid_uid=f'{i:020X}', password_hash='unused') for i in range(count))
    db.session.commit()
    identity = str(uuid4())
    for _ in range(2):
        reply = status(client, event_id=identity)
        assert len(reply.data) <= 8192
        assert ('staff_uids' in reply.get_json()) is fits
        if fits:
            assert len(reply.get_json()['staff_uids']) == count


def test_status_response_body_limit_preserves_clearance_fields(app):
    from app.esp32 import status_response

    with patch('app.esp32.STATUS_RESPONSE_BYTES', 80):
        response, code = status_response(dict(ok=True, staff_uids=['A' * 100], maintenance_clearance_id='receipt'), 200)
    assert code == 200 and response.get_json() == dict(ok=True, maintenance_clearance_id='receipt')


def test_controller_clearance_single_delivery_and_clean_followup(rig):
    client, order, component, staff, assignment = rig
    locker = db.session.get(Locker, assignment.locker_id)
    assert status(client, fault=True, halted=True).status_code == 200
    signed(client, db.session.get(User, order.student_id))
    url = controller_url(assignment)
    assert client.post(url, data={'csrf_token': csrf(client, '/student/requests')}).status_code == 403
    signed(client, staff)
    assert client.get(LIVE).get_json()['lockers'][0]['controller_clear_url'] == url
    assert client.post(url).status_code == 400
    form = {'csrf_token': csrf(client, PAGE)}
    assert client.post(url, data=form).status_code == 302
    assert client.post(url, data=form).status_code == 400
    assert client.get(LIVE).get_json()['lockers'][0]['controller_clear_pending']
    assert locker.inspection_fault and scan(client, staff.rfid_uid)['decision'] == 'DENY'
    identity = str(uuid4())
    data = status(client, fault=True, halted=True, event_id=identity).get_json()
    assert data['clear_fault_locker_id'] == 'L01'
    UUID(data.pop('clear_fault_token'))
    data.pop('clear_fault_locker_id')
    assert status(client, fault=True, halted=True, event_id=identity).get_json() == data
    assert status(client, fault=True, halted=True, event_id=identity, state='OPEN').status_code == 409
    assert 'clear_fault_token' not in status(client, fault=True, halted=True).get_json()
    assert locker.inspection_fault
    assert status(client).status_code == 200
    assert not locker.inspection_fault and locker.door_state == DoorState.CLOSED
    assert db.session.query(AuditEvent).filter_by(action='REQUEST_CONTROLLER_FAULT_CLEARANCE', actor_id=staff.id).count() == 1
    assert db.session.query(AuditEvent).filter_by(action='CLEAR_LOCKER_INSPECTION', actor_id=staff.id).count() == 1
    assert not assignment.released_at and order.status == RequestStatus.APPROVED_PENDING_PACKING
    assert component.reserved_stock == 2 and db.session.query(AccessSession).count() == 0


@pytest.mark.parametrize('reason', ['expiry', 'boot', 'open', 'unknown'])
def test_controller_clearance_unsafe_or_expired_snapshot(rig, reason):
    client, _, _, staff, assignment = rig
    status(client, fault=True)
    signed(client, staff)
    assert client.post(controller_url(assignment), data={'csrf_token': csrf(client, PAGE)}).status_code == 302
    with patch('app.esp32.now', return_value=now() + timedelta(seconds=46 if reason == 'expiry' else 0)):
        assert 'clear_fault_token' not in status(client, fault=True, boot=reason == 'boot',
            state={'open': 'OPEN', 'unknown': 'UNKNOWN'}.get(reason, 'CLOSED')).get_json()
    assert 'clear_fault_token' not in status(client, fault=True).get_json()


def test_replayed_heartbeat_cannot_refresh_clearance_evidence(rig):
    client, _, _, staff, assignment = rig
    identity = str(uuid4())
    assert status(client, fault=True, event_id=identity).status_code == 200
    later = now() + timedelta(seconds=46)
    with patch('app.esp32.now', return_value=later):
        assert status(client, fault=True, event_id=identity).status_code == 200
    signed(client, staff)
    with patch('app.portal.now', return_value=later):
        assert client.get(LIVE).get_json()['device']['online']
        assert client.post(controller_url(assignment), data={'csrf_token': csrf(client, PAGE)}).status_code == 400


def test_physical_receipt_waits_for_active_cycle_and_dedupes_across_event_ids(rig):
    client, order, component, staff, assignment = rig
    session = scan(client, staff.rfid_uid)
    assert event(client, session, 'OPEN').status_code == 200
    receipt = str(uuid4())
    report = dict(maintenance_cleared_uid='11:22:33:44', maintenance_clearance_id=receipt)
    deferred_event = str(uuid4())
    body = status(client, boot=True, event_id=deferred_event, **report).get_json()
    assert body['lockers'][0]['inspection_required'] and 'maintenance_clearance_id' not in body
    locker = db.session.get(Locker, assignment.locker_id)
    assert locker.inspection_fault and db.session.query(AccessSession).one().state == AccessState.OPENED
    assert order.status == RequestStatus.LOADING_IN_PROGRESS and component.reserved_stock == 2
    signed(client, staff)
    assert status(client, fault=True).status_code == 200
    assert client.post(controller_url(assignment), data={'csrf_token': csrf(client, PAGE)}).status_code == 400
    assert event(client, session, 'CLOSED').status_code == 200
    identity = str(uuid4())
    clean = status(client, boot=True, event_id=identity, **report).get_json()
    assert clean['maintenance_clearance_id'] == receipt and not clean['lockers'][0]['inspection_required']
    live = client.get(LIVE).get_json()
    assert not live['device']['fault'] and not live['device']['halted']
    assert not live['lockers'][0]['inspection_fault'] and live['lockers'][0]['clear_url'] is None
    assert not locker.inspection_fault and order.status == RequestStatus.READY_FOR_COLLECTION
    assert status(client, 'OPEN', fault=True).get_json()['lockers'][0]['inspection_required']
    assert status(client, **report).get_json()['maintenance_clearance_id'] == receipt
    assert status(client, boot=True, event_id=identity, **report).get_json()['maintenance_clearance_id'] == receipt
    assert status(client, boot=True, event_id=deferred_event, **report).get_json()['maintenance_clearance_id'] == receipt
    assert not locker.inspection_fault  # A secured bay releases the latch; duplicates cannot re-clear it.
    audit = db.session.query(AuditEvent).filter_by(action='MAINTENANCE_FAULT_CLEARED').one()
    assert audit.entity_reference == receipt and audit.actor_id == staff.id and audit.details == {'locker': 'L01'}
    assert not assignment.released_at and component.reserved_stock == 2


def test_bad_physical_receipts_never_issue_clearance(rig):
    client, *_ = rig
    status(client, 'OPEN', fault=True)
    for kwargs in (dict(maintenance_clearance_id=str(uuid4())), dict(maintenance_cleared_uid=23),
                   dict(maintenance_cleared_uid='11223344', maintenance_clearance_id='invalid')):
        assert status(client, **kwargs).status_code == 400
    data = status(client, maintenance_cleared_uid='AABBCCDD', maintenance_clearance_id=str(uuid4())).get_json()
    assert 'maintenance_clearance_id' not in data
    # A rejected receipt never issues a clearance. The secured bay releases the latch
    # through the auto-clear path, which is audited separately.
    assert not db.session.query(Locker).filter_by(code='L01').one().inspection_fault
    assert db.session.query(AuditEvent).filter_by(action='MAINTENANCE_FAULT_CLEARED').count() == 0
    assert db.session.query(AuditEvent).filter_by(action='LOCKER_INSPECTION_AUTO_CLEARED').count() >= 1
