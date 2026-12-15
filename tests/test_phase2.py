import csv
import hashlib
import io
import re
from datetime import timedelta
from unittest.mock import patch
import pytest
from app.extensions import db
from app.models import *
from app.services.security import valid_email
from app.services.notifications import dispatch_one, verification_secret, TEMPLATES
from app.services.workflows import checkout, decide, assign, return_loan
from app.services.csv_tools import FIELDS, parse_csv, export_csv


@pytest.fixture
def setup(app):
    student = User(full_name='Student', institutional_id='ABC', email='abc@student.utem.edu.my', role=Role.STUDENT, email_verified_at=now())
    lecturer = User(full_name='Lecturer', institutional_id='LEC', email='lecturer@utem.edu.my', role=Role.LECTURER, email_verified_at=now())
    staff = User(full_name='Staff', institutional_id='STAFF', email='staff@example.com', role=Role.STAFF, email_verified_at=now())
    for user in (student, lecturer, staff):
        user.set_password('test-password-123')
        db.session.add(user)
    component = Component(sku='TEST', category='Resistor', subcategory='General', name='Test resistor', specification='10k ohm', physical_stock=5)
    db.session.add_all([component, Locker(code='L01')])
    db.session.commit()
    return student, lecturer, staff, component


def signed(client, user):
    with client.session_transaction() as session:
        session['user_id'] = user.id


def csrf(client, path='/login'):
    from flask import g
    g.pop('csrf_token', None)
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


PDF = b'%PDF-1.4\n%%EOF\n'


def checkout_fields(client, lecturer, **overrides):
    from flask import g
    g.pop('csrf_token', None)
    page = client.get('/student/cart').text
    fields = {name: re.search(rf'name="{name}" value="([^"]+)"', page)[1]
              for name in ('csrf_token', 'checkout_token')}
    return dict(fields, lecturer_id=lecturer.id, project_title='Project', purpose='Purpose',
                schematic=(io.BytesIO(PDF), 'schematic.pdf')) | overrides


def test_login_cart_checkout_post_flow(app, setup):
    student, lecturer, staff, component = setup
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = app.test_client()
    assert client.post('/login', data={'csrf_token': csrf(client), 'email': student.email, 'password': 'test-password-123'}).status_code == 302
    assert client.post('/student/cart', data={'csrf_token': csrf(client, '/student/cart'), 'component_id': component.id, 'quantity': 2}).status_code == 302
    assert client.post('/student/checkout', data=checkout_fields(client, lecturer)).status_code == 302
    assert component.reserved_stock == 2


@pytest.mark.parametrize('role,email,identity,expected', [
    (Role.STUDENT, ' ABC@STUDENT.UTEM.EDU.MY ', 'abc', True),
    (Role.STUDENT, 'abc@student.utem.edu.my', 'other', False),
    (Role.STUDENT, 'a.b@student.utem.edu.my', 'a.b', False),
    (Role.LECTURER, 'name.1@utem.edu.my', '', True),
    (Role.LECTURER, 'abc@student.utem.edu.my', '', False),
    (Role.LECTURER, 'other@gmail.com', '', False),
    (Role.LECTURER, 'test-lecturer@example.test', '', True),
    (Role.STAFF, 'staff@example.org', '', True),
    (Role.STAFF, 'not-an-email', '', False),
])
def test_email_rules(app, role, email, identity, expected):
    assert valid_email(role, email, identity) == expected


def test_verification_registration_single_use(app):
    client = app.test_client()
    token = csrf(client, '/register')
    response = client.post('/register', data=dict(csrf_token=token, role='student', email=' NEW@student.utem.edu.my ', institutional_id='NEW', full_name='New Student', password='test-password-123', password_confirm='test-password-123', consent='yes'))
    assert response.status_code == 302
    user = db.session.execute(db.select(User).filter_by(email='new@student.utem.edu.my')).scalar_one()
    assert not user.email_verified_at
    outbox = db.session.execute(db.select(NotificationOutbox)).scalar_one()
    token_id = outbox.payload['token_id']
    secret = verification_secret(token_id)
    verification = db.session.execute(db.select(VerificationToken)).scalar_one()
    assert verification.token_hash == hashlib.sha256(secret.encode()).hexdigest()
    assert secret not in str(outbox.payload)
    path = f'/verify/{token_id}/{secret}'
    assert client.get(path).status_code == 200
    assert not user.email_verified_at
    token = csrf(client, path)
    assert client.post(path, data={'csrf_token': token}).status_code == 302
    assert user.email_verified_at
    client.get('/login')
    unavailable = client.get(path)
    assert unavailable.status_code == 400
    assert b'Confirm email verification' not in unavailable.data
    # Verification starts a fresh session, so the replay needs the new CSRF token.
    replay = client.post(path, data={'csrf_token': csrf(client, '/login')})
    assert replay.status_code == 400
    assert b'This link is invalid, expired, or already used.' in replay.data
    assert b'This link is invalid, expired, or already used.' in unavailable.data


