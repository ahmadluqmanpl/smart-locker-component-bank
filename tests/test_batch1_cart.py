import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from app.extensions import db
from tests.test_phase2 import checkout_fields, csrf, setup, signed


@pytest.mark.parametrize('condition,warning', [
    ('inactive', 'No longer offered'),
    ('out_of_stock', 'Out of stock'),
    ('deleted', 'No longer in the catalogue'),
])
@pytest.mark.parametrize('method', ['POST', 'PATCH', 'DELETE'])
def test_unavailable_cart_line_can_be_removed(app, setup, condition, warning, method):
    student, lecturer, _, component = setup
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = app.test_client()
    signed(client, student)
    identity = component.id
    item_url = f'/student/cart/items/{identity}'
    token = csrf(client, '/student/cart')
    headers = {'X-CSRFToken': token}
    assert client.post(item_url, json={'quantity': 1}, headers=headers).status_code == 200

    if condition == 'inactive':
        component.is_active = False
    elif condition == 'out_of_stock':
        component.physical_stock = 0
    else:
        db.session.delete(component)
    db.session.commit()

    page = client.get('/student/cart').text
    assert f'data-cart-line="{identity}"' in page
    assert warning in page and 'class="badge warning"' in page
    assert 'disabled>Submit Component Request' in page
    response = client.post('/student/checkout', data=checkout_fields(client, lecturer))
    assert response.status_code == 400
    assert client.patch(item_url, json={'quantity': 1}, headers=headers).status_code == 400
    assert client.get('/student/cart/items').json['count'] == 1

    if method == 'POST':
        response = client.post('/student/cart', data={'csrf_token': token, 'component_id': identity, 'quantity': 0})
        assert response.status_code == 302
    elif method == 'PATCH':
        response = client.patch(item_url, json={'quantity': 0}, headers=headers)
        assert response.status_code == 200
        assert response.json == {'items': [], 'count': 0}
    else:
        assert client.delete(item_url).status_code == 400
        response = client.delete(item_url, headers=headers)
        assert response.status_code == 200
        assert response.json == {'items': [], 'count': 0}
    assert client.get('/student/cart/items').json == {'items': [], 'count': 0}
    assert f'data-cart-line="{identity}"' not in client.get('/student/cart').text


@pytest.mark.parametrize('quantity', [0, -1, 1.5, True, '1', 100_001])
def test_json_add_rejects_invalid_quantities_without_changing_cart(app, setup, quantity):
    student, _, _, component = setup
    client = app.test_client()
    signed(client, student)
    url = f'/student/cart/items/{component.id}'
    headers = {'X-CSRFToken': csrf(client, '/student/cart')}
    assert client.post(url, json={'quantity': 1}, headers=headers).status_code == 200
    assert client.post(url, json={'quantity': quantity}, headers=headers).status_code == 400
    assert client.get('/student/cart/items').json['count'] == 1
    assert client.post(url, json={'quantity': 2}, headers=headers).json['count'] == 3
    response = client.post(url, json={'quantity': 3}, headers=headers)
    assert response.status_code == 400 and response.json['available'] == 5
    assert client.get('/student/cart/items').json['count'] == 3


def test_form_add_rejects_zero_but_update_removes(app, setup):
    student, _, _, component = setup
    client = app.test_client()
    signed(client, student)
    fields = dict(csrf_token=csrf(client, '/student/cart'), component_id=component.id)
    assert client.post('/student/cart', data=dict(fields, action='add', quantity=1)).status_code == 302
    assert client.post('/student/cart', data=dict(fields, action='add', quantity=0)).status_code == 400
    assert client.get('/student/cart/items').json['count'] == 1
    assert client.post('/student/cart', data=dict(fields, quantity=0)).status_code == 302
    assert client.get('/student/cart/items').json['count'] == 0


def test_empty_catalogue_keeps_filters_for_continue_browsing(app, setup):
    student, *_ = setup
    client = app.test_client()
    signed(client, student)
    response = client.get('/catalogue?q=not-a-component&available=1')
    assert response.status_code == 200
    assert 'Page 1 of 0' not in response.text
    assert 'Clear filters' in response.text
    link = re.search(r'id="continue-browsing" href="([^"]+)"', client.get('/student/cart').text)
    target = urlsplit(unescape(link[1]))
    assert target.path == '/catalogue'
    assert parse_qs(target.query) == {'q': ['not-a-component'], 'available': ['1']}
