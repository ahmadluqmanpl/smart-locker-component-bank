"""The portable staff command channel: queue -> deliver on status -> acknowledge."""
import pytest

from app.extensions import db
from app.models import AuditEvent, Locker, LockerCommand, User
from tests.test_phase2 import csrf, signed
from tests.test_phase3 import device_status, rig


def staff_token(client):
    return csrf(client, '/staff?tab=lockers')


def test_open_command_delivered_then_acknowledged(app, rig):
    client, order, component, staff, assignment = rig
    device_status(client)  # fresh, closed report: the bay is command-ready
    signed(client, staff)

    response = client.post(f'/staff/lockers/{assignment.locker_id}/open',
                           data={'csrf_token': staff_token(client)})
    assert response.status_code == 302
    assert db.session.query(LockerCommand).count() == 1
    assert db.session.query(AuditEvent).filter_by(action='CONTROLLER_COMMAND_OPEN').count() == 1

    reply = device_status(client).get_json()
    assert reply['command_kind'] == 'open'
    assert reply['command_locker_id'] == 'L01'
    token = reply['command_token']

    device_status(client, command_token=token, command_kind='open', command_ok=True)
    # A second report must not re-deliver the consumed command.
    assert 'command_token' not in device_status(client).get_json()
    assert db.session.query(LockerCommand).count() == 0
    results = db.session.query(AuditEvent).filter_by(action='CONTROLLER_COMMAND_RESULT').all()
    assert len(results) == 1 and results[0].details['ok'] is True


def test_calibrate_command_stores_the_factor(app, rig):
    client, order, component, staff, assignment = rig
    device_status(client)
    signed(client, staff)

    response = client.post(f'/staff/lockers/{assignment.locker_id}/calibrate',
                           data={'csrf_token': staff_token(client), 'grams': '100'})
    assert response.status_code == 302

    reply = device_status(client).get_json()
    assert reply['command_kind'] == 'calibrate' and reply['command_grams'] == 100
    device_status(client, command_token=reply['command_token'], command_kind='calibrate',
                  command_ok=True, cal_factor=1234.5)

    db.session.expire_all()
    locker = db.session.get(Locker, assignment.locker_id)
    assert locker.cal_factor == pytest.approx(1234.5)


def test_tare_command_is_delivered(app, rig):
    client, order, component, staff, assignment = rig
    device_status(client)
    signed(client, staff)
    client.post(f'/staff/lockers/{assignment.locker_id}/tare', data={'csrf_token': staff_token(client)})
    reply = device_status(client).get_json()
    assert reply['command_kind'] == 'tare' and 'command_grams' not in reply


def test_queue_refused_while_device_is_faulted(app, rig):
    client, order, component, staff, assignment = rig
    device_status(client, fault=True)
    signed(client, staff)
    response = client.post(f'/staff/lockers/{assignment.locker_id}/open',
                           data={'csrf_token': staff_token(client)})
    assert response.status_code == 302  # rejected with a flash, not a 500
    assert db.session.query(LockerCommand).count() == 0
    assert db.session.query(AuditEvent).filter_by(action='CONTROLLER_COMMAND_OPEN').count() == 0


def test_only_staff_may_queue_commands(app, rig):
    client, order, component, staff, assignment = rig
    student = db.session.get(User, order.student_id)
    device_status(client)
    signed(client, student)
    token = csrf(client, '/catalogue')
    for path in ('/staff/lockers/1/open', '/staff/lockers/1/tare', '/staff/lockers/1/calibrate'):
        assert client.post(path, data={'csrf_token': token, 'grams': '100'}).status_code == 403
