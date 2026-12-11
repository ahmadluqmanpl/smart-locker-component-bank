from datetime import timedelta

import pytest

from app.extensions import db
from app.models import NotificationOutbox, PasswordResetToken, Role, User, VerificationToken, now
from app.services.notifications import reset_secret, verification_secret
from tests.test_phase2 import csrf, setup, signed


@pytest.mark.parametrize('user_index,destination', [(0, '/catalogue'), (1, '/lecturer'), (2, '/staff')])
def test_change_password_returns_to_signed_in_role(app, setup, user_index, destination):
    user = setup[user_index]
    client = app.test_client()
    signed(client, user)
    path = '/account/password?next=https://example.org/'
    html = client.get(path).get_data(as_text=True)
    assert f'<a href="{destination}">Back to ' in html
    assert 'Back to login' not in html
    token = csrf(client, path)

    response = client.post(path, data={
        'csrf_token': token,
        'current_password': 'test-password-123',
        'password': 'new-password-123',
        'next': 'https://example.org/',
    })

    assert response.status_code == 302
    assert response.location == destination
    assert user.check_password('new-password-123')
    landing = client.get(response.location)
    assert landing.status_code == 200
    assert b'Password changed.' in landing.data
    with client.session_transaction() as session:
        assert session['user_id'] == user.id


@pytest.mark.parametrize('role', ['student', 'lecturer', 'staff'])
def test_guest_forgot_password_back_link_keeps_role(app, role):
    client = app.test_client()
    login = client.get(f'/login/{role}').get_data(as_text=True)
    assert f'href="/forgot-password?role={role}"' in login
    forgot = client.get(f'/forgot-password?role={role}').get_data(as_text=True)
    assert f'<a href="/login/{role}">Back to login</a>' in forgot


@pytest.mark.parametrize('role', ['student', 'lecturer'])
def test_guest_register_and_resend_back_links_keep_role(app, role):
    client = app.test_client()
    login = client.get(f'/login/{role}').get_data(as_text=True)
    assert f'href="/verification/resend?role={role}"' in login
    for path in (f'/register/{role}', f'/verification/resend?role={role}'):
        html = client.get(path).get_data(as_text=True)
        assert f'<a href="/login/{role}">Back to login</a>' in html


def test_invalid_recovery_role_uses_generic_login_link(app):
    client = app.test_client()
    for path in ('/forgot-password', '/verification/resend'):
        html = client.get(path, query_string={'role': 'https://example.org/'}).get_data(as_text=True)
        assert '<a href="/login">Back to login</a>' in html


@pytest.mark.parametrize('kind,request_path,token_prefix,secret_for,model,recovery_label', [
    ('password_reset', '/forgot-password', '/reset-password', reset_secret, PasswordResetToken,
     'Request a new reset link'),
    ('verification', '/verification/resend', '/verify', verification_secret, VerificationToken,
     'Resend verification email'),
])
def test_token_pages_use_role_only_for_current_tokens(
        app, setup, kind, request_path, token_prefix, secret_for, model, recovery_label):
    client = app.test_client()
    user = setup[1]
    if kind == 'verification':
        user.email_verified_at = None
        db.session.commit()
    assert client.post(request_path, data={'csrf_token': csrf(client, request_path),
                                           'email': user.email}).status_code == 200
    token_id = db.session.scalar(db.select(NotificationOutbox).filter_by(template=kind)).payload['token_id']
    path = f'{token_prefix}/{token_id}/{secret_for(token_id)}'
    token = db.session.scalar(db.select(model))
    response = client.get(path + '?role=staff')
    assert response.status_code == 200
    assert b'<a href="/login/lecturer">Back to login</a>' in response.data
    assert user.email.encode() not in response.data
    assert token.used_at is None
    assert client.head(path).status_code == 200
    assert token.used_at is None
    if kind == 'verification':
        assert user.email_verified_at is None
    assert client.post(path).status_code == 400
    assert token.used_at is None

    csrf_token = csrf(client)
    invalid_path = f'{token_prefix}/{token_id}/invalid'
    if kind == 'password_reset':
        invalid_password = 'Short1!'
        rejected = client.post(path, data={'csrf_token': csrf_token, 'password': invalid_password})
        assert rejected.status_code == 400
        assert b'Password must contain' in rejected.data
        assert invalid_password.encode() not in rejected.data
        assert token.used_at is None
    token.expires_at = now() - timedelta(seconds=1)
    db.session.commit()
    for method in ('GET', 'POST'):
        kwargs = {'data': {'csrf_token': csrf_token}} if method == 'POST' else {}
        expired = client.open(path, method=method, **kwargs)
        invalid = client.open(invalid_path, method=method, **kwargs)
        assert expired.status_code == invalid.status_code == 400
        assert expired.data == invalid.data
        assert b'This link is invalid, expired, or already used.' in expired.data
        assert f'<a href="{request_path}">{recovery_label}</a>'.encode() in expired.data
        assert b'<a href="/login">Back to login</a>' in expired.data
        assert b'<form' not in expired.data
        assert token_id.encode() not in expired.data
    assert token.used_at is None


