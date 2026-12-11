import re

from app.config import configuration
from app.extensions import db
from app.models import AuditEvent, Locker, LockerAssignment, LockerState, RequestStatus
from tests.test_locker_operations import status
from tests.test_phase2 import csrf, signed
from tests.test_phase3 import rig


def test_commissioned_bays_configuration(monkeypatch):
    monkeypatch.delenv('COMMISSIONED_LOCKERS', raising=False)
    with monkeypatch.context() as context:
        context.setattr('app.config.load_dotenv', lambda: None)
        assert configuration()['COMMISSIONED_LOCKERS'] == {'L01'}
        context.setenv('COMMISSIONED_LOCKERS', ' l01, L03, , L03 ')
        assert configuration()['COMMISSIONED_LOCKERS'] == {'L01', 'L03'}
        context.setenv('COMMISSIONED_LOCKERS', '')
        assert not configuration()['COMMISSIONED_LOCKERS']


def test_uncommissioned_bays_cannot_be_assigned(rig):
    client, order, component, staff, assignment = rig
    signed(client, staff)
    token = csrf(client, '/staff')
    assert client.post(f'/staff/locker-assignments/{assignment.id}/reset', data={'csrf_token': token}).status_code == 302
    bays = db.session.scalars(db.select(Locker).order_by(Locker.code)).all()
    first, second, *_ = bays
    page = client.get('/staff').text
    assert re.findall(r'<option value="(\d+)">L\d+</option>', page) == [str(first.id)]
    response = client.get('/staff/lockers/status').get_json()
    assert [bay['commissioned'] for bay in response['lockers']] == [True, False, False, False]
    assert [bay['state_label'] for bay in response['lockers']] == ['Available'] + ['Not commissioned'] * 3
    assert response['lockers'][1]['door'] == 'UNKNOWN'
    assign_url = f'/staff/requests/{order.id}/assign'
    response = client.post(assign_url, data={'csrf_token': token, 'locker_id': second.id})
    assert response.status_code == 400 and 'not commissioned' in response.text
    assert not db.session.scalar(db.select(LockerAssignment.id).filter_by(released_at=None))
    assert db.session.query(AuditEvent).filter_by(action='ASSIGN_LOCKER').count() == 1  # From rig only.
    assert second.state == LockerState.AVAILABLE
    assert order.status == RequestStatus.APPROVED_PENDING_PACKING and component.reserved_stock == 2
    first.weight_warning = True  # Advisory only; this is not an inspection fault.
    db.session.commit()
    assert client.post(assign_url, data={'csrf_token': token, 'locker_id': first.id}).status_code == 302


def test_live_lockers_renders_and_clears_weight_warning(rig):
    client, _, _, staff, _ = rig
    signed(client, staff)
    for warning in (True, False):
        assert status(client, weight_warning=warning).status_code == 200
        live = client.get('/staff/lockers/status').get_json()['lockers'][0]
        assert live['weight_warning'] is warning
        assert not live['inspection_fault']
        card = client.get('/staff?tab=lockers').text.split('data-locker-code="L01"', 1)[1].split('</article>', 1)[0]
        badge = re.search(r'data-locker-weight-warning([^>]*)>L01: Weight warning', card)
        assert badge and ('hidden' not in badge[1]) is warning
