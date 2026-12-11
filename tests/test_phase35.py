import hashlib
from datetime import timedelta
from unittest.mock import patch
import pytest
from app.extensions import db
from app.models import *
from app.services.notifications import reset_secret, dispatch_one
from tests.test_phase2 import setup, signed, csrf


def request_reset(client, email):
    return client.post('/forgot-password', data={'csrf_token': csrf(client, '/forgot-password'), 'email': email})


def reset_path():
    row = db.session.execute(db.select(NotificationOutbox).filter_by(template='password_reset').order_by(NotificationOutbox.id.desc())).scalars().first()
    token_id = row.payload['token_id']
    return f'/reset-password/{token_id}/{reset_secret(token_id)}'


def test_forgot_anti_enumeration(app, setup):
    client = app.test_client()
    known = request_reset(client, setup[0].email)
    unknown = request_reset(client, 'absent@example.com')
    assert known.status_code == unknown.status_code == 200
    message = b'If this account is eligible, a password reset email has been queued.'
    assert message in known.data and message in unknown.data
    assert db.session.query(PasswordResetToken).count() == 1
    for _ in range(8):
        request_reset(client, 'absent@example.com')
    assert request_reset(client, 'absent@example.com').status_code == 429


def test_valid_reset_login_reuse_and_outbox(app, setup):
    client = app.test_client()
    request_reset(client, setup[0].email)
    path = reset_path()
    token = db.session.execute(db.select(PasswordResetToken)).scalar_one()
    assert token.token_hash == hashlib.sha256(path.split('/')[-1].encode()).hexdigest()
    reset_form = client.get(path)
    assert reset_form.status_code == 200 and token.used_at is None
    assert b'minlength="8" maxlength="256"' in reset_form.data
    request_reset(client, setup[0].email)
    assert client.post(path, data={'csrf_token': csrf(client, path), 'password': 'Reset12!'}).status_code == 302
    assert all(row.used_at for row in db.session.execute(db.select(PasswordResetToken)).scalars())
    assert client.post(path, data={'csrf_token': csrf(client), 'password': 'other-password-123'}).status_code == 400
    assert client.post('/login', data={'csrf_token': csrf(client), 'email': setup[0].email, 'password': 'Reset12!'}).status_code == 302
    event = db.session.execute(db.select(AuditEvent).filter_by(action='PASSWORD_RESET')).scalar_one()
    assert event.details == {}
    with patch('app.services.notifications.smtplib.SMTP') as smtp:
        assert dispatch_one()
        message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
        assert message.is_multipart()
        assert 'Asia/Kuala_Lumpur' in message.get_body(preferencelist=('plain',)).get_content()
    assert db.session.execute(db.select(NotificationOutbox).order_by(NotificationOutbox.id)).scalars().first().payload == {}


def test_expired_reset_and_password_rules(app, setup):
    client = app.test_client()
    request_reset(client, setup[0].email)
    path = reset_path()
    assert client.post(path, data={'csrf_token': csrf(client, path), 'password': 'short'}).status_code == 400
    token = db.session.execute(db.select(PasswordResetToken)).scalar_one()
    token.expires_at = now() - timedelta(seconds=1)
    db.session.commit()
    assert client.post(path, data={'csrf_token': csrf(client), 'password': 'new-password-123'}).status_code == 400
    assert setup[0].check_password('test-password-123')


def test_disabled_dummy_reset(app, setup):
    lecturer = setup[1]
    lecturer.email = app.config['TEST_LECTURER_EMAIL']
    db.session.commit()
    client = app.test_client()
    request_reset(client, lecturer.email)
    path = reset_path()
    app.config['ENABLE_TEST_LECTURER'] = False
    assert request_reset(client, lecturer.email).status_code == 200
    assert db.session.query(PasswordResetToken).count() == 1
    assert client.post(path, data={'csrf_token': csrf(client), 'password': 'new-password-123'}).status_code == 400


def test_change_password(app, setup):
    client = app.test_client()
    assert client.get('/account/password').status_code == 302
    signed(client, setup[0])
    path = '/account/password'
    assert b'minlength="8" maxlength="256"' in client.get(path).data
    data = {'csrf_token': csrf(client, path), 'current_password': 'test-password-123'}
    for password in ('Short1!', 'x' * 257):
        assert client.post(path, data=dict(data, password=password)).status_code == 400
    assert client.post(path, data=dict(data, current_password='wrong', password='Change1!')).status_code == 400
    assert setup[0].check_password('test-password-123')
    assert client.post(path, data=dict(data, password='Change1!')).status_code == 302
    assert setup[0].check_password('Change1!')


def test_json_cart_flow_and_stock_caps(app, setup):
    client = app.test_client()
    signed(client, setup[0])
    path = f'/student/cart/items/{setup[3].id}'
    assert client.post(path, json={'quantity': 1}).status_code == 400
    headers = {'X-CSRFToken': csrf(client, '/catalogue')}
    assert client.post(path, json={'quantity': 2}, headers=headers).json['count'] == 2
    assert client.post(path, json={'quantity': 1}, headers=headers).json['count'] == 3
    assert client.patch(path, json={'quantity': 5}, headers=headers).json['count'] == 5
    assert client.patch(path, json={'quantity': 6}, headers=headers).status_code == 400
    assert client.patch(path, json={'quantity': 1.5}, headers=headers).status_code == 400
    assert client.get('/student/cart/items').json['count'] == 5
    assert client.delete(path, headers=headers).json['count'] == 0
    signed(client, setup[1])
    assert client.get('/student/cart/items').status_code == 403
