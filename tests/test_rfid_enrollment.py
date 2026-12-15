from datetime import timedelta
from uuid import uuid4

import pytest

from app.extensions import db
from app.models import (AccessSession, AuditEvent, DevicePresence, InventoryMovement, Locker,
                        RFIDEnrollmentSession, Role, User)
from app.services.presence import utc
from tests.test_locker_operations import status
from tests.test_phase2 import csrf, signed
from tests.test_phase3 import event, load, post, rig, scan

ROOT = '/student/rfid'


@pytest.fixture
def enrollment(rig):
    _, order, _, _, _ = rig
    student = db.session.get(User, order.student_id)
    student.rfid_uid = None
    db.session.commit()
    signed(rig[0], student)
    token = csrf(rig[0])
    return rig[0], student, {'X-CSRFToken': token}


def command(enrollment, name='start', **data):
    client, _, headers = enrollment
    return client.post(f'{ROOT}/{name}', headers=headers, json=data)


def assert_no_grant(body):
    assert body['grant'] is False and body['unlock_ms'] == 0
    assert (body['decision'], body['action']) == ('DENY', 'NONE')
    assert 'access_session_id' not in body


def test_enrollment_tap_only_binds_uid(rig, enrollment):
    client, student, _ = enrollment
    _, order, component, staff, assignment = rig
    assert status(client).status_code == 200
    locker = db.session.get(Locker, assignment.locker_id)

    def snapshot():
        return (component.physical_stock, component.reserved_stock, locker.state, locker.door_state,
                locker.last_event_at, order.status, assignment.released_at,
                db.session.query(InventoryMovement).count(), db.session.query(AccessSession).count())

    before = snapshot()
    start = command(enrollment)
    assert start.status_code == 201
    assert start.json['session']['remaining_seconds'] == 60
    assert start.json['locker_id'] == locker.code == 'L01'
    identity = str(uuid4())
    assert post(client, 'rfid-scan', uid='ab:cd:01:23', locker_id='L02').status_code == 400
    assert command(enrollment, 'status').json['session']['status'] == 'pending'
    tap = post(client, 'rfid-scan', uid='ab:cd:01:23', locker_id='L01', event_id=identity)
    assert tap.status_code == 200
    assert_no_grant(tap.json)
    assert tap.json['lcd']['line1'] == 'Card registered!'
    assert post(client, 'rfid-scan', uid='ab:cd:01:23', locker_id='L01', event_id=identity).json == tap.json
    assert student.rfid_uid == 'ABCD0123'
    assert snapshot() == before
    session = db.session.get(RFIDEnrollmentSession, start.json['session']['id'])
    assert session.status == 'completed' and session.completed_at is not None
    assert session.expires_at - session.created_at == timedelta(seconds=60)
    assert command(enrollment, 'status').json['registered']
    audit = db.session.query(AuditEvent).filter_by(action='RFID_SELF_REGISTER').one()
    assert audit.actor_id == student.id and audit.entity_reference == str(student.id)
    assert audit.details == {'target_user_id': student.id, 'locker_id': 'L01'}
    assert status(client).json['staff_uids'] == [staff.rfid_uid]
    assert 'ABCD0123' not in client.get(ROOT).get_data(as_text=True)
    assert 'ABCD0123' not in command(enrollment, 'status').get_data(as_text=True)


@pytest.mark.parametrize('role,uid,code', [
    (Role.STUDENT, 'DEADBEEF', 'CARD_ALREADY_LINKED'),
    (Role.LECTURER, 'DEADBEEF', 'CARD_ALREADY_LINKED'),
    (Role.STAFF, '11:22:33:44', 'CARD_ALREADY_LINKED'),
    (None, 'not a UID', 'INVALID_UID'),
    (None, 11223344, 'INVALID_UID'),
])
def test_enrollment_bad_scan_is_consumed(rig, enrollment, role, uid, code):
    client, student, _ = enrollment
    owner = rig[3] if role == Role.STAFF else None
    if role in (Role.STUDENT, Role.LECTURER):
        owner = User(full_name='Card owner', institutional_id='owner', email='owner@utem.edu.my',
                     role=role, rfid_uid=uid, password_hash='unused', is_active=False)
        db.session.add(owner)
        db.session.commit()
    existing_uid = owner.rfid_uid if owner else None
    assert status(client).status_code == 200
    assert command(enrollment).status_code == 201
    result = post(client, 'rfid-scan', uid=uid)
    assert result.status_code == 200
    assert_no_grant(result.json)
    assert result.json['lcd'] == {'line1': 'Card unavailable', 'line2': 'See staff'}
    session = command(enrollment, 'status').json['session']
    assert session['status'] == 'failed' and session['error_code'] == code
    assert session['failure_reason']
    assert student.rfid_uid is None
    if owner:
        assert owner.rfid_uid == existing_uid
    assert not db.session.query(AccessSession).count()
    assert not db.session.query(AuditEvent).filter(AuditEvent.action.in_(
        ['RFID_SELF_REGISTER', 'STAFF_MAINTENANCE_UNLOCK'])).count()


