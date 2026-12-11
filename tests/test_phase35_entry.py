import pytest
from app.extensions import db
from app.models import *
from tests.test_phase2 import setup, signed, csrf


@pytest.mark.parametrize('path,hint', [
    ('/', 'Student Portal'),
    ('/login/student', '@student.utem.edu.my'),
    ('/login/lecturer', '@utem.edu.my'),
    ('/login/staff', 'component-bank administrators'),
    ('/register/student', '@student.utem.edu.my'),
    ('/register/lecturer', '@utem.edu.my'),
])
def test_role_entry_pages(app, path, hint):
    response = app.test_client().get(path)
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert hint in html
    assert 'id="navigation"' not in html
    assert '/register/staff' not in html
    assert html.count('ftkek-logo.png') == html.count('utem-logo-clean.png') == 1
    if path.startswith('/login/'):
        assert '<label>Password<input' in html
        assert 'characters for registration' not in html
    if path.startswith('/register/'):
        assert 'PDPA 2010 consent' in html


def test_staff_signup_forbidden_and_role_login(app, setup):
    client = app.test_client()
    assert client.get('/register/staff').status_code == 404
    assert client.get('/login/unknown').status_code == 404
    token = csrf(client, '/login/student')
    assert client.post('/login/student', data=dict(csrf_token=token, email=setup[2].email, password='test-password-123')).status_code == 400
    assert client.post('/login/staff', data=dict(csrf_token=token, email=setup[2].email, password='test-password-123')).status_code == 302


def test_tailored_register_and_cart_shell(app, setup):
    client = app.test_client()
    assert client.post('/register/student', data=dict(csrf_token=csrf(client, '/register/student'), role='staff', full_name='New Student', institutional_id='NEW', email='new@student.utem.edu.my', password='test-password-123', consent='yes')).status_code == 302
    assert db.session.execute(db.select(User).filter_by(email='new@student.utem.edu.my')).scalar_one().role == Role.STUDENT
    signed(client, setup[0])
    client.post('/student/cart', data=dict(csrf_token=csrf(client, '/student/cart'), component_id=setup[3].id, quantity=2))
    html = client.get('/student/cart').get_data(as_text=True)
    assert 'cart-layout' in html and 'data-cart-update=' in html
    assert 'Submit Component Request' in html and '>View cart' not in html
    assert 'Checkout Summary' in html
