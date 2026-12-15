"""Single login / registration entry: the account's email decides the role."""
import pytest

from app.extensions import db
from app.models import Role, User
from tests.test_phase2 import csrf, setup, signed


def test_guest_is_sent_to_the_single_login_page(app):
    client = app.test_client()
    response = client.get('/')
    assert response.status_code == 302 and response.location == '/login'
    html = client.get('/login').get_data(as_text=True)
    assert '<label>Password<input' in html
    assert 'name="email"' in html
    assert 'role-switcher' not in html
    assert '/login/student' not in html and '/login/lecturer' not in html and '/login/staff' not in html
    assert 'id="navigation"' not in html
    assert html.count('ftkek-logo.png') == html.count('utem-logo-clean.png') == 1


def test_old_role_urls_redirect_to_the_single_form(app):
    client = app.test_client()
    for path in ('/login/student', '/login/lecturer', '/login/staff', '/login/unknown'):
        response = client.get(path)
        assert response.status_code == 302 and response.location == '/login'
    for path in ('/register/student', '/register/lecturer', '/register/staff'):
        response = client.get(path)
        assert response.status_code == 302 and response.location == '/register'


def test_register_page_has_no_role_selector_and_explains_auto_detection(app):
    html = app.test_client().get('/register').get_data(as_text=True)
    assert '@student.utem.edu.my' in html and '@utem.edu.my' in html
    assert 'Staff accounts are created by component-bank staff' in html
    assert 'name="role"' not in html and 'Account role' not in html
    assert 'name="password_confirm"' in html and 'Retype password' in html


def test_registration_role_comes_from_the_email_domain(app):
    from app.portal import registration_role
    assert registration_role('abc@student.utem.edu.my') == Role.STUDENT
    assert registration_role(' NAME@utem.edu.my ') == Role.LECTURER
    assert registration_role('staff@example.com') is None
    assert registration_role('x@student.utem.edu.my.evil.com') is None


def test_register_infers_student_and_lecturer_roles(app):
    client = app.test_client()
    base = dict(full_name='New User', password='test-password-123', password_confirm='test-password-123', consent='yes')
    response = client.post('/register', data=dict(base, csrf_token=csrf(client, '/register'),
                                                  institutional_id='NEW1', email='new1@student.utem.edu.my'))
    assert response.status_code == 302 and response.location == '/login'
    assert db.session.scalar(db.select(User).filter_by(email='new1@student.utem.edu.my')).role == Role.STUDENT
    response = client.post('/register', data=dict(base, csrf_token=csrf(client, '/register'),
                                                  institutional_id='LEC1', email='newlec@utem.edu.my'))
    assert response.status_code == 302
    assert db.session.scalar(db.select(User).filter_by(email='newlec@utem.edu.my')).role == Role.LECTURER


def test_staff_email_cannot_self_register(app):
    client = app.test_client()
    data = dict(csrf_token=csrf(client, '/register'), full_name='Not Staff', institutional_id='X1',
                email='not-staff@example.com', password='test-password-123', password_confirm='test-password-123', consent='yes')
    response = client.post('/register', data=data)
    assert response.status_code == 400
    assert b'Staff accounts are created by component-bank staff' in response.data
    assert db.session.scalar(db.select(User).filter_by(email='not-staff@example.com')) is None


def test_any_role_logs_in_from_the_single_form(app, setup):
    for user in setup[:3]:
        client = app.test_client()
        response = client.post('/login', data={'csrf_token': csrf(client), 'email': user.email,
                                               'password': 'test-password-123'})
        assert response.status_code == 302, user.role
        with client.session_transaction() as session:
            assert session['user_id'] == user.id


def test_tailored_register_and_cart_shell(app, setup):
    client = app.test_client()
    response = client.post('/register', data=dict(csrf_token=csrf(client, '/register'), full_name='New Student',
                                                  institutional_id='NEW', email='new@student.utem.edu.my',
                                                  password='test-password-123', password_confirm='test-password-123', consent='yes'))
    assert response.status_code == 302
    assert db.session.execute(db.select(User).filter_by(email='new@student.utem.edu.my')).scalar_one().role == Role.STUDENT
    signed(client, setup[0])
    client.post('/student/cart', data=dict(csrf_token=csrf(client, '/student/cart'), component_id=setup[3].id, quantity=2))
    html = client.get('/student/cart').get_data(as_text=True)
    assert 'cart-layout' in html and 'data-cart-update=' in html
    assert 'Submit Component Request' in html and '>View cart' not in html
    assert 'Checkout Summary' in html
