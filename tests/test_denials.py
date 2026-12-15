"""Deny replies must tell the person at the locker what to do next."""
from tests.test_phase3 import device_status, rig, scan


def test_unknown_card_tells_the_user_what_to_do(rig):
    client, *_ = rig
    reply = scan(client, 'DEADBEEF')
    assert reply['decision'] == 'DENY'
    assert reply['reason'] == 'CARD_NOT_KNOWN'
    assert reply['lcd'] == {'line1': 'Card not registered', 'line2': 'See staff'}


def test_student_without_a_ready_order_gets_a_clear_reason(rig):
    client, *_ = rig
    reply = scan(client, 'AABBCCDD')
    assert reply['decision'] == 'DENY'
    assert reply['reason'] == 'NO_ELIGIBLE_ORDER'
    assert reply['lcd']['line1'] == 'Nothing to open'


def test_staff_tap_while_controller_faulted_reports_the_fault(rig):
    client, *_ = rig
    device_status(client, fault=True)
    reply = scan(client, '11223344')
    assert reply['decision'] == 'DENY'
    assert reply['reason'] == 'LOCKER_FAULT'
    assert reply['lcd'] == {'line1': 'Locker fault', 'line2': 'Staff must clear'}
