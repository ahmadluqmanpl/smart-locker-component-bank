import re
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest

from app.extensions import db
from app.models import Component, ItemType, RequestStatus, LockerState, User, Role, now
from app.services.workflows import assign, checkout, decide
from tests.test_phase2 import setup, signed, csrf


def test_every_role_scoped_method_rejects_other_roles(app, setup):
    # Tap enrolment endpoints are shared by students and staff (both can link a card).
    shared = {'/student/rfid/status', '/student/rfid/start', '/student/rfid/cancel',
              '/staff/rfid/status', '/staff/rfid/start', '/staff/rfid/cancel'}
    for actor in setup[:3]:
        client = app.test_client()
        signed(client, actor)
        token = csrf(client)
        for rule in app.url_map.iter_rules():
            if rule.rule in shared:
                continue
            root = rule.rule.split('/')[1]
            required = 'student' if root == 'catalogue' else root
            if required not in ('student', 'lecturer', 'staff') or required == actor.role.value:
                continue
            path = re.sub(r'<int:\w+>', '1', rule.rule).replace('<decision>', 'approve').replace('<kind>', 'inventory')
            for method in rule.methods - {'OPTIONS', 'HEAD'}:
                response = client.open(path, method=method, headers={'X-CSRFToken': token})
                assert response.status_code == 403, (actor.role, path, method)


def test_unowned_request_actions(app, setup):
    student, lecturer, _, part = setup
    order = checkout(student, {part.id: 1}, lecturer.id, 'Lab', 'Study')
    for role in [Role.STUDENT, Role.LECTURER]:
        email = role.value + '@student.utem.edu.my' if role == Role.STUDENT else f'other.{role.value}@utem.edu.my'
        other = User(full_name='Other', email=email, institutional_id=role.value,
                     role=role, password_hash='unused', email_verified_at=now())
        db.session.add(other)
        db.session.commit()
        client = app.test_client()
        signed(client, other)
        for suffix in ['', '?fragment=status', '/status', '/status?live=1', '/receipt']:
            expected = 403 if role == Role.LECTURER and suffix == '/receipt' else 404
            assert client.get(f'/requests/{order.id}{suffix}').status_code == expected
        if role == Role.LECTURER:
            for action in ['approve', 'reject']:
                assert client.post(f'/lecturer/requests/{order.id}/{action}', data={'csrf_token': csrf(client)}).status_code == 404
    assert order.status == RequestStatus.PENDING_APPROVAL and part.reserved_stock == 1


def test_resend_cooldown_and_sibling_verification_links(app, setup):
    from app.models import NotificationOutbox, VerificationToken
    from app.services.notifications import verification_secret
    student = setup[0]
    student.email_verified_at = None
    db.session.commit()
    client = app.test_client()
    token = csrf(client)
    assert client.post('/login', data=dict(csrf_token=token, email=student.email, password='test-password-123')).status_code == 400
    for email in [student.email, student.email, 'absent@student.utem.edu.my']:
        result = client.post('/verification/resend', data=dict(csrf_token=token, email=email))
        assert result.status_code == 200 and b'If eligible' in result.data
    assert db.session.query(VerificationToken).count() == 1
    app.config['VERIFICATION_RESEND_SECONDS'] = 0
    client.post('/verification/resend', data=dict(csrf_token=token, email=student.email))
    links = [row.payload['token_id'] for row in db.session.query(NotificationOutbox).order_by(NotificationOutbox.id)]
    assert len(links) == 2
    for identity, status in zip(links, [302, 400]):
        assert client.post(f'/verify/{identity}/{verification_secret(identity)}', data=dict(csrf_token=token)).status_code == status


def test_catalogue_combined_filters_and_page_boundary(app, setup):
    student, _, _, part = setup
    for i in range(29):
        db.session.add(Component(sku=f'C{i}', name=f'Fixture-{i:02}', category='Lab', subcategory='Board',
                                 specification='Needle', physical_stock=int(i != 26), is_active=i != 27,
                                 item_type=ItemType.BORROW_ONLY if i == 25 else ItemType.CONSUMABLE))
    db.session.commit()
    client = app.test_client()
    signed(client, student)
    url = '/catalogue?q=needle&category=Lab&subcategory=Board&available=1&page='
    first, second = [client.get(url + page).text for page in ('1', '2')]
    assert set(re.findall('Fixture-\\d+', first)) == {f'Fixture-{i:02}' for i in range(25)}
    assert set(re.findall('Fixture-\\d+', second)) == {'Fixture-25', 'Fixture-28'}
    assert 'borrow' in second.lower() and part.name not in first + second
    for html, attribute, page in [
        (first, 'rel="next"', '2'), (second, 'rel="prev"', '1'),
        (client.get('/student/cart').text, 'id="continue-browsing"', '2'),
    ]:
        link = re.search(rf'{attribute} href="([^"]+)"', html)
        target = urlsplit(unescape(link[1]))
        assert target.path == '/catalogue'
        assert parse_qs(target.query) == parse_qs(urlsplit(url + page).query)


def test_decision_and_assignment_state_matrix(app, setup):
    student, lecturer, staff, part = setup
    order = checkout(student, {part.id: 1}, lecturer.id, 'Lab', 'Study')
    from app.models import Locker
    locker = db.session.query(Locker).one()
    for state in RequestStatus:
        if state == RequestStatus.READY_FOR_COLLECTION:
            from datetime import timedelta
            order.ready_at = now()
            order.expires_at = order.ready_at + timedelta(hours=24)
        for approved, target in [(True, RequestStatus.APPROVED_PENDING_PACKING), (False, RequestStatus.REJECTED)]:
            if state not in (RequestStatus.PENDING_APPROVAL, target):
                order.status = state
                with pytest.raises(ValueError, match='already decided'):
                    decide(lecturer, order.id, approved)
                assert order.status == state
        for locker_state in LockerState:
            if state == RequestStatus.APPROVED_PENDING_PACKING and locker_state == LockerState.AVAILABLE:
                continue
            order.status, locker.state = state, locker_state
            with pytest.raises(ValueError, match='not awaiting packing|unavailable'):
                assign(staff, order.id, locker.id)
            assert (order.status, locker.state) == (state, locker_state)
