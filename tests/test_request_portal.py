from datetime import timedelta

import pytest

from app.extensions import db
from app.models import ItemType, Locker, RequestStatus, now
from app.services.workflows import assign, checkout, decide
from tests.test_phase2 import csrf, setup, signed


@pytest.mark.parametrize('action', ['approve', 'reject'])
def test_pending_queue_detail_and_decision_return(app, setup, action):
    student, lecturer, _, part = setup
    pending = checkout(student, {part.id: 1}, lecturer.id, 'Pending project', 'Coursework')
    approved = checkout(student, {part.id: 1}, lecturer.id, 'Approved project', 'Coursework')
    decide(lecturer, approved.id, True)
    db.session.commit()
    client = app.test_client()
    signed(client, lecturer)

    queue = client.get('/lecturer?pending=1').text
    detail_url = f'/requests/{pending.id}?pending=1'
    assert f'href="{detail_url}" aria-label="View details for {pending.public_reference}">View details</a>' in queue
    assert student.full_name in queue and f'Matric ID: {student.institutional_id}' in queue
    assert pending.public_reference in queue and approved.public_reference not in queue
    assert approved.public_reference in client.get('/lecturer').text

    detail = client.get(detail_url).text
    assert '← Back to requests' in detail and student.full_name in detail
    assert 'request-status.js' in detail
    response = client.post(f'/lecturer/requests/{pending.id}/{action}?pending=1',
                           data={'csrf_token': csrf(client, detail_url)})
    assert response.location == detail_url
    result = client.get(response.location).text
    assert 'Review request' not in result
    assert 'href="/lecturer?pending=1">← Back to requests</a>' in result
    assert pending.public_reference not in client.get('/lecturer?pending=1').text


def test_live_status_and_receipt_preserve_scoping_and_snapshot(app, setup):
    student, lecturer, staff, part = setup
    order = checkout(student, {part.id: 1}, lecturer.id, 'Project', 'Purpose')
    db.session.commit()
    client = app.test_client()
    signed(client, student)
    detail = f'/requests/{order.id}'
    status_url = detail + '/status'
    fragment_url = detail + '?fragment=status'
    receipt_url = detail + '/receipt'

    assert client.get(status_url).json == {'status': 'PENDING_APPROVAL', 'ready_at': '—', 'expires_at': '—'}
    assert client.get(receipt_url).status_code == 404
    decide(lecturer, order.id, True)
    db.session.commit()
    packing = client.get(status_url + '?live=1').json
    assign(staff, order.id, db.session.scalar(db.select(Locker)).id)
    db.session.commit()
    assigned = client.get(status_url + '?live=1').json
    assert packing['status'] == assigned['status'] and packing['version'] != assigned['version']
    fragment = client.get(fragment_url).text
    assert 'L01' in fragment and 'Locker assigned' in fragment
    assert f'data-version="{assigned["version"]}"' in fragment
    assert '<html' not in fragment

    order.status = RequestStatus.READY_FOR_COLLECTION
    order.ready_at = now() - timedelta(hours=1)
    order.expires_at = order.ready_at + timedelta(hours=24)
    db.session.commit()
    ready = client.get(fragment_url).text
    assert 'data-request-expiry' in ready and 'min remaining' in ready
    register_link = 'href="/student/rfid">Register your RFID card</a>'
    tap_prompt = 'Tap your registered RFID card at the locker bank'
    assert register_link in ready and tap_prompt not in ready
    assert 'Pickup deadline (Malaysia time, UTC+8)' in ready and '24 hours' in ready
    assert 'Borrow-only items:' not in ready
    assert 'data-request-status-url' in client.get(detail).text

    student.rfid_uid = 'A1B2C3D4'
    db.session.commit()
    registered = client.get(fragment_url).text
    assert tap_prompt in registered and register_link not in registered
    assert student.rfid_uid not in registered

    order.status = RequestStatus.COLLECTED
    order.collected_at = now()
    snapshot_name = part.name
    part.name = 'Renamed component'
    db.session.commit()
    assert receipt_url in client.get(fragment_url).text
    assert f'{receipt_url}?source=list' in client.get('/student/requests').text
    receipt = client.get(receipt_url + '?source=list').text
    assert '← My requests' in receipt and f'href="{detail}"' in receipt
    assert f'RCPT-{order.id:06d}' in receipt and 'Asia/Kuala_Lumpur' in receipt and 'UTC' in receipt
    assert snapshot_name in receipt and part.name not in receipt
    assert 'request-status.js' not in receipt

    signed(client, lecturer)
    assert client.get(fragment_url).status_code == 200
    assert receipt_url not in client.get(fragment_url).text
    assert client.get(receipt_url).status_code == 403


def test_loading_expired_and_borrow_only_guidance(app, setup):
    student, lecturer, _, part = setup
    part.item_type = ItemType.BORROW_ONLY
    order = checkout(student, {part.id: 1}, lecturer.id, 'Project', 'Purpose')
    order.status = RequestStatus.LOADING_IN_PROGRESS
    order.loading_at = now()
    db.session.commit()
    client = app.test_client()
    signed(client, student)
    url = f'/requests/{order.id}?fragment=status'

    loading = client.get(url).text
    assert 'aria-current="step">Loading to Locker' in loading
    assert 'Staff are loading the items' in loading
    assert 'Return items marked Borrow Only directly to Component Bank staff' in loading

    order.status = RequestStatus.EXPIRED_UNCLAIMED
    db.session.commit()
    expired = client.get(url).text
    assert 'can no longer be collected' in expired
    assert 'Contact Component Bank staff' in expired
    assert 'data-pickup-instructions' not in expired