def test_expired_verification(app):
    from app.portal import issue_verification
    user = User(full_name='New', institutional_id='N', email='n@student.utem.edu.my', role=Role.STUDENT)
    user.set_password('test-password-123')
    db.session.add(user)
    db.session.flush()
    issue_verification(user)
    db.session.commit()
    row = db.session.execute(db.select(VerificationToken)).scalar_one()
    row.expires_at = now() - timedelta(seconds=1)
    db.session.commit()
    token_id = db.session.execute(db.select(NotificationOutbox)).scalar_one().payload['token_id']
    client = app.test_client()
    path = f'/verify/{token_id}/{verification_secret(token_id)}'
    token = csrf(client, '/login')
    unavailable = client.get(path)
    assert unavailable.status_code == 400
    assert b'<form' not in unavailable.data
    expired = client.post(path, data={'csrf_token': token})
    assert expired.status_code == 400
    assert b'This link is invalid, expired, or already used.' in expired.data
    assert expired.data == unavailable.data
    assert not user.email_verified_at


def test_checkout_rejection_atomicity(app, setup):
    student, lecturer, staff, component = setup
    order = checkout(student, {str(component.id): 3}, lecturer.id, 'Project', 'Purpose')
    db.session.commit()
    assert component.reserved_stock == 3
    with pytest.raises(ValueError):
        checkout(student, {str(component.id): 3}, lecturer.id, 'Project', 'Purpose')
    db.session.rollback()
    assert db.session.query(ComponentRequest).count() == 1
    decide(lecturer, order.id, False, 'Not suitable')
    db.session.commit()
    decide(lecturer, order.id, False, 'Not suitable')
    db.session.commit()
    assert component.reserved_stock == 0
    assert db.session.query(NotificationOutbox).count() == 2
    assert db.session.query(InventoryMovement).count() == 2


def test_assignment_and_borrow_return(app, setup):
    student, lecturer, staff, component = setup
    component.item_type = ItemType.BORROW_ONLY
    order = checkout(student, {str(component.id): 2}, lecturer.id, 'Project', 'Purpose')
    decide(lecturer, order.id, True)
    locker = db.session.execute(db.select(Locker)).scalar_one()
    assignment = assign(staff, order.id, locker.id)
    db.session.commit()
    assert assignment.assigned_staff_id == staff.id
    assert locker.state == LockerState.RESERVED_FOR_LOADING
    assert assign(staff, order.id, locker.id).id == assignment.id
    # Phase 3 issuance is represented by a fixture, never a portal shortcut.
    item = order.items[0]
    component.physical_stock -= 2
    component.reserved_stock -= 2
    loan = Loan(request_item_id=item.id, student_id=student.id, issued_quantity=2, returned_quantity=0)
    db.session.add(loan)
    db.session.commit()
    return_loan(staff, loan.id, 1, 'Good')
    db.session.commit()
    assert component.physical_stock == 4 and loan.outstanding_quantity == 1
    with pytest.raises(ValueError):
        return_loan(staff, loan.id, 2, '')
    db.session.rollback()


def test_rbac_csrf_ownership_and_toggle(app, setup):
    student, lecturer, staff, component = setup
    client = app.test_client()
    assert client.post('/login', data={}).status_code == 400
    signed(client, student)
    assert client.get('/staff').status_code == 403
    order = checkout(student, {str(component.id): 1}, lecturer.id, 'Project', 'Purpose')
    db.session.commit()
    stranger = User(full_name='Other', institutional_id='OTHER', email='other@student.utem.edu.my', role=Role.STUDENT, email_verified_at=now(), password_hash='unused')
    db.session.add(stranger)
    db.session.commit()
    signed(client, stranger)
    assert client.get(f'/requests/{order.id}').status_code == 404
    assert client.get(f'/requests/{order.id}/status').status_code == 404
    lecturer.email = app.config['TEST_LECTURER_EMAIL']
    db.session.commit()
    signed(client, lecturer)
    app.config['ENABLE_TEST_LECTURER'] = False
    assert client.get('/lecturer').status_code == 403
    signed(client, student)
    assert lecturer.email.encode() not in client.get('/student/cart').data
    response = client.post('/register', data={'csrf_token': csrf(client, '/register'), 'role': 'staff',
                                               'full_name': 'Sneaky Staff', 'institutional_id': 'X1',
                                               'email': 'sneaky@example.com', 'password': 'test-password-123',
                                               'password_confirm': 'test-password-123',
                                               'consent': 'yes'})
    assert response.status_code == 400
    assert db.session.scalar(db.select(User).filter_by(email='sneaky@example.com')) is None


