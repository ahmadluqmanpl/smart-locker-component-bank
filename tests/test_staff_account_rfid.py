import pytest

from app.extensions import db
from app.models import AuditEvent, User
from app.services import rfid
from tests.test_phase2 import csrf, setup, signed


ACCOUNTS = '/staff/accounts?role=student'


def account_events():
    return db.session.scalars(db.select(AuditEvent).order_by(AuditEvent.id)).all()


def test_activation_only_preserves_rfid_and_ignores_injected_uid(app, setup):
    student, _, staff, _ = setup
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = app.test_client()
    signed(client, staff)
    token = csrf(client, ACCOUNTS)
    post = {'csrf_token': token, 'user_id': student.id}

    assert client.post(ACCOUNTS, data=post).status_code == 302
    db.session.refresh(student)
    assert student.rfid_uid == 'AABBCCDD' and not student.is_active
    assert client.post(ACCOUNTS, data=dict(post, is_active='on', rfid_uid='11223344')).status_code == 302
    db.session.refresh(student)
    assert student.rfid_uid == 'AABBCCDD' and student.is_active
    assert [event.details for event in account_events()] == [
        {'active': False, 'rfid_bound': True}, {'active': True, 'rfid_bound': True},
    ]


def test_staff_rfid_actions_are_separate_normalized_and_audited(app, setup):
    student, _, staff, _ = setup
    client = app.test_client()
    signed(client, staff)
    path = f'/staff/accounts/{student.id}/rfid'
    token = csrf(client, ACCOUNTS)
    for action, raw, canonical in (
        ('bind', ' aa:bb-cc dd ', 'AABBCCDD'),
        ('replace', '01:ab:23:cd:45:ef:67', '01AB23CD45EF67'),
        ('remove', '', None),
    ):
        response = client.post(path, data={'csrf_token': token, 'action': action,
                                           'rfid_uid': raw, 'q': 'ABC'})
        assert response.status_code == 302
        assert response.location == f'{ACCOUNTS}&q=ABC'
        db.session.refresh(student)
        assert student.rfid_uid == canonical and student.is_active

    assert [(event.action, event.actor_id, event.entity_type, event.entity_reference, event.details)
            for event in account_events()] == [
        (f'ACCOUNT_RFID_{action}', staff.id, 'user', str(student.id), {})
        for action in ('BIND', 'REPLACE', 'REMOVE')
    ]


def test_staff_rfid_rejects_invalid_and_duplicate_without_replacing_card(app, setup):
    student, _, staff, _ = setup
    student.rfid_uid = '11223344'
    # Simulate a legacy row with lower-case data by bypassing the model validator.
    db.session.execute(db.update(User).where(User.id == staff.id).values(rfid_uid='aabbccdd'))
    db.session.commit()
    client = app.test_client()
    signed(client, staff)
    token = csrf(client, ACCOUNTS)
    path = f'/staff/accounts/{student.id}/rfid'
    fields = {'csrf_token': token, 'action': 'replace'}

    for value, status, message in (
        ('', 400, b'Enter a valid RFID UID'),
        ('NOTAUID!', 400, b'Enter a valid RFID UID'),
        ('AA:BB:CC:DD', 409, b'This RFID card is already registered to another account.'),
    ):
        response = client.post(path, data=dict(fields, rfid_uid=value))
        assert response.status_code == status and message in response.data
        assert not value or value.encode() not in response.data
        db.session.refresh(student)
        assert student.rfid_uid == '11223344'
    assert account_events() == []


def test_staff_rfid_database_conflict_rolls_back_audit_and_assignment(app, setup, monkeypatch):
    student, _, staff, _ = setup
    staff.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = app.test_client()
    signed(client, staff)
    token = csrf(client, ACCOUNTS)
    path = f'/staff/accounts/{student.id}/rfid'
    # Simulate a stale precheck: the real UNIQUE constraint must still reject the write.
    monkeypatch.setattr(rfid, 'uid_owner', lambda uid: None)
    fields = {'csrf_token': token, 'action': 'bind', 'rfid_uid': 'aabbccdd'}
    response = client.post(path, data=fields)
    assert response.status_code == 409
    assert b'This RFID card is already registered to another account.' in response.data
    assert b'AABBCCDD' not in response.data
    assert student.rfid_uid is None and account_events() == []
    assert client.post(path, data=dict(fields, rfid_uid='11223344')).status_code == 302


@pytest.mark.parametrize('q', ('ABC', 'no-match'))
def test_staff_account_rows_never_render_stored_uid(app, setup, q):
    student, _, staff, _ = setup
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = app.test_client()
    signed(client, staff)
    html = client.get(f'{ACCOUNTS}&q={q}').data
    assert b'AABBCCDD' not in html
    assert (b'data-account="Student abc@student.utem.edu.my ABC" hidden' in html) == (q == 'no-match')
    assert b'>Registered</span>' in html
    assert b'name="action" value="replace"' in html and b'name="action" value="remove"' in html


def test_staff_rfid_requires_staff_role_and_csrf(app, setup):
    student, lecturer, staff, _ = setup
    client = app.test_client()
    path = f'/staff/accounts/{student.id}/rfid'
    fields = {'action': 'bind', 'rfid_uid': 'AABBCCDD'}
    signed(client, staff)
    assert client.post(path, data=fields).status_code == 400
    token = csrf(client, ACCOUNTS)
    for actor in (student, lecturer):
        signed(client, actor)
        assert client.post(path, data=dict(fields, csrf_token=token)).status_code == 403
    assert student.rfid_uid is None and account_events() == []
