from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.models import ComponentRequest, InventoryMovement, NotificationOutbox, RequestStatus, Role, User, now
from app.services import schematic_storage, workflows
from tests.test_phase2 import PDF, checkout_fields, csrf, setup, signed


CART = '/student/cart'
CHECKOUT = '/student/checkout'
MAX_FILE = 10 * 1024 * 1024
PNG = b'\x89PNG\r\n\x1a\n'  # Upload validation identifies the format by its signature.
JPEG = b'\xff\xd8\xff\xe0'
WEBP = b'RIFF\x0c\x00\x00\x00WEBP'


def add(client, component, quantity=1):
    assert client.post(CART, data=dict(csrf_token=csrf(client, CART), component_id=component.id,
                                       quantity=quantity)).status_code == 302


@pytest.fixture
def ready_cart(app, setup):
    student, lecturer, staff, component = setup
    student.rfid_uid = 'AABBCCDD'
    db.session.commit()
    client = app.test_client()
    signed(client, student)
    add(client, component, 2)
    return SimpleNamespace(client=client, student=student, lecturer=lecturer, staff=staff, component=component,
                           directory=Path(app.config['SCHEMATIC_UPLOAD_DIR']))


def stored_paths(directory):
    return [p for p in directory.rglob('*') if p.is_file()]


def assert_no_submission(cart):
    assert db.session.query(ComponentRequest).count() == 0
    assert db.session.query(NotificationOutbox).count() == 0
    assert db.session.query(InventoryMovement).count() == 0
    db.session.refresh(cart.component)
    assert cart.component.reserved_stock == 0
    assert not stored_paths(cart.directory)
    assert cart.client.get('/student/cart/items').json['count'] == 2


@pytest.mark.parametrize('filename,content,mime', [
    ('drawing.PDF', PDF, 'application/pdf'),
    ('drawing.png', PNG, 'image/png'),
    ('drawing.jpg', JPEG, 'image/jpeg'),
    ('drawing.jpeg', JPEG, 'image/jpeg'),
    ('drawing.webp', WEBP, 'image/webp'),
    ('drawing', PDF, 'application/pdf'),
    ('../drawing.pdf', PDF, 'application/pdf'),
])
def test_checkout_persists_verified_attachment(ready_cart, filename, content, mime):
    cart = ready_cart
    fields = checkout_fields(cart.client, cart.lecturer, project_title='  Course project  ', purpose='  Testing  ',
                             schematic=(BytesIO(content), filename, 'application/octet-stream'))
    response = cart.client.post(CHECKOUT, data=fields)
    order = db.session.query(ComponentRequest).one()
    assert response.status_code == 302 and response.location == f'/requests/{order.id}'
    assert order.project_title == 'Course project' and order.purpose == 'Testing'
    assert order.status == RequestStatus.PENDING_APPROVAL
    assert db.session.query(InventoryMovement).count() == 1
    assert db.session.query(NotificationOutbox).filter_by(template='lecturer_alert').count() == 1
    assert cart.component.reserved_stock == 2
    assert cart.client.get('/student/cart/items').json['count'] == 0
    stored, = stored_paths(cart.directory)
    assert stored.name.lower() != Path(filename).name.lower()
    assert stored.read_bytes() == content
    assert order.schematic_storage_key == stored.name
    assert order.schematic_mime_type == mime
    assert order.schematic_size_bytes == len(content)
    assert order.schematic_uploaded_at is not None
    assert '/' not in order.schematic_original_filename and '\\' not in order.schematic_original_filename

    url = response.location + '/schematic'
    for suffix, disposition in [('', 'inline'), ('?download=1', 'attachment')]:
        download = cart.client.get(url + suffix)
        try:
            assert download.status_code == 200 and download.data == content
            assert download.mimetype == mime
            assert download.headers['Content-Disposition'].startswith(disposition + ';')
            assert download.headers['X-Content-Type-Options'] == 'nosniff'
            assert download.cache_control.no_store
            assert stored.name not in download.headers['Content-Disposition']
        finally:
            download.close()


@pytest.mark.parametrize('case', [
    'missing_file', 'empty_file', 'multiple_files', 'wrong_magic', 'mismatched_extension', 'unsupported_extension',
    'missing_csrf', 'missing_token', 'altered_token', 'blank_title', 'long_title', 'blank_purpose', 'long_purpose',
    'invalid_lecturer',
])
def test_invalid_checkout_leaves_no_side_effects_and_allows_retry(ready_cart, case):
    cart = ready_cart
    fields = checkout_fields(cart.client, cart.lecturer)
    if case == 'missing_file':
        del fields['schematic']
    elif case == 'missing_token':
        del fields['checkout_token']
    elif case == 'missing_csrf':
        del fields['csrf_token']
    else:
        fields.update({
            'empty_file': dict(schematic=(BytesIO(), 'drawing.pdf')),
            'multiple_files': dict(schematic=[(BytesIO(PDF), 'first.pdf'), (BytesIO(PDF), 'second.pdf')]),
            'wrong_magic': dict(schematic=(BytesIO(b'Not a PDF'), 'drawing.pdf', 'application/pdf')),
            'mismatched_extension': dict(schematic=(BytesIO(PNG), 'drawing.pdf')),
            'unsupported_extension': dict(schematic=(BytesIO(PDF), 'drawing.txt')),
            'altered_token': dict(checkout_token=fields['checkout_token'] + 'a'),
            'blank_title': dict(project_title=' \t '),
            'long_title': dict(project_title='x' * 256),
            'blank_purpose': dict(purpose=' \t '),
            'long_purpose': dict(purpose='x' * 4001),
            'invalid_lecturer': dict(lecturer_id=cart.staff.id),
        }[case])
    assert cart.client.post(CHECKOUT, data=fields).status_code == 400
    assert_no_submission(cart)
    assert cart.client.post(CHECKOUT, data=checkout_fields(cart.client, cart.lecturer)).status_code == 302


