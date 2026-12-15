from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from app.extensions import db
from app.models import Component, DoorState, Locker, LockerState
from app.services.hardware import expire, utc
from tests.test_locker_operations import status
from tests.test_phase2 import csrf, setup, signed
from tests.test_phase3 import load, post, rig


def test_completed_recovery_hides_actionable_controls(app, rig):
    client, order, component, staff, assignment = rig
    load(client)
    expire(utc(order.expires_at))
    db.session.commit()
    signed(client, staff)
    path = '/staff?tab=lockers'
    action = f'/staff/requests/{order.id}/clearance'
    before = client.get(path).get_data(as_text=True)
    assert action in before and 'Bay L01' in before and '>Start recovery</button>' in before
    token = csrf(client, path)
    started = client.post(action, data={'csrf_token': token}, follow_redirects=True)
    assert 'Recovery started.' in started.get_data(as_text=True)
    assert component.reserved_stock == 2

    identity = str(uuid4())
    assert post(client, 'rfid-scan', uid=staff.rfid_uid, event_id=identity).get_json()['action'] == 'staff_maintenance_unlock'
    assert status(client, 'OPEN', maintenance_access_id=identity).status_code == 200
    assert status(client, 'CLOSED', maintenance_access_id=identity).status_code == 200
    confirmation = client.get(path).get_data(as_text=True)
    assert action in confirmation and '>Confirm contents recovered</button>' in confirmation
    assert '>Start recovery</button>' not in confirmation
    assert component.reserved_stock == 2

    completed = client.post(action, data={'csrf_token': token}, follow_redirects=True).get_data(as_text=True)
    assert 'stock reservations were released' in completed
    assert 'No expired lockers awaiting recovery.' in completed
    assert action not in completed
    assert '>Start recovery</button>' not in completed
    assert '>Confirm contents recovered</button>' not in completed
    assert assignment.released_at and component.reserved_stock == 0
    assert client.post(action, data={'csrf_token': token}).status_code == 400


def test_locker_labels_in_html_and_json(app, setup):
    client = app.test_client()
    signed(client, setup[2])
    locker = db.session.scalar(db.select(Locker))
    locker.state = LockerState.RESERVED_FOR_LOADING
    locker.door_state = DoorState.CLOSED
    db.session.commit()
    payload = client.get('/staff/lockers/status').get_json()
    assert payload['lockers'] == [dict(code='L01', state='RESERVED_FOR_LOADING', door='CLOSED', commissioned=True,
        state_label='Reserved for loading', door_label='Door closed', lock_label='Unknown',
        inspection_fault=False, weight_warning=False, reset_url=None, clear_url=None, controller_clear_url=None,
        controller_clear_pending=False, weight_check_enabled=True, weight_check_label='ON',
        weight_check_url='/staff/lockers/1/weight-check',
        open_url='/staff/lockers/1/open', tare_url='/staff/lockers/1/tare',
        calibrate_url='/staff/lockers/1/calibrate', cal_factor=None, command_ready=False,
        command_pending=False, session_label='No active session')]
    html = client.get('/staff?tab=lockers').get_data(as_text=True)
    for fragment in ('data-locker-code="L01"', 'data-locker-state>Reserved for loading', 'data-locker-door>Door closed'):
        assert fragment in html


def test_inventory_preserves_context_and_csv_preview_labels(app, setup):
    client = app.test_client()
    signed(client, setup[2])
    component = setup[3]
    query = 'q=Test+resistor&low=1&page=2'
    expected = {'tab': ['inventory'], 'q': ['Test resistor'], 'low': ['1'], 'page': ['2']}
    for endpoint in ('/staff/components/new', f'/staff/components/{component.id}/edit', '/staff/import'):
        html = client.get(f'{endpoint}?{query}').get_data(as_text=True)
        assert 'Back to inventory' in html and '>Cancel</a>' in html
        assert 'tab=inventory&amp;q=Test+resistor&amp;low=1&amp;page=2' in html
    path = f'/staff/components/{component.id}/edit?{query}'
    fields = dict(sku=component.sku, name=component.name, category=component.category,
                  subcategory=component.subcategory, item_type='consumable', physical_stock='5',
                  low_stock_threshold='5', is_active='true')
    edited = client.post(path, data=dict(fields, csrf_token=csrf(client, path)))
    adjusted = client.post(f'/staff/components/{component.id}/adjust?{query}', data={
        'csrf_token': csrf(client, path), 'delta': -1, 'reason': 'Stock count',
    })
    for response in (edited, adjusted):
        assert response.status_code == 302
        assert parse_qs(urlsplit(response.location).query) == expected
    path = f'/staff/import?{query}'
    text = ('sku,category,subcategory,name,specification,item_type,remarks,physical_stock,low_stock_threshold,is_active\n'
            'TEST,Resistor,General,Existing,,consumable,,5,5,true\n'
            'NEW,Resistor,General,New component,,consumable,,3,5,true\n')
    preview = client.post(path, data={'csrf_token': csrf(client, path), 'csv': text, 'action': 'preview'})
    assert preview.status_code == 200
    for label in (b'<th scope="col">Action</th>', b'<th scope="col">SKU</th>', b'>Add</span>', b'>Update</span>'):
        assert label in preview.data
    assert db.session.scalar(db.select(Component).where(Component.sku == 'NEW')) is None


def test_account_search_query_survives_save(app, setup):
    client = app.test_client()
    student, _, staff, _ = setup
    signed(client, staff)
    path = '/staff/accounts?role=student&q=ABC'
    response = client.post(path, data={'csrf_token': csrf(client, path), 'user_id': student.id,
                                       'q': 'ABC', 'is_active': 'on'}, follow_redirects=True)
    assert response.status_code == 200
    assert parse_qs(urlsplit(response.history[-1].location).query) == {'role': ['student'], 'q': ['ABC']}
    html = response.get_data(as_text=True)
    assert 'Account saved for Student.' in html
    assert 'id="account-search" name="q" value="ABC"' in html
    assert 'name="q" value="ABC" data-account-query' in html
    assert 'data-account="Student abc@student.utem.edu.my ABC" hidden' not in html
    assert 'data-account="Student abc@student.utem.edu.my ABC" hidden' in client.get(
        '/staff/accounts?role=student&q=nomatch').get_data(as_text=True)