@pytest.mark.parametrize('condition', ['registered', 'offline', 'fault', 'halted', 'unlocked', 'busy', 'uncommissioned'])
def test_enrollment_requires_available_reader(app, rig, enrollment, condition):
    client, student, _ = enrollment
    assert status(client, 'OPEN' if condition == 'unlocked' else 'CLOSED',
                  fault=condition == 'fault', halted=condition == 'halted').status_code == 200
    if condition == 'registered':
        student.rfid_uid = 'DEADBEEF'
    elif condition == 'offline':
        db.session.get(DevicePresence, app.config['ESP32_DEVICE_ID']).last_heartbeat_at -= timedelta(seconds=46)
    elif condition == 'busy':
        assert scan(client, rig[3].rfid_uid)['purpose'] == 'LOAD'
    elif condition == 'uncommissioned':
        app.config['COMMISSIONED_LOCKERS'] = frozenset()
    db.session.commit()
    response = command(enrollment)
    assert response.status_code == 409 and response.json['session'] is None
    assert response.json['reader_readiness'] == {'registered': 'online', 'offline': 'offline'}.get(condition, 'unavailable')
    assert db.session.query(RFIDEnrollmentSession).count() == 0


def test_cancel_timeout_and_new_window(enrollment, monkeypatch):
    client, student, _ = enrollment
    assert status(client).status_code == 200
    first = command(enrollment).json['session']['id']
    assert command(enrollment, 'cancel', session_id=first + 1).status_code == 409
    assert command(enrollment, 'cancel', session_id=first).json['session']['status'] == 'cancelled'
    assert scan(client, 'DEADBEEF')['decision'] == 'DENY'
    assert student.rfid_uid is None
    second = command(enrollment).json['session']['id']
    expires_at = utc(db.session.get(RFIDEnrollmentSession, second).expires_at)
    monkeypatch.setattr('app.services.rfid_enrollment.now', lambda: expires_at - timedelta(seconds=1))
    assert command(enrollment, 'status').json['session']['remaining_seconds'] == 1
    monkeypatch.setattr('app.esp32.now', lambda: expires_at)
    assert scan(client, 'DEADBEEF')['decision'] == 'DENY'
    assert student.rfid_uid is None
    monkeypatch.setattr('app.services.rfid_enrollment.now', lambda: expires_at)
    expired = command(enrollment, 'status').json['session']
    assert (expired['status'], expired['remaining_seconds'], expired['error_code']) == ('expired', 0, 'TIMED_OUT')
    # The heartbeat can refresh without opening a window. A new window gets its own sixty seconds.
    assert status(client).status_code == 200
    assert command(enrollment).json['session']['id'] != second


def test_fault_after_start_still_cannot_grant(rig, enrollment):
    client, student, _ = enrollment
    assert status(client).status_code == 200
    assert command(enrollment).status_code == 201
    assert status(client, fault=True).status_code == 200
    assert_no_grant(scan(client, rig[3].rfid_uid))
    assert command(enrollment, 'status').json['session']['error_code'] == 'READER_UNAVAILABLE'
    assert student.rfid_uid is None
    assert not db.session.query(AccessSession).count()


def test_registered_card_collects_only_on_a_later_scan(rig, enrollment):
    client, _, _ = enrollment
    _, order, component, _, _ = rig
    load(client)
    assert status(client).status_code == 200
    assert command(enrollment).status_code == 201
    identity = str(uuid4())
    capture = post(client, 'rfid-scan', uid='DEADBEEF', event_id=identity).json
    assert_no_grant(capture)
    assert post(client, 'rfid-scan', uid='DEADBEEF', event_id=identity).json == capture
    assert order.status.value == 'READY_FOR_COLLECTION' and component.reserved_stock == 2
    later = scan(client, 'DEADBEEF')
    assert later['purpose'] == 'COLLECT'
    assert event(client, later, 'CLOSED').status_code == 409
    assert event(client, later, 'OPEN').status_code == 200
    assert event(client, later, 'CLOSED').status_code == 200
    assert order.status.value == 'COLLECTED' and component.reserved_stock == 0


def test_enrollment_endpoints_require_csrf_and_eligible_role(rig, enrollment):
    client, _, headers = enrollment
    for route in ('start', 'cancel', 'status'):
        assert client.post(f'{ROOT}/{route}', json={}).status_code == 400
    lecturer = db.session.scalar(db.select(User).filter_by(role=Role.LECTURER))
    signed(client, lecturer)
    for route in ('start', 'cancel', 'status'):
        assert client.post(f'{ROOT}/{route}', headers=headers, json={}).status_code == 403
    signed(client, rig[3])  # staff use the same tap-enrollment flow to link their card
    assert client.post(f'{ROOT}/status', headers=headers, json={}).status_code == 200
