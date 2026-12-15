"""Checkout requires a registered RFID card: the cart shows a reminder dialog instead of submitting."""
from app.extensions import db
from app.models import ComponentRequest
from tests.test_phase2 import checkout_fields, csrf, setup, signed  # noqa: F401  (setup is a fixture)

MESSAGE = b'Register your RFID card before submitting a request.'


def _cart_client(app, student, component):
    client = app.test_client()
    signed(client, student)
    assert client.post('/student/cart', data={'csrf_token': csrf(client, '/student/cart'),
                                              'component_id': component.id, 'quantity': 1}).status_code == 302
    return client


def test_cart_without_a_card_offers_the_register_reminder(app, setup):
    student, lecturer, staff, component = setup
    student.rfid_uid = None
    db.session.commit()
    client = _cart_client(app, student, component)
    html = client.get('/student/cart').get_data(as_text=True)
    assert 'data-rfid-required' in html
    assert 'Register your RFID card first' in html
    assert 'href="/student/rfid"' in html
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    html = client.get('/student/cart').get_data(as_text=True)
    assert 'data-rfid-required' not in html
    assert 'data-rfid-required-notice' not in html


def test_checkout_without_a_card_is_rejected(app, setup):
    student, lecturer, staff, component = setup
    student.rfid_uid = None
    db.session.commit()
    client = _cart_client(app, student, component)
    response = client.post('/student/checkout', data=checkout_fields(client, lecturer))
    assert response.status_code == 400
    assert MESSAGE in response.data
    assert db.session.query(ComponentRequest).count() == 0
    db.session.refresh(component)
    assert component.reserved_stock == 0


def test_checkout_with_a_card_still_submits(app, setup):
    student, lecturer, staff, component = setup
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = _cart_client(app, student, component)
    response = client.post('/student/checkout', data=checkout_fields(client, lecturer))
    assert response.status_code == 302
    assert db.session.query(ComponentRequest).count() == 1
