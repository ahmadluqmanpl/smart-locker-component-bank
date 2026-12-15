from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from app.extensions import db
from app.models import (Component, ComponentRequest, InventoryMovement, Locker, LockerAssignment,
                        NotificationOutbox, RequestStatus, Role, User, now, AccessSession, AuditEvent, DeviceEvent)
from app.services.workflows import checkout, decide, assign, movement, locked
from app.services.hardware import expire, scan
from tests.test_phase2 import PDF, checkout_fields, csrf

pytestmark = pytest.mark.postgres


def test_mutation_holds_row_and_advisory_lock_until_commit(pg, bank):
    locked(Component, 1)
    with db.engine.connect() as observer:
        assert not observer.scalar(text('SELECT pg_try_advisory_xact_lock(734240032)'))
        with pytest.raises(OperationalError) as conflict:
            observer.execute(db.select(Component).where(Component.id == 1).with_for_update(nowait=True))
        assert conflict.value.orig.sqlstate == '55P03'
        observer.rollback()
        db.session.commit()
        assert observer.scalar(text('SELECT pg_try_advisory_xact_lock(734240032)'))
        assert observer.execute(db.select(Component.id).where(Component.id == 1).with_for_update(nowait=True)).scalar_one() == 1


@pytest.fixture
def bank(pg):
    # Only tables in the freshly created, random database owned by this module.
    assert db.engine.url.database.startswith('component_bank_test_')
    tables = ', '.join(db.engine.dialect.identifier_preparer.format_table(t) for t in db.metadata.sorted_tables)
    db.session.execute(text(f'TRUNCATE {tables} RESTART IDENTITY'))
    users = []
    for i, role in enumerate([Role.STUDENT, Role.STUDENT, Role.LECTURER, Role.STAFF, Role.STAFF]):
        domain = '@student.utem.edu.my' if role == Role.STUDENT else '@utem.edu.my'
        prefix = str(i) if role == Role.STUDENT else f'u{i}'
        user = User(role=role, email=prefix + domain, full_name=str(i), institutional_id=str(i),
                    password_hash='unused', email_verified_at=now(), rfid_uid=f'ABCD000{i}')
        db.session.add(user)
        users.append(user)
    db.session.add_all([Component(sku=s, name=s, category='Test', subcategory='Test', physical_stock=1) for s in 'AB'])
    db.session.add(Locker(code='L01', door_state='CLOSED'))
    db.session.commit()
    return [u.id for u in users]


def race(app, *jobs):
    barrier = Barrier(len(jobs), timeout=10)

    def worker(job):
        with app.app_context():
            db.session.execute(text("SET LOCAL statement_timeout = '12s'"))
            barrier.wait()
            try:
                result = job()
                db.session.commit()
                return result
            except (ValueError, IntegrityError) as exc:
                db.session.rollback()
                return str(exc)

    with ThreadPoolExecutor(len(jobs)) as pool:
        results = list(pool.map(worker, jobs))
    db.session.expire_all()
    return results


def reserve(bank, student, cart):
    return checkout(db.session.get(User, bank[student]), cart, bank[2], 'Project', 'Lab').id


@pytest.mark.parametrize('stock,second_cart', [(1, {1: 1}), (1, {2: 1, 1: 1}), (3, {1: 2})])
def test_final_units_and_reverse_order(pg, bank, stock, second_cart):
    db.session.get(Component, 1).physical_stock = stock
    db.session.commit()
    results = race(pg, lambda: reserve(bank, 0, dict(sorted(second_cart.items()))),
                   lambda: reserve(bank, 1, second_cart))
    assert sum(isinstance(x, int) for x in results) == 1
    remaining = stock - second_cart[1]
    assert f'Only {remaining} available' in results
    assert db.session.get(Component, 1).available_stock == remaining
    assert db.session.query(ComponentRequest).count() == 1
    assert db.session.query(InventoryMovement).count() == len(second_cart)


def test_late_failure_rolls_back(pg, bank):
    results = race(pg, lambda: reserve(bank, 0, {1: 1, 2: 2}), lambda: reserve(bank, 1, {2: 1}))
    assert isinstance(results[1], int)
    assert results[0] in ('Only 1 available', 'Only 0 available')
    assert db.session.get(Component, 1).reserved_stock == 0
    assert db.session.query(InventoryMovement).count() == db.session.query(ComponentRequest).count() == 1


def test_same_signed_cart_checkout_race_creates_one_request(pg, bank, monkeypatch):
    from app import portal

    # Ensure both requests reach the gate before either can commit.
    guard = portal.transaction_guard
    competing = Barrier(2, timeout=10)

    def synchronized_guard():
        competing.wait()
        guard()

    monkeypatch.setattr(portal, 'transaction_guard', synchronized_guard)
    # Two units let both transactions succeed unless the checkout token deduplicates them.
    db.session.get(Component, 1).physical_stock = 2
    db.session.commit()
    initial = pg.test_client()
    with initial.session_transaction() as session:
        session['user_id'] = bank[0]
    assert initial.post('/student/cart', data=dict(csrf_token=csrf(initial, '/student/cart'),
                                                   component_id=1, quantity=1)).status_code == 302
    fields = checkout_fields(initial, db.session.get(User, bank[2]))
    cookie_name = pg.config['SESSION_COOKIE_NAME']
    cookie = initial.get_cookie(cookie_name).value

    def submit():
        browser = pg.test_client()
        browser.set_cookie(cookie_name, cookie)
        response = browser.post('/student/checkout', data=dict(fields, schematic=(BytesIO(PDF), 'drawing.pdf')))
        return response.status_code, response.location

    first, second = race(pg, submit, submit)
    order = db.session.query(ComponentRequest).one()
    assert first == second == (302, f'/requests/{order.id}')
    assert db.session.get(Component, 1).reserved_stock == 1
    assert db.session.query(InventoryMovement).count() == 1
    assert db.session.query(NotificationOutbox).filter_by(template='lecturer_alert').count() == 1
    files = [p for p in Path(pg.config['SCHEMATIC_UPLOAD_DIR']).rglob('*') if p.is_file()]
    assert len(files) == 1 and files[0].read_bytes() == PDF


