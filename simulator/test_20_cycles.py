"""Run inside the private simulator/compose.yaml web service using python -m."""
import argparse
from collections import Counter
from datetime import timedelta
import json
from pathlib import Path
import re
from uuid import uuid4

import requests
from sqlalchemy import text

from app import create_app
from app.extensions import db
from app.models import (Component, ComponentRequest, ItemType, Loan, Locker, LockerState,
                        NotificationOutbox, NotificationState, Role, User)
from app.services.hardware import expire
from app.services.notifications import dispatch_one

BASE = 'http://127.0.0.1:5000'
KEY = 'simulator-device-only'
UID = {'staff': '11223344', 'student': 'AABBCCDD'}


class Portal:
    def __init__(self, role, email):
        self.http = requests.Session()
        path = '/login/' + role
        self.token(path)
        self.post(path, email=email, password='local-simulator-only')
        self.token({'staff': '/staff', 'student': '/student/cart', 'lecturer': '/lecturer'}[role])

    def token(self, path):
        page = self.http.get(BASE + path, timeout=10)
        page.raise_for_status()
        self.csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text)[1]
        return page.text

    def post(self, path, expected=302, *, files=None, **data):
        response = self.http.post(BASE + path, data=dict(csrf_token=self.csrf, **data), files=files,
                                  timeout=10, allow_redirects=False)
        assert response.status_code == expected, (path, response.status_code)
        return response


def device(endpoint, expected=200, key=KEY, **fields):
    fields.setdefault('event_id', str(uuid4()))
    response = requests.post(BASE + '/api/esp32/' + endpoint, timeout=10,
                             headers={'X-API-Key': key} if key else {},
                             json=dict(device_id='FTKEK-ESP32-01', **fields))
    assert response.status_code == expected, (endpoint, response.status_code, response.text)
    return response.json()


def doors(role, purpose, locker, while_open=None, remaining=0):
    fields = dict(uid=UID[role], event_id=str(uuid4()))
    scan = device('rfid-scan', **fields)
    assert device('rfid-scan', **fields) == scan
    assert (scan['purpose'], scan['locker_id']) == (purpose, locker.code)
    if purpose == 'COLLECT':
        assert scan['remaining_ready_count'] == remaining
    session = dict(access_session_id=scan['access_session_id'], locker_id=locker.code)
    device('door-event', 409, **session, state='CLOSED', sequence=2)
    device('door-event', **session, state='OPEN', sequence=1)
    if while_open:
        while_open()
    fields = dict(**session, state='CLOSED', sequence=2, event_id=str(uuid4()))
    closed = device('door-event', **fields)
    assert device('door-event', **fields) == closed
    return closed


def inventory():
    return {k: (p, r) for k, p, r in db.session.execute(db.select(Component.id, Component.physical_stock, Component.reserved_stock))}


