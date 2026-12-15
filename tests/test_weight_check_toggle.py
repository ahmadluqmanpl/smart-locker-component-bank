"""Staff can switch the advisory weight check off per bay and the controller hears it."""
from uuid import uuid4

import pytest

from app.extensions import db
from app.models import AuditEvent, Locker, LockerState, Role, User, now
from tests.test_phase2 import csrf


@pytest.fixture
def staff(app):
    app.config.update(ESP32_API_KEY='weight-key', ESP32_DEVICE_ID='FTKEK-ESP32-01')
    user = User(full_name='Weight Staff', institutional_id='W1', email='weight.staff@example.com',
                role=Role.STAFF, email_verified_at=now(), password_hash='unused')
    locker = Locker(code='L01', state=LockerState.AVAILABLE)
    bays = [Locker(code=code, state=LockerState.AVAILABLE) for code in ('L02', 'L03', 'L04')]
    db.session.add_all([user, locker, *bays])
    db.session.commit()
    with app.test_client() as client:
        with client.session_transaction() as session:
            session['user_id'] = user.id
        yield client, user, locker


def test_toggle_flips_the_bay_and_audits(staff):
    client, user, locker = staff
    assert locker.weight_check_enabled is True

    assert client.post(f'/staff/lockers/{locker.id}/weight-check',
                       data={'csrf_token': csrf(client, '/staff?tab=lockers')}).status_code == 302
    db.session.refresh(locker)
    assert locker.weight_check_enabled is False
    assert db.session.query(AuditEvent).filter_by(action='WEIGHT_CHECK_TOGGLED').count() == 1

    assert client.post(f'/staff/lockers/{locker.id}/weight-check',
                       data={'csrf_token': csrf(client, '/staff?tab=lockers')}).status_code == 302
    db.session.refresh(locker)
    assert locker.weight_check_enabled is True


def test_status_report_carries_the_switch(staff, app):
    client, user, locker = staff
    locker.weight_check_enabled = False
    db.session.commit()

    device = app.test_client()
    response = device.post('/api/esp32/status', headers={'X-API-Key': app.config['ESP32_API_KEY']},
                           json=dict(event_id=str(uuid4()), device_id='FTKEK-ESP32-01', boot=False,
                                     doors={'L01': 'CLOSED', 'L02': 'CLOSED', 'L03': 'CLOSED', 'L04': 'CLOSED'}))
    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.get_json()
    entry = next(x for x in body['lockers'] if x['locker_id'] == 'L01')
    assert entry['weight_check_enabled'] is False