def test_registration_validation_preserves_only_safe_fields(app):
    client = app.test_client()
    path = '/register'
    data = dict(csrf_token=csrf(client, path), role='lecturer', full_name='A < B',
                institutional_id='LT123', email='EXAMPLE@utem.edu.my', consent='yes',
                password='Short1!', current_password='not-for-display')
    response = client.post(path, data=data)
    assert response.status_code == 400
    assert b'value="A &lt; B"' in response.data
    assert b'value="LT123"' in response.data
    assert b'value="example@utem.edu.my"' in response.data
    assert b'value="lecturer" selected' in response.data
    assert b'checked required' in response.data
    assert b'<a href="/login/lecturer">Back to login</a>' in response.data
    assert b'Short1!' not in response.data and b'not-for-display' not in response.data
    assert b'minlength="8" maxlength="256"' in response.data
    assert client.post(path, data=dict(data, password='x' * 257)).status_code == 400
    assert client.post(path, data=dict(data, password='Lect123!', consent='')).status_code == 400
    assert client.post(path, data=dict(data, password='Lect123!')).location == '/login/lecturer'
    user = db.session.scalar(db.select(User).filter_by(email='example@utem.edu.my'))
    assert user.check_password('Lect123!') and user.email_verified_at is None


def test_staff_creation_password_length_and_access(app, setup):
    client = app.test_client()
    path = '/staff/accounts?role=staff'
    data = dict(full_name='New Staff', institutional_id='NEW-STAFF',
                email='new-staff@example.com', is_active='on', password='Staff12!')
    data['csrf_token'] = csrf(client)
    assert client.post(path, data=data).status_code == 302
    signed(client, setup[0])
    assert client.post(path, data=data).status_code == 403

    signed(client, setup[2])
    assert b'minlength="8" maxlength="256"' in client.get(path).data
    assert client.post(path, data={k: v for k, v in data.items() if k != 'csrf_token'}).status_code == 400
    data['csrf_token'] = csrf(client, path)
    query = db.select(User).filter_by(email=data['email'])
    for password in ('Short1!', 'x' * 257):
        assert client.post(path, data=dict(data, password=password)).status_code == 400
        assert db.session.scalar(query) is None
    response = client.post(path, data=data)
    assert response.status_code == 302 and response.location == path
    user = db.session.scalar(query)
    assert user.role == Role.STAFF and user.is_active and user.email_verified_at
    assert user.check_password('Staff12!')


@pytest.mark.parametrize('path,email', [('/login/student', 'abc@student.utem.edu.my'),
                                        ('/forgot-password?role=student', 'not-an-email'),
                                        ('/verification/resend?role=student', 'not-an-email')])
def test_auth_validation_preserves_email_and_keeps_csrf(app, path, email):
    client = app.test_client()
    data = {'email': email, 'password': 'never-retain-this-password'}
    assert client.post(path, data=data).status_code == 400
    response = client.post(path, data=dict(data, csrf_token=csrf(client, path)))
    assert response.status_code == 400
    assert f'value="{email}"'.encode() in response.data
    assert b'name="csrf_token"' in response.data
    assert b'never-retain-this-password' not in response.data


@pytest.mark.parametrize('path', ['/forgot-password?role=student', '/verification/resend?role=student'])
def test_recovery_submissions_do_not_disclose_account_state(app, setup, path):
    client = app.test_client()
    student, lecturer, staff, _ = setup
    lecturer.email_verified_at = None
    staff.is_active = False
    db.session.commit()
    csrf_token = csrf(client, path)
    results = [client.post(path, data={'csrf_token': csrf_token, 'email': address})
               for address in (student.email, lecturer.email, staff.email, 'missing@example.com', lecturer.email)]
    assert all(response.status_code == 200 and response.data == results[0].data for response in results)
    assert all(address.encode() not in results[0].data for address in (student.email, lecturer.email, staff.email))