def test_portal_rendering_and_filters(app, setup):
    student, lecturer, staff, component = setup
    client = app.test_client()
    for user, paths in [(student, ['/catalogue', '/catalogue?q=10k&available=1', '/student/cart', '/student/requests']), (lecturer, ['/lecturer']), (staff, ['/staff', '/staff/accounts', '/staff/import', '/staff/components/new', f'/staff/components/{component.id}/edit', '/staff/export/inventory.csv', '/staff/export/transactions.csv'])]:
        signed(client, user)
        for path in paths:
            assert client.get(path).status_code == 200, path
    signed(client, student)
    assert b'Test resistor' not in client.get('/catalogue?q=absent').data


def test_csv_validation_and_formula_safety(app):
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(FIELDS)
    writer.writerow(['SKU', 'Category', 'General', '=HYPERLINK("evil")', 'spec', 'consumable', '', 5, 1, 'true'])
    rows = parse_csv(stream.getvalue())
    assert rows[0]['physical_stock'] == 5
    assert "'=1" in export_csv(['name'], [['=1']])
    with pytest.raises(ValueError):
        parse_csv(stream.getvalue() + stream.getvalue().splitlines()[1] + '\n')
    with pytest.raises(ValueError):
        parse_csv('wrong,headers\n1,2')


def test_staff_operation_tabs(app, setup):
    client = app.test_client()
    signed(client, setup[2])
    tabs = ('packing', 'lockers', 'inventory', 'loans')
    for tab in tabs:
        response = client.get('/staff', query_string={'tab': tab})
        assert response.status_code == 200
        for section in tabs:
            assert (f'id="{section}"'.encode() in response.data) == (section == tab)
        assert (b'data-lockers-url=' in response.data) == (tab == 'lockers')


def test_staff_account_rfid_scope(app, setup):
    student, lecturer, staff, _ = setup
    client = app.test_client()
    signed(client, staff)
    for user in (lecturer, student, staff):
        path = '/staff/accounts?role=' + user.role.value
        page = client.get(path)
        assert page.status_code == 200
        assert (b'data-rfid-row' in page.data) == (user != lecturer)
        assert b'name="rfid_uid"' not in page.data
    # Manual UID entry is gone: the old bind POST is rejected; taps do the linking.
    response = client.post(f'/staff/accounts/{student.id}/rfid', data={
        'csrf_token': csrf(client, '/staff/accounts?role=student'), 'action': 'bind', 'rfid_uid': 'AABBCCDD',
    })
    assert response.status_code == 400
    db.session.refresh(student)
    assert student.rfid_uid is None


def test_outbox_after_commit_retry_and_templates(app, setup):
    from app.services.notifications import enqueue
    student, lecturer, staff, component = setup
    enqueue('rolled-back', student.id, 'approval', {'reference': 'TEST'})
    db.session.rollback()
    assert not dispatch_one()
    enqueue('send', student.id, 'approval', {'reference': 'TEST'})
    db.session.commit()
    with patch('app.services.notifications.smtplib.SMTP') as smtp:
        assert dispatch_one()
        message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
        assert message.is_multipart()
    assert db.session.execute(db.select(NotificationOutbox)).scalar_one().state == NotificationState.SENT
    enqueue('fail', student.id, 'rejection', {'reference': 'TEST'})
    db.session.commit()
    app.config['EMAIL_MAX_ATTEMPTS'] = 1
    with patch('app.services.notifications.smtplib.SMTP', side_effect=RuntimeError('password=secret')):
        dispatch_one()
    row = db.session.execute(db.select(NotificationOutbox).filter_by(event_key='fail')).scalar_one()
    assert row.state == NotificationState.FAILED and row.sanitized_error == 'RuntimeError'
    from flask import render_template
    from app.services.notifications import display_time
    for template in TEMPLATES:
        for extension in ['html', 'txt']:
            text = render_template(f'email/{template}.{extension}', payload={'url': 'http://localhost/verify', 'expires_at': now().isoformat()}, name='Test', display_time=display_time)
            assert 'Asia/Kuala_Lumpur' in text and 'UTC' in text
