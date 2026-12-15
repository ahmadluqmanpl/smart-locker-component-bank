from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4
import pytest
from app.extensions import db
from app.models import *
from app.services.workflows import checkout, decide, assign, initiate_clearance
from app.services.hardware import expire, utc


@pytest.fixture
def rig(app):
    app.config.update(ESP32_API_KEY='test-key', ESP32_RATE_LIMIT=1000)
    users = []
    for role, uid in [(Role.STUDENT, 'AABBCCDD'), (Role.LECTURER, None), (Role.STAFF, '11223344')]:
        domain = '@student.utem.edu.my' if role == Role.STUDENT else '@utem.edu.my'
        user = User(full_name=role.value, institutional_id=role.value, email=role.value + domain,
            role=role, rfid_uid=uid, password_hash='unused', email_verified_at=now())
        db.session.add(user)
        users.append(user)
    component = Component(sku='P3', category='Test', subcategory='General', name='Board', physical_stock=10, item_type=ItemType.BORROW_ONLY)
    db.session.add(component)
    for i in range(1, 5):
        db.session.add(Locker(code=f'L0{i}', door_state=DoorState.CLOSED))
    db.session.commit()
    student, lecturer, staff = users
    order = checkout(student, {str(component.id): 2}, lecturer.id, 'Project', 'Test')
    decide(lecturer, order.id, True)
    locker = db.session.execute(db.select(Locker).filter_by(code='L01')).scalar_one()
    assignment = assign(staff, order.id, locker.id)
    db.session.commit()
    return app.test_client(), order, component, staff, assignment


def post(client, endpoint, **payload):
    payload.setdefault('event_id', str(uuid4()))
    payload.setdefault('device_id', 'FTKEK-ESP32-01')
    return client.post('/api/esp32/' + endpoint, json=payload, headers={'X-API-Key': 'test-key'})


def scan(client, uid):
    return post(client, 'rfid-scan', uid=uid).get_json()


def event(client, session, state, **extra):
    return post(client, 'door-event', access_session_id=session['access_session_id'], locker_id='L01',
        state=state, sequence=1 if state == 'OPEN' else 2, **extra)


def load(client):
    session = scan(client, '11223344')
    assert session['decision'] == 'ALLOW'
    assert event(client, session, 'OPEN').status_code == 200
    assert event(client, session, 'CLOSED').status_code == 200


def device_status(client, **extra):
    """Status heartbeat with all bays closed unless overridden (e.g. fault=True)."""
    payload = dict(boot=False, fault=False, halted=False,
                   doors={'L01': 'CLOSED', 'L02': 'UNKNOWN', 'L03': 'UNKNOWN', 'L04': 'UNKNOWN'})
    payload.update(extra)
    return post(client, 'status', **payload)


def test_full_cycle_replay_and_loan(app, rig):
    client, order, component, _, assignment = rig
    assert scan(client, 'DEADBEEF')['decision'] == 'DENY'
    assert scan(client, 'AABBCCDD')['decision'] == 'DENY'
    identity = str(uuid4())
    first = post(client, 'rfid-scan', uid='11:22:33:44', event_id=identity)
    session = first.get_json()
    assert post(client, 'rfid-scan', uid='11:22:33:44', event_id=identity).get_json() == session
    assert post(client, 'rfid-scan', uid='AABBCCDD', event_id=identity).status_code == 409
    # The door never opened, so the same staff card may re-pulse the same session.
    repeat = scan(client, '11223344')
    assert repeat['decision'] == 'ALLOW'
    assert repeat['access_session_id'] == session['access_session_id']
    assert event(client, session, 'CLOSED').status_code == 409
    assert event(client, session, 'OPEN').status_code == 200
    assert event(client, session, 'CLOSED').status_code == 200
    assert utc(order.expires_at) - utc(order.ready_at) == timedelta(hours=24)
    session = scan(client, 'aabbccdd')
    assert session['remaining_ready_count'] == 0
    assert event(client, session, 'OPEN').status_code == 200
    identity = str(uuid4())
    result = event(client, session, 'CLOSED', event_id=identity)
    assert result.get_json()['receipt_reference'] == f'RCPT-{order.id:06d}'
    assert event(client, session, 'CLOSED', event_id=identity).get_json() == result.get_json()
    assert component.physical_stock == 8 and component.reserved_stock == 0
    assert db.session.query(Loan).one().issued_quantity == 2
    assert assignment.released_at and order.status == RequestStatus.COLLECTED
    assert db.session.query(NotificationOutbox).filter_by(template='receipt').count() == 1


