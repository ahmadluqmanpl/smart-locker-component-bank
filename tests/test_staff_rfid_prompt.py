"""Staff without a linked RFID card are asked to tap one after logging in."""
from app.extensions import db
from app.models import User
from tests.test_locker_operations import status
from tests.test_phase2 import csrf, setup  # noqa: F401  (setup is a fixture)
from tests.test_phase3 import post, rig  # noqa: F401  (rig is a fixture)


def _login_staff(client, staff):
    return client.post('/login', data={'csrf_token': csrf(client), 'email': staff.email,
                                       'password': 'test-password-123'})


def test_login_prompts_a_staff_member_without_a_card(app, setup):
    staff = setup[2]
    client = app.test_client()
    response = _login_staff(client, staff)
    assert response.status_code == 302
    page = client.get(response.location, follow_redirects=True).get_data(as_text=True)
    assert 'Link your staff RFID card' in page
    assert 'data-staff-rfid-start' in page
    assert 'name="rfid_uid"' not in page  # tapping only: no manual UID field


def test_login_does_not_prompt_when_a_card_is_linked(app, setup):
    staff = setup[2]
    staff.rfid_uid = '11223344'
    db.session.commit()
    client = app.test_client()
    response = _login_staff(client, staff)
    page = client.get(response.location, follow_redirects=True).get_data(as_text=True)
    assert 'Link your staff RFID card' not in page


def test_student_login_never_shows_the_staff_prompt(app, setup):
    client = app.test_client()
    response = client.post('/login', data={'csrf_token': csrf(client), 'email': setup[0].email,
                                           'password': 'test-password-123'})
    assert response.status_code == 302
    assert 'Link your staff RFID card' not in client.get(response.location, follow_redirects=True).get_data(as_text=True)


def test_staff_can_dismiss_the_prompt_for_this_session(app, setup):
    staff = setup[2]
    client = app.test_client()
    _login_staff(client, staff)
    token = csrf(client, '/staff')
    assert client.post('/staff/rfid/dismiss', data={'csrf_token': token}).status_code == 302
    assert 'Link your staff RFID card' not in client.get('/staff').get_data(as_text=True)
    # Next login asks again: the account still has no card.
    _login_staff(client, staff)
    assert 'Link your staff RFID card' in client.get('/staff').get_data(as_text=True)


def test_staff_can_link_a_card_by_tapping_it(app, rig):
    client, order, component, staff, assignment = rig
    staff.rfid_uid = None
    staff.set_password('test-password-123')
    db.session.commit()
    assert _login_staff(client, staff).status_code == 302
    token = csrf(client, '/staff')
    assert status(client).status_code == 200
    started = client.post('/staff/rfid/start', headers={'X-CSRFToken': token}, json={})
    assert started.status_code == 201, started.get_data(as_text=True)
    tap = post(client, 'rfid-scan', uid='ab:cd:01:23', locker_id='L01')
    assert tap.status_code == 200
    assert tap.json['lcd'] == {'line1': 'Card registered!', 'line2': 'Registration done'}
    db.session.expire_all()
    assert db.session.get(User, staff.id).rfid_uid == 'ABCD0123'
    page = client.get('/staff').get_data(as_text=True)
    assert 'Link your staff RFID card' not in page


def test_prompt_rejects_a_card_owned_by_another_account(app, rig):
    client, order, component, staff, assignment = rig
    staff.rfid_uid = None
    staff.set_password('test-password-123')
    db.session.commit()
    assert _login_staff(client, staff).status_code == 302
    token = csrf(client, '/staff')
    assert status(client).status_code == 200
    assert client.post('/staff/rfid/start', headers={'X-CSRFToken': token}, json={}).status_code == 201
    tap = post(client, 'rfid-scan', uid='AABBCCDD', locker_id='L01')  # the rig's student already owns this card
    assert tap.status_code == 200
    assert tap.json['lcd'] == {'line1': 'Card unavailable', 'line2': 'See staff'}
    snap = client.post('/staff/rfid/status', headers={'X-CSRFToken': token}, json={}).json
    assert snap['session']['status'] == 'failed'
    assert snap['session']['error_code'] == 'CARD_ALREADY_LINKED'
    db.session.expire_all()
    assert db.session.get(User, staff.id).rfid_uid is None