def run(report):
    if not __debug__ or db.engine.url.database != 'phase4_simulator' or db.session.scalar(text('select current_database()')) != 'phase4_simulator':
        raise RuntimeError('Requires isolated simulator Compose project and enabled assertions')
    assert db.session.query(ComponentRequest).count() == db.session.query(NotificationOutbox).count() == 0
    mail = 'http://mailpit:8025/api/v1/messages'
    assert requests.get(mail, timeout=5).json()['total'] == 0
    users = {role.value: db.session.query(User).filter_by(role=role).order_by(User.id).first() for role in Role}
    for role, uid in UID.items():
        users[role].rfid_uid = uid
    db.session.commit()
    staff = Portal('staff', users['staff'].email)
    lockers = db.session.query(Locker).order_by(Locker.code).all()
    assert len(lockers) == 4
    device('status', boot=True, doors={x.code: 'CLOSED' for x in lockers})
    for key in (None, 'wrong'):
        device('rfid-scan', 401, key, uid='DEADBEEF')
    assert device('rfid-scan', uid='DEADBEEF')['decision'] == 'DENY'
    initial = inventory()
    expected = initial.copy()
    items = db.session.query(Component).filter(Component.physical_stock >= 30, Component.is_active.is_(True)).order_by(Component.id).limit(2).all()
    assert len(items) == 2
    borrowed = db.session.query(Component).filter_by(item_type=ItemType.BORROW_ONLY).one()

    def check_stock(products, physical, reserved):
        for product in products:
            p, r = expected[product.id]
            expected[product.id] = (p + physical, r + reserved)
        assert inventory() == expected

    def prepare(products, locker):
        student, lecturer, packer = [Portal(role, users[role].email) for role in ('student', 'lecturer', 'staff')]
        for product in products:
            student.post('/student/cart', component_id=product.id, quantity=1)
        cart = student.token('/student/cart')
        checkout_token = re.search(r'name="checkout_token" value="([^"]+)"', cart)[1]
        response = student.post('/student/checkout', lecturer_id=users['lecturer'].id,
                                checkout_token=checkout_token, project_title='Simulator', purpose='Phase 4',
                                files={'schematic': ('simulator.pdf', b'%PDF-1.4\n%%EOF\n', 'application/pdf')})
        identity = int(response.headers['Location'].split('/')[-1])
        check_stock(products, 0, 1)
        lecturer.post(f'/lecturer/requests/{identity}/approve')
        packer.post(f'/staff/requests/{identity}/assign', locker_id=locker.id)
        result = doors('staff', 'LOAD', locker)
        assert result['request_status'] == 'READY_FOR_COLLECTION'
        order = db.session.get(ComponentRequest, identity)
        assert order.expires_at - order.ready_at == timedelta(hours=24)
        return student, order, products, locker

    def collect(student, order, products, locker, remaining=0):
        def ajar():
            db.session.refresh(order)
            assert order.status.value == 'READY_FOR_COLLECTION' and order.collected_at is None
            assert inventory() == expected
        result = doors('student', 'COLLECT', locker, ajar, remaining)
        assert result['request_status'] == 'COLLECTED' and result['locker_state'] == 'AVAILABLE'
        assert result['receipt_reference'] == f'RCPT-{order.id:06d}'
        receipt = student.http.get(BASE + f'/requests/{order.id}/receipt', timeout=10)
        assert receipt.status_code == 200 and order.public_reference in receipt.text
        check_stock(products, -1, -1)

    for i in range(20):
        collect(*prepare(items, lockers[i % 4]))
        report['cycles'] += 1
    first = prepare(items, lockers[0])
    second = prepare([borrowed], lockers[1])
    collect(*first, remaining=1)
    collect(*second)
    loan = db.session.query(Loan).one()
    staff.post(f'/staff/loans/{loan.id}/return', quantity=1, note='Intact')
    check_stock([borrowed], 1, 0)
    student, expired, _, locker = prepare(items, lockers[0])
    expire(expired.expires_at)  # Isolated CLI-only clock; no production backdate endpoint.
    assert device('rfid-scan', uid=UID['student'])['decision'] == 'DENY'
    path = f'/staff/requests/{expired.id}/clearance'
    staff.post(path)
    access_id = str(uuid4())
    grant = device('rfid-scan', uid=UID['staff'], event_id=access_id)
    assert grant['action'] == 'staff_maintenance_unlock' and 'access_session_id' not in grant
    for state in ('OPEN', 'CLOSED'):
        device('status', boot=False, maintenance_access_id=access_id,
               doors={bay.code: state if bay.code == locker.code else 'CLOSED' for bay in lockers})
    assert inventory() == expected
    staff.post(path)
    check_stock(items, 0, -1)
    empty = db.session.query(Component).filter_by(physical_stock=0).first()
    student.post('/student/cart', 400, component_id=empty.id, quantity=1)
    assert inventory() == expected

    # Drain via the same SMTP dispatcher as the background worker.
    import time
    deadline = time.monotonic() + 60
    while db.session.query(NotificationOutbox).filter(NotificationOutbox.state != NotificationState.SENT).count():
        assert time.monotonic() < deadline, 'SMTP drain timed out'
        if not dispatch_one():
            time.sleep(.1)
    counts = Counter(x.template for x in db.session.query(NotificationOutbox))
    assert counts == dict(lecturer_alert=23, approval=23, ready=23, receipt=22, expired_staff=1, expired_student=1)
    messages = requests.get(mail, timeout=5).json()['total']
    assert messages == sum(counts.values())
    available = db.session.query(Locker).filter_by(state=LockerState.AVAILABLE).count()
    assert available == 4 and all(r == 0 for p, r in expected.values())
    report.update(physical_before=sum(p for p, r in initial.values()), physical_after=sum(p for p, r in expected.values()),
                  reservations=0, lockers_available=available, templates=counts, mailpit=messages, passed=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--confirm-demo-run', required=True, action='store_true')
    parser.parse_args()
    report = dict(passed=False, cycles=0)
    try:
        with create_app().app_context():
            run(report)
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        path = Path('reports/phase4-simulator-report.json')
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report))
