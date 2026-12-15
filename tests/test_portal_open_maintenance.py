"""Portal 'Open bay' is a staff maintenance observation, not a breach."""
from app.extensions import db
from app.models import AccessSession, AuditEvent
from tests.test_locker_operations import status
from tests.test_phase2 import csrf, signed
from tests.test_phase3 import device_status, rig  # noqa: F401  (rig is a fixture)


def _staff_token(client):
    return csrf(client, '/staff?tab=lockers')


def test_portal_open_is_matched_as_maintenance(app, rig):
    client, order, component, staff, assignment = rig
    device_status(client)
    signed(client, staff)
    assert client.post(f'/staff/lockers/{assignment.locker_id}/open',
                       data={'csrf_token': _staff_token(client)}).status_code == 302
    reply = device_status(client).get_json()
    assert reply['command_kind'] == 'open'
    token = reply['command_token']

    # Controller acknowledges the pulse (door still reported closed) ...
    ack = device_status(client, command_token=token, command_kind='open', command_ok=True).get_json()
    assert ack['lockers'][0]['inspection_required'] is False
    # ... then reports the door OPEN and CLOSED under the command token.
    opened = status(client, 'OPEN', maintenance_access_id=token).get_json()
    assert opened['lockers'][0]['inspection_required'] is False
    closed = status(client, 'CLOSED', maintenance_access_id=token).get_json()
    assert closed['lockers'][0]['inspection_required'] is False

    assert db.session.query(AuditEvent).filter_by(action='DOOR_INSPECTION_REQUIRED').count() == 0
    audit = db.session.query(AuditEvent).filter_by(action='STAFF_MAINTENANCE_UNLOCK').one()
    assert audit.actor_id == staff.id and audit.entity_reference == token
    assert audit.details['mode'] == 'online' and audit.details.get('portal') is True
    assert audit.details.get('opened') is True and audit.details.get('closed') is True
    assert db.session.query(AccessSession).count() == 0