def test_adjust_vs_reserve(pg, bank):
    def adjust():
        movement(locked(Component, 1), db.session.get(User, bank[3]), -1, 0, 'ADJUST')
        return 'adjusted'

    adjusted, reservation = race(pg, adjust, lambda: reserve(bank, 0, {1: 1}))
    c = db.session.get(Component, 1)
    assert (c.physical_stock, c.reserved_stock) == ((0, 0) if adjusted == 'adjusted' else (1, 1))
    assert isinstance(reservation, int) == (adjusted != 'adjusted')
    assert db.session.query(InventoryMovement).count() == 1


def approved(bank, i):
    order = reserve(bank, i, {i + 1: 1})
    decide(db.session.get(User, bank[2]), order, True)
    db.session.commit()
    return order


@pytest.mark.parametrize('direct', [False, True], ids=['service', 'partial-unique-index'])
def test_last_locker(pg, bank, direct):
    orders = [approved(bank, i) for i in range(2)]

    def claim(i):
        if direct:
            db.session.add(LockerAssignment(request_id=orders[i], locker_id=1, assigned_staff_id=bank[3+i]))
        else:
            assign(db.session.get(User, bank[3+i]), orders[i], 1)
        return 'assigned'

    results = race(pg, lambda: claim(0), lambda: claim(1))
    assert results.count('assigned') == 1
    assert any(('duplicate key' if direct else 'Locker is unavailable') in str(x) for x in results)
    assert db.session.query(LockerAssignment).count() == 1


def test_replays_then_collection_vs_expiry(pg, bank):
    order = approved(bank, 0)
    assign(db.session.get(User, bank[3]), order, 1)
    db.session.commit()

    def replay(endpoint, **fields):
        payload = dict(device_id=pg.config['ESP32_DEVICE_ID'], event_id=str(uuid4()), **fields)

        def send():
            response = pg.test_client().post('/api/esp32/' + endpoint, json=payload, headers={'X-API-Key': 'phase4-key'})
            assert response.status_code == 200
            return response.json

        a, b = race(pg, send, send)
        assert a == b
        return a

    session = replay('rfid-scan', uid='ABCD0003')['access_session_id']
    for sequence, state in enumerate(['OPEN', 'CLOSED'], 1):
        replay('door-event', access_session_id=session, locker_id='L01', sequence=sequence, state=state)
    assert db.session.query(DeviceEvent).count() == 3 and db.session.query(AccessSession).count() == 1
    record = db.session.get(ComponentRequest, order)
    boundary = record.expires_at
    def collect():
        from app.services.workflows import transaction_guard
        transaction_guard()
        return scan('ABCD0000', boundary - timedelta(milliseconds=1), 30, 1500)['decision']
    result, _ = race(pg, collect, lambda: expire(boundary))
    assert record.status == (RequestStatus.READY_FOR_COLLECTION if result == 'ALLOW' else RequestStatus.EXPIRED_UNCLAIMED)
    assert db.session.query(AccessSession).count() == (2 if result == 'ALLOW' else 1)


def test_offline_maintenance_receipt_races_across_status_events(pg, bank):
    db.session.add_all(Locker(code=code) for code in ('L02', 'L03', 'L04'))
    db.session.commit()
    receipt_id = str(uuid4())

    def send():
        response = pg.test_client().post('/api/esp32/status', headers={'X-API-Key': 'phase4-key'}, json=dict(
            event_id=str(uuid4()), device_id=pg.config['ESP32_DEVICE_ID'], boot=False,
            doors={'L01': 'CLOSED', 'L02': 'UNKNOWN', 'L03': 'UNKNOWN', 'L04': 'UNKNOWN'},
            offline_maintenance_receipts=[dict(receipt_id=receipt_id, uid='ABCD0003', locker_id='L01', state='UNKNOWN')]))
        assert response.status_code == 200
        return response.json['acknowledged_maintenance_receipts']

    assert race(pg, send, send) == [[receipt_id], [receipt_id]]
    assert db.session.query(AuditEvent).filter_by(action='STAFF_MAINTENANCE_UNLOCK').one().actor_id == bank[3]


def test_active_session_index(pg, bank):
    from app.models import AccessPurpose
    order = approved(bank, 0)
    assignment = assign(db.session.get(User, bank[3]), order, 1)
    db.session.commit()
    identity = assignment.id

    def authorize():
        db.session.add(AccessSession(assignment_id=identity, locker_id=1, actor_id=bank[3],
                                     purpose=AccessPurpose.LOAD, authorization_deadline=now() + timedelta(seconds=30)))
        return 'authorized'

    results = race(pg, authorize, authorize)
    assert results.count('authorized') == 1 and any('uq_active_session_locker' in x for x in results)
    assert db.session.query(AccessSession).count() == 1
