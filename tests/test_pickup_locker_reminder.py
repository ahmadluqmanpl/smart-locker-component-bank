"""Students are reminded which locker holds their components (email, list, catalogue)."""
from datetime import timedelta

from flask import render_template

from app.extensions import db
from app.models import Locker, RequestStatus, now
from app.services.notifications import display_time
from app.services.workflows import assign, checkout, decide
from tests.test_phase2 import setup, signed  # noqa: F401  (setup is a fixture)


def _assigned_order(student, lecturer, staff, component):
    order = checkout(student, {component.id: 2}, lecturer.id, 'Project', 'Purpose')
    decide(lecturer, order.id, True)
    locker = db.session.scalar(db.select(Locker).filter_by(code='L01'))
    assign(staff, order.id, locker.id)
    db.session.commit()
    return order


def _mark_ready(order):
    order.status = RequestStatus.READY_FOR_COLLECTION
    order.ready_at = now() - timedelta(hours=1)
    order.expires_at = order.ready_at + timedelta(hours=24)
    db.session.commit()


def test_ready_email_tells_the_student_the_locker(app):
    payload = {'reference': 'REQ-1', 'locker': 'L02', 'expires_at': now().isoformat()}
    text = render_template('email/ready.txt', payload=payload, name='Test', display_time=display_time)
    html = render_template('email/ready.html', payload=payload, name='Test', display_time=display_time)
    assert 'in locker L02' in text and 'Locker: L02' in text
    assert 'locker <strong>L02</strong>' in html and 'Locker</td>' in html and '>L02<' in html
    # A payload without a locker still renders a grammatical sentence.
    bare = render_template('email/ready.txt', payload={'reference': 'REQ-1'}, name='Test', display_time=display_time)
    assert 'in locker' not in bare


def test_student_requests_list_shows_the_assigned_locker(app, setup):
    student, lecturer, staff, component = setup
    _assigned_order(student, lecturer, staff, component)
    client = app.test_client()
    signed(client, student)
    html = client.get('/student/requests').get_data(as_text=True)
    assert '<th scope="col">Locker</th>' in html
    assert '<strong>L01</strong>' in html


def test_catalogue_shows_ready_pickup_with_the_locker(app, setup):
    student, lecturer, staff, component = setup
    order = _assigned_order(student, lecturer, staff, component)
    client = app.test_client()
    signed(client, student)
    assert 'Ready for pickup' not in client.get('/catalogue').get_data(as_text=True)
    _mark_ready(order)
    html = client.get('/catalogue').get_data(as_text=True)
    assert 'Ready for pickup' in html
    assert 'Locker <strong>L01</strong>' in html
    assert order.public_reference in html
