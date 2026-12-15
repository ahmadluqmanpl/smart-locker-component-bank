from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from app.extensions import db
from app.models import (AccessSession, AuditEvent, DevicePresence, DoorState, Locker, LockerState,
                        RequestStatus, User, now)
from app.services.hardware import utc
from tests.test_phase2 import csrf, signed
from tests.test_phase3 import event, load, post, rig, scan

LIVE = '/staff/lockers/status'
PAGE = '/staff?tab=lockers'


def status(client, state='CLOSED', **options):
    return post(client, 'status', doors={'L01': state, 'L02': 'UNKNOWN', 'L03': 'UNKNOWN', 'L04': 'UNKNOWN'},
                **{'boot': False, 'fault': False, 'halted': False, **options})


def test_presence_and_lock_freshness(app, rig):
    client, order, _, staff, _ = rig
    clock = now()
    assert client.get(LIVE).status_code == 302
    signed(client, staff)
    assert client.get(LIVE).get_json()['device']['last_seen'] == 'Never connected'
    identity = str(uuid4())
    with patch('app.esp32.now', return_value=clock):
        assert status(client, boot=True, event_id=identity).status_code == 200
    with patch('app.portal.now', return_value=clock + timedelta(seconds=45)):
        response = client.get(LIVE)
        assert response.cache_control.no_store
        live = response.get_json()
        assert live['device']['online'] and live['device']['last_seen'] == 'Last seen 45s ago'
        assert live['device']['last_boot_at'] == clock.isoformat()
        assert [bay['lock_label'] for bay in live['lockers']] == ['Locked', 'Unknown', 'Unknown', 'Unknown']
    with patch('app.portal.now', return_value=clock + timedelta(seconds=46)):
        live = client.get(LIVE).get_json()
        assert not live['device']['online'] and live['lockers'][0]['lock_label'] == 'Unknown'
    with patch('app.esp32.now', return_value=clock + timedelta(seconds=60)):
        assert status(client, boot=True, event_id=identity).status_code == 200
        assert status(client, state='OPEN', boot=True, event_id=identity).status_code == 409
        assert status(client, fault='true').status_code == 400
    presence = db.session.get(DevicePresence, app.config['ESP32_DEVICE_ID'])
    assert utc(presence.last_heartbeat_at) == clock + timedelta(seconds=60)
    assert utc(presence.last_boot_at) == clock
    assert order.status == RequestStatus.APPROVED_PENDING_PACKING
    assert db.session.query(AccessSession).count() == 0


def test_inspection_latches_and_cannot_clear_halted_firmware(app, rig):
    client, order, component, staff, assignment = rig
    assert status(client, 'OPEN', fault=True, halted=True).get_json()['lockers'][0]['inspection_required']
    assert status(client, fault=True, halted=True).status_code == 200
    signed(client, staff)
    live = client.get(LIVE).get_json()
    assert live['device']['halted'] and live['device']['fault']
    locker = live['lockers'][0]
    assert locker['inspection_fault'] and locker['lock_label'] == 'Locked'
    assert scan(client, staff.rfid_uid)['decision'] == 'DENY'
    token = csrf(client, PAGE)
    clear_url = f'/staff/lockers/{assignment.locker_id}/clear-fault'
    assert locker['clear_url'] is None
    assert client.post(clear_url, data={'csrf_token': token}).status_code == 400
    assert status(client).status_code == 200
    # A healthy controller reporting a secured bay releases the latch on its own;
    # only a faulted or halted one stays latched (asserted above).
    assert not client.get(LIVE).get_json()['lockers'][0]['inspection_fault']
    assert db.session.query(AuditEvent).filter_by(action='CLEAR_LOCKER_INSPECTION').count() == 0
    assert db.session.query(AuditEvent).filter_by(action='LOCKER_INSPECTION_AUTO_CLEARED').count() == 1
    assert component.reserved_stock == 2 and not assignment.released_at
    assert order.status == RequestStatus.APPROVED_PENDING_PACKING


def test_unassign_is_staff_csrf_and_only_releases_idle_packing_bay(app, rig):
    client, order, component, staff, assignment = rig
    url = f'/staff/locker-assignments/{assignment.id}/reset'
    signed(client, db.session.get(User, order.student_id))
    assert client.post(url, data={'csrf_token': csrf(client, '/student/requests')}).status_code == 403
    signed(client, staff)
    token = csrf(client, PAGE)
    assert client.post(url).status_code == 400
    assert b'Reset / Unassign Bay' in client.get('/staff').data
    assert client.post(url, data={'csrf_token': token}).status_code == 302
    assert client.post(url, data={'csrf_token': token}).status_code == 400
    assert assignment.released_at and component.physical_stock == 10 and component.reserved_stock == 2
    assert db.session.get(Locker, assignment.locker_id).state == LockerState.AVAILABLE
    assert order.status == RequestStatus.APPROVED_PENDING_PACKING
    assert db.session.query(AuditEvent).filter_by(action='RESET_LOCKER_ASSIGNMENT', actor_id=staff.id).count() == 1


def test_unassign_refuses_active_cycle_open_door_and_occupied_bay(app, rig):
    client, order, component, staff, assignment = rig
    url = f'/staff/locker-assignments/{assignment.id}/reset'
    signed(client, staff)
    token = csrf(client, PAGE)
    locker = db.session.get(Locker, assignment.locker_id)
    locker.door_state = DoorState.OPEN
    db.session.commit()
    assert client.post(url, data={'csrf_token': token}).status_code == 400
    locker.door_state = DoorState.CLOSED
    db.session.commit()
    session = scan(client, staff.rfid_uid)
    assert client.post(url, data={'csrf_token': token}).status_code == 400
    assert event(client, session, 'OPEN').status_code == 200
    assert status(client).status_code == 200
    assert order.status == RequestStatus.LOADING_IN_PROGRESS
    assert event(client, session, 'CLOSED').status_code == 200
    assert client.post(url, data={'csrf_token': token}).status_code == 400
    assert order.status == RequestStatus.READY_FOR_COLLECTION
    assert not assignment.released_at and component.reserved_stock == 2