@pytest.mark.parametrize('size,accepted', [(MAX_FILE, True), (MAX_FILE + 1, False), (MAX_FILE + 1024 * 1024, False)])
def test_schematic_size_limit(ready_cart, size, accepted):
    cart = ready_cart
    content = PDF + b' ' * (size - len(PDF))
    response = cart.client.post(CHECKOUT, data=checkout_fields(cart.client, cart.lecturer,
                                                             schematic=(BytesIO(content), 'drawing.pdf')))
    if accepted:
        assert response.status_code == 302
        stored, = stored_paths(cart.directory)
        assert stored.stat().st_size == size
    else:
        assert response.status_code in (400, 413)
        assert_no_submission(cart)


@pytest.mark.parametrize('failure', ['replace', 'enqueue', 'commit'])
def test_checkout_failures_roll_back_database_and_remove_files(ready_cart, monkeypatch, failure):
    cart = ready_cart

    def fail(*args, **kwargs):
        raise OSError('disk full') if failure == 'replace' else SQLAlchemyError('database unavailable')

    fields = checkout_fields(cart.client, cart.lecturer)
    with monkeypatch.context() as patch:
        if failure == 'replace':
            patch.setattr(schematic_storage.os, 'replace', fail)
        elif failure == 'enqueue':
            patch.setattr(workflows, 'enqueue', fail)
        else:
            patch.setattr(db.session, 'commit', fail)
        response = cart.client.post(CHECKOUT, data=fields)
        assert response.status_code == 503
        assert b'Unable to submit the request' in response.data
        assert b'disk full' not in response.data and b'database unavailable' not in response.data
    assert_no_submission(cart)
    assert cart.client.post(CHECKOUT, data=checkout_fields(cart.client, cart.lecturer)).status_code == 302


def test_schematic_download_scope_and_legacy_requests(app, ready_cart):
    cart = ready_cart
    response = cart.client.post(CHECKOUT, data=checkout_fields(cart.client, cart.lecturer))
    assert response.status_code == 302
    detail_url = response.location
    url = detail_url + '/schematic'
    legacy = workflows.checkout(cart.student, {cart.component.id: 1}, cart.lecturer.id, 'Legacy', 'No file')
    other_student = User(role=Role.STUDENT, full_name='Other student', institutional_id='OTHER',
                         email='other@student.utem.edu.my', email_verified_at=now(), password_hash='unused')
    other_lecturer = User(role=Role.LECTURER, full_name='Other lecturer', institutional_id='LEC2',
                          email='other@utem.edu.my', email_verified_at=now(), password_hash='unused')
    db.session.add_all([other_student, other_lecturer])
    db.session.commit()

    for user in (cart.student, cart.lecturer, cart.staff):
        signed(cart.client, user)
        assert url in cart.client.get(detail_url).text
        assert cart.client.get(f'/requests/{legacy.id}').status_code == 200
        assert cart.client.get(f'/requests/{legacy.id}/schematic').status_code == 404
        download = cart.client.get(url)
        assert download.status_code == 200 and download.data == PDF
        download.close()

    for user in (other_student, other_lecturer):
        signed(cart.client, user)
        assert cart.client.get(url).status_code == 404
    assert app.test_client().get(url).status_code == 404
    cart.staff.is_active = False
    db.session.commit()
    signed(cart.client, cart.staff)
    assert cart.client.get(url).status_code == 404

    stored, = stored_paths(cart.directory)
    stored.unlink()
    signed(cart.client, cart.student)
    assert cart.client.get(url).status_code == 404


def test_replay_redirects_without_clearing_a_new_cart(ready_cart):
    cart = ready_cart
    fields = checkout_fields(cart.client, cart.lecturer)
    first = cart.client.post(CHECKOUT, data=fields)
    assert first.status_code == 302
    add(cart.client, cart.component)
    replay = cart.client.post(CHECKOUT, data=dict(fields, schematic=(BytesIO(PDF), 'drawing.pdf')))
    assert replay.status_code == 302 and replay.location == first.location
    assert cart.client.get('/student/cart/items').json['count'] == 1
    assert db.session.query(ComponentRequest).count() == 1
    assert db.session.query(NotificationOutbox).count() == 1
    assert db.session.query(InventoryMovement).count() == 1
    assert cart.component.reserved_stock == 2
    assert len(stored_paths(cart.directory)) == 1
