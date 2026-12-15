"""Regression coverage for the PR review hardening (health proof, command safety, replay, card mode)."""
from uuid import uuid4

from app.extensions import db
from app.models import AuditEvent, Locker, LockerCommand, RFIDEnrollmentSession, User
from tests.test_locker_operations import status
from tests.test_phase2 import csrf, signed
from tests.test_phase3 import device_status, post, rig  # noqa: F401  (rig is a fixture)

DOORS_CLOSED = {'L01': 'CLOSED', 'L02': 'UNKNOWN', 'L03': 'UNKNOWN', 'L04': 'UNKNOWN'}


def test_omitted_fault_flags_cannot_clear_an_inspection_fault(app, rig):
    client, order, component, staff, assignment = rig
    locker = db.session.get(Locker, assignment.locker_id)
    assert status(client, 'OPEN', fault=True).get_json()['lockers'][0]['inspection_required']
    db.session.expire_all()
    assert db.session.get(Locker, assignment.locker_id).inspection_fault

    # A closed report that omits fault/halted is not proof of health: it must not clear.
    response = post(client, 'status', boot=False, doors=DOORS_CLOSED)
    assert response.status_code == 200
    db.session.expire_all()
    assert db.session.get(Locker, assignment.locker_id).inspection_fault

    # Only an explicit healthy report clears the latch.
    status(client, fault=False, halted=False)
    db.session.expire_all()
    assert not db.session.get(Locker, assignment.locker_id).inspection_fault


def test_queued_command_is_discarded_when_the_next_report_is_not_healthy(app, rig):
    client, order, component, staff, assignment = rig
    fresh = device_status(client).get_json()
    # The controller's fail-closed guard relies on these fields in the status reply.
    assert fresh['lockers'][0]['inspection_fault'] is False
    signed(client, staff)
    assert client.post(f'/staff/lockers/{assignment.locker_id}/open',
                       data={'csrf_token': csrf(client, '/staff?tab=lockers')}).status_code == 302
    assert db.session.query(LockerCommand).count() == 1

    reply = device_status(client, fault=True).get_json()
    assert 'command_token' not in reply and 'command_kind' not in reply
    assert db.session.query(LockerCommand).count() == 0


def test_stored_status_response_never_replays_a_command(app, rig):
    client, order, component, staff, assignment = rig
    device_status(client)
    signed(client, staff)
    client.post(f'/staff/lockers/{assignment.locker_id}/open',
                data={'csrf_token': csrf(client, '/staff?tab=lockers')})
    payload = dict(event_id=str(uuid4()), device_id='FTKEK-ESP32-01', boot=False, fault=False,
                   halted=False, doors=DOORS_CLOSED)
    first = post(client, 'status', **payload).get_json()
    assert first['command_kind'] == 'open' and first['command_token']

    replay = post(client, 'status', **payload).get_json()
    assert 'command_token' not in replay and 'command_kind' not in replay


def test_staff_can_replace_their_own_card_by_tap(app, rig):
    client, order, component, staff, assignment = rig
    assert staff.rfid_uid == '11223344'
    signed(client, staff)
    token = csrf(client, '/staff?tab=lockers')
    assert device_status(client).status_code == 200
    started = client.post(f'/staff/accounts/{staff.id}/rfid/start', headers={'X-CSRFToken': token}, json={})
    assert started.status_code == 201, started.get_data(as_text=True)
    session = db.session.scalar(db.select(RFIDEnrollmentSession).filter_by(status='pending'))
    assert session.staff_managed is True and session.actor_id == staff.id == session.user_id

    tap = post(client, 'rfid-scan', uid='01:ab:23:cd:45:ef:67', locker_id='L01')
    assert tap.status_code == 200
    assert tap.json['lcd'] == {'line1': 'Card registered!', 'line2': 'Registration done'}
    db.session.expire_all()
    assert db.session.get(User, staff.id).rfid_uid == '01AB23CD45EF67'
    assert db.session.query(AuditEvent).filter_by(action='ACCOUNT_RFID_REPLACE', actor_id=staff.id).count() == 1


def test_calibration_accepts_a_signed_factor(app, rig):
    client, order, component, staff, assignment = rig
    device_status(client)
    signed(client, staff)
    token = csrf(client, '/staff?tab=lockers')
    client.post(f'/staff/lockers/{assignment.locker_id}/calibrate',
                data={'csrf_token': token, 'grams': '100'})
    reply = device_status(client).get_json()
    assert reply['command_kind'] == 'calibrate'
    device_status(client, command_token=reply['command_token'], command_kind='calibrate',
                  command_ok=True, cal_factor=-1234.5)
    db.session.expire_all()
    assert db.session.get(Locker, assignment.locker_id).cal_factor == -1234.5
