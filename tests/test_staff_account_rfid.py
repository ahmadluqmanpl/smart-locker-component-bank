"""Accounts page: cards are linked/replaced by tapping at the reader (no UID typing)."""
from app.extensions import db
from app.models import AuditEvent, Role, User
from tests.test_locker_operations import status
from tests.test_phase2 import csrf, setup, signed  # noqa: F401  (setup is a fixture)
from tests.test_phase3 import post, rig  # noqa: F401  (rig is a fixture)

ACCOUNTS = '/staff/accounts?role=student'


def account_events():
    return db.session.scalars(db.select(AuditEvent).order_by(AuditEvent.id)).all()


def _student():
    return db.session.scalar(db.select(User).filter_by(role=Role.STUDENT))


def _start(client, token, user_id):
    return client.post(f'/staff/accounts/{user_id}/rfid/start', headers={'X-CSRFToken': token}, json={})


def test_activation_only_preserves_rfid_and_ignores_injected_uid(app, setup):
    student, _, staff, _ = setup
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = app.test_client()
    signed(client, staff)
    token = csrf(client, ACCOUNTS)
    post_ = {'csrf_token': token, 'user_id': student.id}

    assert client.post(ACCOUNTS, data=post_).status_code == 302
    db.session.refresh(student)
    assert student.rfid_uid == 'AABBCCDD' and not student.is_active
    assert client.post(ACCOUNTS, data=dict(post_, is_active='on', rfid_uid='11223344')).status_code == 302
    db.session.refresh(student)
    assert student.rfid_uid == 'AABBCCDD' and student.is_active
    assert [event.details for event in account_events()] == [
        {'active': False, 'rfid_bound': True}, {'active': True, 'rfid_bound': True},
    ]


def test_staff_removes_a_card_and_the_old_manual_bind_is_gone(app, setup):
    student, _, staff, _ = setup
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = app.test_client()
    signed(client, staff)
    token = csrf(client, ACCOUNTS)
    path = f'/staff/accounts/{student.id}/rfid'

    rejected = client.post(path, data={'csrf_token': token, 'action': 'bind', 'rfid_uid': '11223344'})
    assert rejected.status_code == 400
    assert b'tap' in rejected.data
    db.session.refresh(student)
    assert student.rfid_uid == 'AABBCCDD'

    response = client.post(path, data={'csrf_token': token, 'action': 'remove', 'q': 'ABC'})
    assert response.status_code == 302
    assert response.location == f'{ACCOUNTS}&q=ABC'
    db.session.refresh(student)
    assert student.rfid_uid is None and student.is_active
    assert [(event.action, event.actor_id) for event in account_events()] == [('ACCOUNT_RFID_REMOVE', staff.id)]


def test_account_rows_offer_tap_buttons_and_never_render_a_uid(app, setup):
    student, _, staff, _ = setup
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = app.test_client()
    signed(client, staff)
    html = client.get(ACCOUNTS).data
    assert b'AABBCCDD' not in html
    assert b'data-rfid-row' in html and b'data-rfid-start' in html
    assert b'name="rfid_uid"' not in html
    assert b'Register card by tap' not in html   # this student already has a card
    assert b'Replace card by tap' in html
    assert b'name="action" value="remove"' in html


def test_staff_binds_a_card_by_tap(app, rig):
    client, order, component, staff, assignment = rig
    student = _student()
    student.rfid_uid = None
    db.session.commit()
    signed(client, staff)
    token = csrf(client, ACCOUNTS)
    assert status(client).status_code == 200
    started = _start(client, token, student.id)
    assert started.status_code == 201, started.get_data(as_text=True)
    assert started.json['session']['status'] == 'pending'

    tap = post(client, 'rfid-scan', uid='ab:cd:01:23', locker_id='L01')
    assert tap.status_code == 200
    assert tap.json['lcd'] == {'line1': 'Card registered!', 'line2': 'Registration done'}
    db.session.expire_all()
    assert db.session.get(User, student.id).rfid_uid == 'ABCD0123'
    audit = db.session.query(AuditEvent).filter_by(action='ACCOUNT_RFID_BIND').one()
    assert audit.actor_id == staff.id
    assert audit.details == {'target_user_id': student.id, 'locker_id': 'L01'}
    snap = client.post(f'/staff/accounts/{student.id}/rfid/status', headers={'X-CSRFToken': token}, json={})
    assert snap.json['registered'] is True and snap.json['session']['status'] == 'completed'


def test_staff_replaces_an_existing_card_by_tap(app, rig):
    client, order, component, staff, assignment = rig
    student = _student()
    assert student.rfid_uid == 'AABBCCDD'
    signed(client, staff)
    token = csrf(client, ACCOUNTS)
    assert status(client).status_code == 200
    started = _start(client, token, student.id)
    assert started.status_code == 201
    tap = post(client, 'rfid-scan', uid='01:ab:23:cd:45:ef:67', locker_id='L01')
    assert tap.status_code == 200
    db.session.expire_all()
    assert db.session.get(User, student.id).rfid_uid == '01AB23CD45EF67'
    audit = db.session.query(AuditEvent).filter_by(action='ACCOUNT_RFID_REPLACE').one()
    assert audit.actor_id == staff.id


def test_tap_card_owned_by_another_account_is_rejected(app, rig):
    client, order, component, staff, assignment = rig
    student = _student()
    student.rfid_uid = None
    db.session.commit()
    signed(client, staff)
    token = csrf(client, ACCOUNTS)
    assert status(client).status_code == 200
    assert _start(client, token, student.id).status_code == 201
    tap = post(client, 'rfid-scan', uid='11223344', locker_id='L01')  # staff's own card
    assert tap.status_code == 200
    assert tap.json['lcd'] == {'line1': 'Card unavailable', 'line2': 'See staff'}
    snap = client.post(f'/staff/accounts/{student.id}/rfid/status', headers={'X-CSRFToken': token}, json={})
    assert snap.json['session']['status'] == 'failed'
    assert snap.json['session']['error_code'] == 'CARD_ALREADY_LINKED'
    db.session.expire_all()
    assert db.session.get(User, student.id).rfid_uid is None


def test_staff_can_cancel_the_window(app, rig):
    client, order, component, staff, assignment = rig
    student = _student()
    student.rfid_uid = None
    db.session.commit()
    signed(client, staff)
    token = csrf(client, ACCOUNTS)
    assert status(client).status_code == 200
    started = _start(client, token, student.id)
    assert started.status_code == 201
    session_id = started.json['session']['id']
    cancelled = client.post(f'/staff/accounts/{student.id}/rfid/cancel',
                            headers={'X-CSRFToken': token}, json={'session_id': session_id})
    assert cancelled.status_code == 200
    assert cancelled.json['session']['status'] == 'cancelled'


def test_staff_rfid_endpoints_require_staff_role_and_csrf(app, setup):
    student, lecturer, staff, _ = setup
    client = app.test_client()
    base = f'/staff/accounts/{student.id}/rfid'
    signed(client, staff)
    for endpoint in ('start', 'status'):
        assert client.post(f'{base}/{endpoint}', json={}).status_code == 400
    assert client.post(f'{base}/cancel', json={'session_id': 1}).status_code == 400
    token = csrf(client, ACCOUNTS)
    for actor in (student, lecturer):
        signed(client, actor)
        assert client.post(f'{base}/start', headers={'X-CSRFToken': token}, json={}).status_code == 403