def test_expiry_boundary_and_recovery(app, rig):
    client, order, component, staff, assignment = rig
    load(client)
    boundary = utc(order.expires_at)
    with patch('app.esp32.now', return_value=boundary):
        assert scan(client, 'AABBCCDD')['decision'] == 'DENY'
    expire(boundary)
    expire(boundary)
    assert order.status == RequestStatus.EXPIRED_UNCLAIMED and component.reserved_stock == 2
    assert db.session.query(NotificationOutbox).filter(NotificationOutbox.template.in_(['expired_student', 'expired_staff'])).count() == 2
    assert scan(client, '11223344')['action'] == 'staff_maintenance_unlock'
    initiate_clearance(staff, order.id)
    db.session.commit()
    identity = str(uuid4())
    grant = post(client, 'rfid-scan', uid=staff.rfid_uid, event_id=identity).get_json()
    assert grant['action'] == 'staff_maintenance_unlock' and 'access_session_id' not in grant
    from tests.test_locker_operations import status
    assert status(client, 'CLOSED', maintenance_access_id=identity).status_code == 200
    assert assignment.clearance_confirmed_at is None
    assert status(client, 'OPEN', maintenance_access_id=identity).status_code == 200
    assert status(client, 'CLOSED', maintenance_access_id=identity).status_code == 200
    assert component.reserved_stock == 2 and assignment.clearance_confirmed_at
    initiate_clearance(staff, order.id)
    db.session.commit()
    assert component.reserved_stock == 0 and component.physical_stock == 10
    assert assignment.released_at and order.status == RequestStatus.EXPIRED_UNCLAIMED


@pytest.mark.parametrize('opened', [False, True])
def test_active_preexpiry_and_abandoned(app, rig, opened):
    client, order, component, _, _ = rig
    load(client)
    boundary = utc(order.expires_at)
    with patch('app.esp32.now', return_value=boundary - timedelta(seconds=1)):
        session = scan(client, 'AABBCCDD')
        if opened:
            assert event(client, session, 'OPEN').status_code == 200
    expire(boundary)
    assert order.status == RequestStatus.READY_FOR_COLLECTION
    # Step past the configured authorization window, whatever it is, so an unopened
    # session no longer protects the order from expiring.
    window = int(app.config['AUTHORIZATION_WINDOW_SECONDS'])
    expire(boundary + timedelta(seconds=window + 60))
    if opened:
        assert order.status == RequestStatus.READY_FOR_COLLECTION
        assert event(client, session, 'CLOSED').status_code == 200
    else:
        assert order.status == RequestStatus.EXPIRED_UNCLAIMED


def test_boot_snapshot_never_completes(app, rig):
    client, order, _, _, _ = rig
    session = scan(client, '11223344')
    response = post(client, 'status', boot=True, doors={f'L0{i}': 'CLOSED' for i in range(1, 5)})
    assert response.status_code == 200
    assert response.get_json()['lockers'][0]['inspection_required']
    assert order.status == RequestStatus.LOADING_IN_PROGRESS
    assert event(client, session, 'CLOSED').status_code == 409


def test_api_validation_and_limits(app, rig):
    client, *_ = rig
    assert client.post('/api/esp32/rfid-scan', json={}).status_code == 401
    assert client.post('/api/esp32/rfid-scan', data='x', headers={'X-API-Key': 'test-key'}).status_code == 415
    assert client.post('/api/esp32/rfid-scan', data='x' * 5000, content_type='application/json', headers={'X-API-Key': 'test-key'}).status_code == 413
    assert post(client, 'rfid-scan', uid='invalid').status_code == 400
    assert post(client, 'door-event', access_session_id=str(uuid4()), locker_id='L01', state='OPEN', sequence=1).status_code == 404
    app.config['ESP32_RATE_LIMIT'] = 0
    assert post(client, 'rfid-scan', uid='AABBCCDD').status_code == 429


def test_wrong_locker_and_database_unavailable(app, rig):
    from sqlalchemy.exc import OperationalError
    client, *_ = rig
    session = scan(client, '11223344')
    response = post(client, 'door-event', access_session_id=session['access_session_id'], locker_id='L02', state='OPEN', sequence=1)
    assert response.status_code == 409
    with patch('app.esp32.process', side_effect=OperationalError('safe', {}, Exception())):
        response = post(client, 'rfid-scan', uid='AABBCCDD')
    assert response.status_code == 503 and response.get_json()['error']['retryable']


def test_oldest_ready_selection(app, rig):
    app.config['COMMISSIONED_LOCKERS'] = {'L01', 'L02'}
    client, order, component, staff, _ = rig
    load(client)
    other = checkout(db.session.get(User, order.student_id), {str(component.id): 1}, order.lecturer_id, 'Second', 'Test')
    decide(db.session.get(User, order.lecturer_id), other.id, True)
    locker = db.session.execute(db.select(Locker).filter_by(code='L02')).scalar_one()
    assign(staff, other.id, locker.id)
    db.session.commit()
    session = scan(client, '11223344')
    for state, sequence in [('OPEN', 1), ('CLOSED', 2)]:
        assert post(client, 'door-event', access_session_id=session['access_session_id'], locker_id='L02', state=state, sequence=sequence).status_code == 200
    result = scan(client, 'AABBCCDD')
    assert result['locker_id'] == 'L01' and result['remaining_ready_count'] == 1
