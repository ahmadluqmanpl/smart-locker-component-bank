import hashlib
import secrets
import time
from pathlib import Path
from zoneinfo import ZoneInfo
from collections import defaultdict, deque
from datetime import timedelta, timezone
from flask import (Blueprint, Response, abort, current_app, flash, g, jsonify, redirect,
                   render_template, request, send_file, session, url_for)
from flask_wtf.csrf import CSRFProtect
from werkzeug.exceptions import RequestEntityTooLarge
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.models import *
from app.services.security import valid_email, eligible, roles, load_user
from app.services.notifications import enqueue, verification_secret, reset_secret, display_time
from app.services.workflows import (checkout, decide, assign, reset_assignment, clear_inspection,
                                    initiate_clearance, return_loan, locked, movement, audit, transaction_guard)
from app.services.cart_validation import (CartError, MAX_PURPOSE_LENGTH, MAX_TITLE_LENGTH,
                                          component_id, parse_quantity, update_cart)
from app.services import schematic_storage
from app.services.bays import is_assignable, is_commissioned
from app.services.presence import display as display_presence, fresh
from app.services import maintenance
from app.services import commands
from app.services.csv_tools import FIELDS, parse_csv, export_csv

bp = Blueprint('portal', __name__)


def page(title, **context):
    return render_template('portal.html', title=title, **context)


def number(name, default=0):
    try:
        return int(request.form.get(name, default))
    except (ValueError, TypeError):
        raise ValueError('Enter a valid integer')


class VerificationCooldown(ValueError):
    pass


def issue_verification(user):
    from flask import current_app
    latest = db.session.execute(db.select(VerificationToken).filter_by(user_id=user.id).order_by(VerificationToken.id.desc()).limit(1)).scalar_one_or_none()
    if latest:
        created = latest.created_at.replace(tzinfo=timezone.utc) if latest.created_at.tzinfo is None else latest.created_at
        if (now() - created).total_seconds() < int(current_app.config['VERIFICATION_RESEND_SECONDS']):
            raise VerificationCooldown('Please wait before requesting another verification email')
    token_id = secrets.token_hex(24)
    secret = verification_secret(token_id)
    token = VerificationToken(user_id=user.id, token_hash=hashlib.sha256(secret.encode()).hexdigest(),
        expires_at=now() + timedelta(seconds=int(current_app.config['VERIFICATION_TOKEN_SECONDS'])))
    db.session.add(token)
    payload = {'token_id': token_id, 'role': user.role.value}
    if user.role == Role.STUDENT:
        # Only the student verification flow signs in and opens the RFID enrolment prompt.
        payload['locker'] = current_app.config['ESP32_READER_LOCKER_ID']
    enqueue(f'verify:{token_id}', user.id, 'verification', payload)


def registration_role(email):
    """Pick the self-registration role from the official email domain.

    Students use @student.utem.edu.my; lecturers use @utem.edu.my. Staff accounts
    are never self-registered - an existing staff member creates them in Accounts.
    """
    email = email.strip().lower()
    if email.endswith('@student.utem.edu.my'):
        return Role.STUDENT
    if email.endswith('@utem.edu.my'):
        return Role.LECTURER
    if current_app.config['ENABLE_TEST_LECTURER'] and email == current_app.config['TEST_LECTURER_EMAIL']:
        return Role.LECTURER
    return None


@bp.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        identity = request.form.get('institutional_id', '').strip()
        name = request.form.get('full_name', '').strip()
        password = request.form.get('password', '')
        password_confirm = request.form.get('password_confirm', '')
        consent = request.form.get('consent') == 'yes'
        fields = dict(email=email, institutional_id=identity, full_name=name, consent=consent)
        context = dict(view='register', fields=fields)
        role = registration_role(email)
        if role is None:
            return page('Register', **context, form_error='Use your official UTeM email address: @student.utem.edu.my for students or @utem.edu.my for lecturers. Staff accounts are created by component-bank staff.'), 400
        if not valid_email(role, email, identity) or not name or len(name) > 160 or not identity or len(identity) > 64:
            return page('Register', **context, form_error='Check your official email, name and matric/staff ID.'), 400
        if not 8 <= len(password) <= 256 or not consent:
            return page('Register', **context, form_error='Consent and a password of 8–256 characters are required.'), 400
        if password != password_confirm:
            return page('Register', **context, form_error='The passwords do not match. Retype both passwords.'), 400
        user = User(full_name=name, institutional_id=identity.upper(), email=email, role=role)
        user.set_password(password)
        db.session.add(user)
        try:
            db.session.flush()
            issue_verification(user)
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return page('Register', **context, form_error='Unable to create an account with those details.'), 409
        flash('Account created. Check your email to verify before logging in.')
        return redirect(url_for('portal.login'))
    return page('Register', view='register')


@bp.get('/register/<entry_role>')
def register_role(entry_role):
    """Old role-scoped links share one form; the email address decides the role."""
    return redirect(url_for('portal.register'))


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        user = db.session.execute(db.select(User).filter_by(email=email)).scalar_one_or_none()
        if not user or not user.check_password(request.form.get('password', '')) or not eligible(user):
            return page('Login', view='login', fields={'email': email},
                        form_error='Invalid credentials or account not verified/eligible.'), 400
        session.clear()
        session['user_id'] = user.id
        if user.role == Role.STAFF and not user.rfid_uid:
            # The staff portal shows a prompt to link a staff card.
            session['rfid_prompt'] = True
        return redirect(url_for('portal.home'))
    return page('Login', view='login')


@bp.get('/login/<entry_role>')
def login_role(entry_role):
    """Old role-scoped login links: the account's email decides the role."""
    return redirect(url_for('portal.login'))


@bp.route('/logout', methods=['GET', 'POST'], strict_slashes=False)
def logout():
    """GET asks for confirmation; the session is cleared only by a CSRF-protected POST."""
    if request.method == 'POST':
        session.clear()
        flash('You have been logged out.')
        return redirect(url_for('portal.login'))
    return page('Log out', view='logout')


@bp.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    context = dict(view='forgot')
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        if not valid_email(Role.STAFF, email):
            return page('Forgot password', **context, fields={'email': email},
                        form_error='Enter a valid email address.'), 400
        user = db.session.execute(db.select(User).filter_by(email=email).with_for_update()).scalar_one_or_none()
        if eligible(user):
            token_id = secrets.token_hex(24)
            expiry = now() + timedelta(minutes=30)
            db.session.add(PasswordResetToken(user_id=user.id, token_hash=hashlib.sha256(reset_secret(token_id).encode()).hexdigest(), expires_at=expiry))
            enqueue(f'reset:{token_id}', user.id, 'password_reset', {'token_id': token_id, 'expires_at': expiry.isoformat()})
            db.session.commit()
        flash('If this account is eligible, a password reset email has been queued.')
    return page('Forgot password', **context)


def invalidate_resets(user_id):
    for token in db.session.execute(db.select(PasswordResetToken).filter_by(user_id=user_id, used_at=None).with_for_update()).scalars():
        token.used_at = now()


def new_password():
    password = request.form.get('password', '')
    if not 8 <= len(password) <= 256:
        raise ValueError('Password must contain 8–256 characters')
    return password


def token_is_current(token):
    if not token or token.used_at:
        return False
    expiry = token.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return now() < expiry


def unusable_token(view):
    db.session.rollback()
    return page('Link unavailable', view=view, token_unavailable=True,
                form_error='This link is invalid, expired, or already used.'), 400


@bp.route('/reset-password/<token_id>/<secret>', methods=['GET', 'POST'])
def reset_password(token_id, secret):
    if not secrets.compare_digest(secret.encode(), reset_secret(token_id).encode()):
        return unusable_token('reset')
    token = db.session.execute(db.select(PasswordResetToken).filter_by(
        token_hash=hashlib.sha256(secret.encode()).hexdigest())).scalar_one_or_none()
    if not token:
        return unusable_token('reset')
    if request.method == 'POST':
        # Lock the user first to serialize simultaneous reset/change operations.
        user = locked(User, token.user_id)
        token = locked(PasswordResetToken, token.id)
    else:
        user = db.session.get(User, token.user_id)
    if not token_is_current(token) or not eligible(user):
        return unusable_token('reset')
    context = dict(view='reset')
    if request.method == 'POST':
        try:
            password = new_password()
        except ValueError as exc:
            db.session.rollback()
            return page('Reset password', **context, form_error=str(exc)), 400
        user.set_password(password)
        invalidate_resets(user.id)
        audit(user, 'PASSWORD_RESET', 'user', user.id)
        db.session.commit()
        session.clear()
        flash('Password updated. Log in with your new password.')
        return redirect(url_for('portal.login'))
    return page('Reset password', **context)


@bp.get('/account')
@roles(Role.STUDENT, Role.LECTURER, Role.STAFF)
def account():
    enrollment = None
    if g.user.role == Role.STUDENT:
        from app.services.rfid_enrollment import student_operation
        enrollment, status = student_operation(g.user, 'status')
        if status != 200:
            enrollment = None
    return page('Account', view='account', enrollment=enrollment)


@bp.route('/account/password', methods=['GET', 'POST'])
@roles(Role.STUDENT, Role.LECTURER, Role.STAFF)
def password_change():
    return_url, return_label = url_for('portal.account'), 'Back to Account'
    context = dict(view='password', return_url=return_url, return_label=return_label)
    if request.method == 'POST':
        user = locked(User, g.user.id)
        try:
            if not user.check_password(request.form.get('current_password', '')):
                raise ValueError('Current password is incorrect')
            password = new_password()
        except ValueError as exc:
            db.session.rollback()
            return page('Change password', **context, form_error=str(exc)), 400
        user.set_password(password)
        invalidate_resets(user.id)
        audit(user, 'PASSWORD_CHANGE', 'user', user.id)
        db.session.commit()
        flash('Password changed.')
        return redirect(return_url)
    return page('Change password', **context)


@bp.route('/verify/<token_id>/<secret>', methods=['GET', 'POST'])
def verify(token_id, secret):
    if not secrets.compare_digest(secret.encode(), verification_secret(token_id).encode()):
        return unusable_token('verify')
    token = db.session.execute(db.select(VerificationToken).filter_by(
        token_hash=hashlib.sha256(secret.encode()).hexdigest())).scalar_one_or_none()
    if not token:
        return unusable_token('verify')
    if request.method == 'POST':
        user = locked(User, token.user_id)
        token = locked(VerificationToken, token.id)
    else:
        user = db.session.get(User, token.user_id)
    if not token_is_current(token) or not user or not user.is_active or user.email_verified_at:
        return unusable_token('verify')
    if request.method != 'POST':
        return page('Confirm email verification', view='verify')
    consumed = now()
    db.session.execute(db.update(VerificationToken).where(
        VerificationToken.user_id == token.user_id, VerificationToken.used_at.is_(None)
    ).values(used_at=consumed))
    user.email_verified_at = consumed
    db.session.commit()
    if user.role == Role.STUDENT:
        # Students continue straight to card enrolment: the verification link is
        # single-use and proves mailbox ownership, so a session is safe here.
        session.clear()
        session['user_id'] = user.id
        flash('Email verified. Last step: tap your card at the locker reader.')
        return redirect(url_for('portal.student_rfid', enroll=1))
    flash('Email verified. You may now log in.')
    return redirect(url_for('portal.login'))


@bp.route('/verification/resend', methods=['GET', 'POST'])
def resend():
    context = dict(view='resend')
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        if not valid_email(Role.STAFF, email):
            return page('Resend verification', **context, fields={'email': email},
                        form_error='Enter a valid email address.'), 400
        user = db.session.execute(db.select(User).filter_by(email=email)).scalar_one_or_none()
        if user and user.is_active and not user.email_verified_at:
            try:
                issue_verification(user)
                db.session.commit()
            except VerificationCooldown:
                db.session.rollback()
        flash('If eligible, a verification email has been queued.')
    return page('Resend verification', **context)


@bp.get('/')
def home():
    if not eligible(g.user):
        return redirect(url_for('portal.login'))
    return redirect(url_for('portal.' + {'student': 'catalogue', 'lecturer': 'lecturer', 'staff': 'staff'}[g.user.role.value]))


@bp.get('/catalogue')
@roles(Role.STUDENT)
def catalogue():
    query = db.select(Component).where(Component.is_active.is_(True))
    for key in ('category', 'subcategory'):
        if request.args.get(key):
            query = query.where(getattr(Component, key) == request.args[key])
    if request.args.get('q'):
        term = '%' + request.args['q'][:200] + '%'
        query = query.where(or_(Component.name.ilike(term), Component.specification.ilike(term)))
    if request.args.get('available'):
        query = query.where(Component.physical_stock > Component.reserved_stock)
    pagination = db.paginate(query.order_by(Component.category, Component.subcategory, Component.id), per_page=25, max_per_page=25, error_out=False)
    filters = {key: request.args[key][:200] for key in ('q', 'category', 'subcategory', 'available') if request.args.get(key)}
    if pagination.page > max(1, pagination.pages):
        return redirect(url_for('portal.catalogue', **filters, page=max(1, pagination.pages)))
    session['catalogue_context'] = dict(filters, **({'page': pagination.page} if pagination.page > 1 else {}))
    categories = db.session.execute(db.select(Component.category).distinct().order_by(Component.category)).scalars().all()
    subcategories = db.session.execute(db.select(Component.subcategory).distinct().order_by(Component.subcategory)).scalars().all()
    ready_pickups = db.session.execute(
        db.select(ComponentRequest, Locker.code)
        .join(LockerAssignment, LockerAssignment.request_id == ComponentRequest.id)
        .join(Locker, Locker.id == LockerAssignment.locker_id)
        .where(ComponentRequest.student_id == g.user.id,
               ComponentRequest.status == RequestStatus.READY_FOR_COLLECTION,
               LockerAssignment.released_at.is_(None))).all()
    return page('Component catalogue', view='catalogue', pagination=pagination, pagination_filters=filters,
                categories=categories, subcategories=subcategories, ready_pickups=ready_pickups)


@bp.route('/student/cart', methods=['GET', 'POST'])
@roles(Role.STUDENT)
def cart():
    if request.method == 'POST':
        items = dict(session.get('cart', {}))
        try:
            identity = component_id(request.form.get('component_id'))
            quantity = parse_quantity(request.form.get('quantity'), form=True)
            update_cart(items, identity, quantity, lambda key: db.session.get(Component, key),
                        add=request.form.get('action') == 'add')
        except CartError as exc:
            return cart_page(checkout_error=str(exc)), 400
        session['cart'] = items
        return redirect(url_for('portal.cart'))
    return cart_page()


def cart_page(*, checkout_values=None, checkout_error=None, schematic_error=None):
    if 'checkout_token' not in session:
        session['checkout_token'] = secrets.token_hex(32)
    components = cart_data()['items']
    lecturers = [user for user in db.session.execute(db.select(User).filter_by(role=Role.LECTURER).order_by(User.full_name)).scalars() if eligible(user)]
    return page('Request cart', view='cart', components=components, lecturers=lecturers,
                checkout_token=session['checkout_token'], checkout_values=checkout_values or {},
                checkout_error=checkout_error, schematic_error=schematic_error,
                browse_url=url_for('portal.catalogue', **session.get('catalogue_context', {})))


def cart_data():
    items = []
    for key, quantity in session.get('cart', {}).items():
        component = db.session.get(Component, int(key))
        available = component.available_stock if component and component.is_active else 0
        warning = ''
        if not component:
            warning = 'No longer in the catalogue. Remove this item.'
        elif not component.is_active:
            warning = 'No longer offered. Remove this item.'
        elif not available:
            warning = 'Out of stock. Remove this item.'
        elif quantity > available:
            warning = 'Not enough stock. Reduce the quantity or remove this item.'
        items.append(dict(id=int(key), name=component.name if component else f'Component #{key}',
                          specification=component.specification if component else '', quantity=quantity,
                          available=available, warning=warning,
                          borrow_only=bool(component and component.item_type == ItemType.BORROW_ONLY)))
    return dict(items=items, count=sum(item['quantity'] for item in items))


@bp.get('/student/cart/items')
@roles(Role.STUDENT)
def cart_items():
    return jsonify(cart_data())


@bp.route('/student/cart/items/<int:identity>', methods=['POST', 'PATCH', 'DELETE'])
@roles(Role.STUDENT)
def cart_item(identity):
    items = dict(session.get('cart', {}))
    try:
        identity = component_id(identity)
        payload = None if request.method == 'DELETE' else request.get_json(silent=True)
        quantity = 0 if request.method == 'DELETE' else parse_quantity(
            payload.get('quantity') if isinstance(payload, dict) else None)
        update_cart(items, identity, quantity, lambda key: db.session.get(Component, key),
                    add=request.method == 'POST')
    except CartError as exc:
        error = {'error': str(exc)}
        if exc.available is not None:
            error['available'] = exc.available
        return jsonify(error), 400
    session['cart'] = items
    return jsonify(cart_data())


def checkout_redirect(order_id, token):
    if token == session.get('checkout_token'):
        session.pop('cart', None)
        session.pop('checkout_token', None)
    return redirect(url_for('portal.detail', identity=order_id))


@bp.post('/student/checkout')
@roles(Role.STUDENT)
def submit():
    title = request.form.get('project_title', '')
    purpose = request.form.get('purpose', '')
    lecturer = request.form.get('lecturer_id', '')
    token = request.form.get('checkout_token', '')
    values = dict(title=title if len(title) <= MAX_TITLE_LENGTH and '\x00' not in title else '',
                  purpose=purpose if len(purpose) <= MAX_PURPOSE_LENGTH and '\x00' not in purpose else '',
                  lecturer_id=lecturer if len(lecturer) <= 10 else '')
    if len(token) != 64 or any(char not in '0123456789abcdef' for char in token):
        return cart_page(checkout_values=values, checkout_error='Refresh the cart before submitting.'), 400
    if not g.user.rfid_uid:
        return cart_page(checkout_values=values,
                         checkout_error='Register your RFID card before submitting a request.'), 400

    try:
        # Check before reading the upload, then recheck under the transaction lock.
        # A replay may arrive after the browser has moved on to a different cart.
        def submitted_id():
            return db.session.scalar(db.select(ComponentRequest.id).filter_by(student_id=g.user.id, checkout_token=token))

        order_id = submitted_id()
        if order_id is not None:
            return checkout_redirect(order_id, token)
        if token != session.get('checkout_token'):
            raise CartError('Refresh the cart before submitting.')
        try:
            reviewer_id = component_id(lecturer)
        except CartError:
            raise CartError('Choose a verified eligible lecturer.') from None
        uploads = request.files.getlist('schematic')
        if len(uploads) > 1:
            raise schematic_storage.SchematicError('Choose one schematic file.')
        schematic = schematic_storage.validate(uploads[0] if uploads else None)
        transaction_guard()
        order_id = submitted_id()
        if order_id is not None:
            return checkout_redirect(order_id, token)
        order = checkout(g.user, session.get('cart', {}), reviewer_id, title, purpose, checkout_token=token)
        order_id = order.id
        with schematic_storage.persist(schematic) as key:
            order.schematic_storage_key = key
            order.schematic_original_filename = schematic.original_filename
            order.schematic_mime_type = schematic.mime_type
            order.schematic_size_bytes = len(schematic.content)
            order.schematic_uploaded_at = now()
            db.session.commit()
    except schematic_storage.SchematicError as exc:
        db.session.rollback()
        return cart_page(checkout_values=values, schematic_error=str(exc)), 400
    except CartError as exc:
        db.session.rollback()
        return cart_page(checkout_values=values, checkout_error=str(exc)), 400
    except Exception:
        db.session.rollback()
        current_app.logger.error('Checkout transaction failed.')
        return cart_page(checkout_values=values, checkout_error='Unable to submit the request. Please try again.'), 503
    return checkout_redirect(order_id, token)


@bp.get('/student/rfid')
@roles(Role.STUDENT)
def student_rfid():
    from app.services.rfid_enrollment import student_operation
    enrollment, status = student_operation(g.user, 'status')
    if status != 200:
        abort(status)
    response = Response(page('RFID Card', view='student_rfid', enrollment=enrollment,
                             enroll=request.args.get('enroll') == '1'))
    response.cache_control.no_store = True
    return response


def student_rfid_response(operation, session_id=None):
    from app.services.rfid_enrollment import student_operation
    data, status = student_operation(g.user, operation, session_id)
    response = jsonify(data)
    response.cache_control.no_store = True
    return response, status


@bp.post('/student/rfid/status')
@bp.post('/staff/rfid/status')
@roles(Role.STUDENT, Role.STAFF)
def student_rfid_status():
    return student_rfid_response('status')


@bp.post('/student/rfid/start')
@bp.post('/staff/rfid/start')
@roles(Role.STUDENT, Role.STAFF)
def student_rfid_start():
    return student_rfid_response('start')


@bp.post('/student/rfid/cancel')
@bp.post('/staff/rfid/cancel')
@roles(Role.STUDENT, Role.STAFF)
def student_rfid_cancel():
    data = request.get_json(silent=True)
    session_id = data.get('session_id') if isinstance(data, dict) else None
    if type(session_id) is not int or session_id < 1:
        return jsonify(message='A valid registration session is required.'), 400
    return student_rfid_response('cancel', session_id)


@bp.get('/student/requests')
@roles(Role.STUDENT)
def student_requests():
    rows = db.session.execute(db.select(ComponentRequest, User.full_name)
        .join(User, ComponentRequest.lecturer_id == User.id)
        .where(ComponentRequest.student_id == g.user.id).order_by(ComponentRequest.id.desc())).all()
    locker_codes = dict(db.session.execute(
        db.select(LockerAssignment.request_id, Locker.code)
        .join(Locker, Locker.id == LockerAssignment.locker_id)
        .where(LockerAssignment.released_at.is_(None),
               LockerAssignment.request_id.in_([order.id for order, _ in rows]))).all())
    return page('My requests', view='requests', rows=rows, counterpart='Lecturer', locker_codes=locker_codes)


def request_list_navigation(order):
    if g.user.role == Role.STUDENT:
        return url_for('portal.student_requests'), 'My requests'
    if g.user.role == Role.LECTURER:
        if request.args.get('pending') == '1':
            return url_for('portal.lecturer', pending=1), 'Back to requests'
        return url_for('portal.lecturer'), 'Back to requests'
    if order.status == RequestStatus.EXPIRED_UNCLAIMED or request.args.get('source') == 'lockers':
        return url_for('portal.staff', tab='lockers'), 'Lockers'
    return url_for('portal.staff', tab='packing'), 'Packing queue'


def owned_order(identity):
    order = db.session.get(ComponentRequest, identity)
    if not order or (g.user.role == Role.STUDENT and order.student_id != g.user.id) or (g.user.role == Role.LECTURER and order.lecturer_id != g.user.id):
        abort(404)
    return order


@bp.get('/requests/<int:identity>')
@roles(Role.STUDENT, Role.LECTURER, Role.STAFF)
def detail(identity):
    order = owned_order(identity)
    history = db.session.execute(request_history(identity).order_by(AuditEvent.id)).scalars().all()
    assignment = db.session.execute(db.select(LockerAssignment).filter_by(request_id=identity, released_at=None)).scalar_one_or_none()
    locker = db.session.get(Locker, assignment.locker_id) if assignment else None
    expiry = order.expires_at
    if expiry and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    remaining_minutes = max(0, -((now() - expiry) // timedelta(minutes=1))) if expiry else 0
    live = dict(order=order, locker=locker, history=history, expiry=expiry, remaining_minutes=remaining_minutes,
                live_version=request_live_version(order, history[-1].id if history else None))
    if request.args.get('fragment') == 'status':
        return render_template('pages/request-live.html', **live)
    back_url, back_label = request_list_navigation(order)
    return page(order.public_reference, view='detail', back_url=back_url, back_label=back_label,
                student=db.session.get(User, order.student_id), lecturer=db.session.get(User, order.lecturer_id), **live)


def request_history(identity):
    return db.select(AuditEvent).filter_by(entity_type='request', entity_reference=str(identity))


def request_live_version(order, audit_id):
    return ':'.join(str(value) for value in (order.status.value, audit_id or 0, order.decided_at,
        order.loading_at, order.ready_at, order.expires_at, order.collected_at))


@bp.get('/requests/<int:request_id>/schematic')
def request_schematic(request_id):
    user = g.user
    if not eligible(user):
        abort(404)
    order = db.session.get(ComponentRequest, request_id)
    if not order or not (
        user.role == Role.STAFF
        or (user.role == Role.STUDENT and order.student_id == user.id)
        or (user.role == Role.LECTURER and order.lecturer_id == user.id)
    ):
        abort(404)
    if not order.schematic_storage_key:
        abort(404)
    try:
        path = schematic_storage.stored_path(order.schematic_storage_key, order.schematic_mime_type)
        if path is None:
            abort(404)
        response = send_file(path, mimetype=order.schematic_mime_type,
                             download_name=order.schematic_original_filename,
                             as_attachment=request.args.get('download') == '1', etag=False)
    except OSError:
        abort(404)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Content-Security-Policy'] = "default-src 'none'; frame-ancestors 'none'"
    return response


@bp.get('/requests/<int:identity>/status')
@roles(Role.STUDENT, Role.LECTURER, Role.STAFF)
def status(identity):
    order = owned_order(identity)
    data = dict(status=order.status.value, ready_at=display_time(order.ready_at), expires_at=display_time(order.expires_at))
    if request.args.get('live') == '1':
        audit_id = db.session.scalar(request_history(identity).with_only_columns(db.func.max(AuditEvent.id)))
        data['version'] = request_live_version(order, audit_id)
    return jsonify(data)


@bp.get('/requests/<int:identity>/receipt')
@roles(Role.STUDENT, Role.STAFF)
def receipt(identity):
    order = owned_order(identity)
    if order.status != RequestStatus.COLLECTED:
        abort(404)
    from app.services.hardware import receipt as receipt_reference
    return page('Digital receipt ' + order.public_reference, view='receipt', order=order,
                receipt_reference=receipt_reference(order))


@bp.get('/lecturer')
@roles(Role.LECTURER)
def lecturer():
    query = db.select(ComponentRequest, User.full_name, User.institutional_id).join(User, ComponentRequest.student_id == User.id)
    query = query.where(ComponentRequest.lecturer_id == g.user.id)
    pending_only = request.args.get('pending') == '1'
    if pending_only:
        query = query.where(ComponentRequest.status == RequestStatus.PENDING_APPROVAL)
    rows = db.session.execute(query.order_by(ComponentRequest.id.desc())).all()
    return page('Pending approvals' if pending_only else 'Assigned requests', view='requests',
                rows=rows, counterpart='Student', pending_only=pending_only)


def pending_approval_count():
    return db.session.scalar(db.select(db.func.count()).select_from(ComponentRequest).filter_by(
        lecturer_id=g.user.id, status=RequestStatus.PENDING_APPROVAL))


@bp.get('/lecturer/pending-count')
@roles(Role.LECTURER)
def lecturer_pending_count():
    return jsonify(count=pending_approval_count())


@bp.post('/lecturer/requests/<int:identity>/<decision>')
@roles(Role.LECTURER)
def decision(identity, decision):
    if decision not in ('approve', 'reject'):
        abort(404)
    decide(g.user, identity, decision == 'approve', request.form.get('reason', '')[:2000])
    db.session.commit()
    context = {'pending': 1} if request.args.get('pending') == '1' else {}
    return redirect(url_for('portal.detail', identity=identity, **context))


LOCKER_STATE_LABELS = {
    LockerState.AVAILABLE: 'Available',
    LockerState.RESERVED_FOR_LOADING: 'Reserved for loading',
    LockerState.OCCUPIED: 'Occupied',
    LockerState.OCCUPIED_EXPIRED: 'Expired — recovery needed',
}
DOOR_STATE_LABELS = {
    DoorState.OPEN: 'Door open',
    DoorState.CLOSED: 'Door closed',
    DoorState.UNKNOWN: 'Door status unknown',
}


def live_lockers(lockers):
    from flask import current_app
    clock = now()
    presence = db.session.get(DevicePresence, current_app.config['ESP32_DEVICE_ID'])
    device = display_presence(presence, clock)
    command = db.session.get(LockerFaultClearance, presence.device_id) if presence else None
    active = maintenance.active_bays()
    live_sessions = {}
    for row in db.session.execute(db.select(AccessSession).where(
            AccessSession.state.in_((AccessState.AUTHORIZED, AccessState.OPENED)))).scalars():
        deadline = row.authorization_deadline
        deadline = deadline.replace(tzinfo=timezone.utc) if deadline.tzinfo is None else deadline
        live_sessions[row.locker_id] = '{} · {} · {}s left'.format(
            row.purpose.value, row.state.value.lower(), max(0, int((deadline - clock).total_seconds())))
    reservations = dict(db.session.execute(db.select(LockerAssignment.locker_id, LockerAssignment.id)
        .where(LockerAssignment.released_at.is_(None))).all())
    cards = []
    for locker in lockers:
        commissioned = is_commissioned(locker)
        observed = locker.observed_door_state if device['online'] and fresh(locker.observed_at, clock) else None
        reset_id = reservations.get(locker.id) if (locker.state == LockerState.RESERVED_FOR_LOADING
            and locker.door_state == DoorState.CLOSED and observed != DoorState.OPEN) else None
        door = locker.door_state if commissioned else DoorState.UNKNOWN
        cards.append(dict(code=locker.code, state=locker.state.value, door=door.value, commissioned=commissioned,
            state_label=LOCKER_STATE_LABELS[locker.state] if commissioned or locker.state != LockerState.AVAILABLE else 'Not commissioned',
            door_label=DOOR_STATE_LABELS[door],
            lock_label={DoorState.CLOSED: 'Locked', DoorState.OPEN: 'Unlocked'}.get(observed if commissioned else None, 'Unknown'),
            inspection_fault=locker.inspection_fault, weight_warning=locker.weight_warning,
            session_label=live_sessions.get(locker.id, 'No active session'),
            reset_url=url_for('portal.reset_bay', identity=reset_id, tab='lockers') if reset_id else None,
            clear_url=url_for('portal.clear_bay_fault', identity=locker.id)
                if (locker.inspection_fault and device['fault'] is False and device['halted'] is False
                    and locker.id not in active and maintenance.recently_locked(presence, locker, clock)) else None,
            controller_clear_url=url_for('portal.request_controller_clearance', identity=locker.id)
                if maintenance.can_queue(presence, locker, command, active, clock) else None,
            controller_clear_pending=bool(maintenance.current(command, clock) and command.locker_id == locker.id),
            weight_check_enabled=locker.weight_check_enabled,
            weight_check_label='ON' if locker.weight_check_enabled else 'OFF',
            weight_check_url=url_for('portal.weight_check', identity=locker.id),
            open_url=url_for('portal.open_bay', identity=locker.id),
            tare_url=url_for('portal.weight_tare', identity=locker.id),
            calibrate_url=url_for('portal.weight_calibrate', identity=locker.id),
            cal_factor=locker.cal_factor,
            command_pending=(presence is not None and commands.outstanding(presence.device_id, clock) is not None),
            command_ready=(commissioned and device['online'] and device['fault'] is False
                           and device['halted'] is False and locker.id not in active
                           and maintenance.recently_locked(presence, locker, clock))))
    return dict(device=device, lockers=cards)


def inventory_context():
    context = {}
    if q := request.args.get('q', '')[:200]:
        context['q'] = q
    if request.args.get('low') == '1':
        context['low'] = '1'
    if (inventory_page := request.args.get('page', '')).isascii() and inventory_page.isdecimal() and len(inventory_page) <= 9:
        if int(inventory_page) > 0:
            context['page'] = int(inventory_page)
    return context


def inventory_url(context):
    return url_for('portal.staff', tab='inventory', **context)


@bp.get('/staff')
@roles(Role.STAFF)
def staff():
    tab = request.args.get('tab', 'packing')
    if tab not in ('packing', 'lockers', 'inventory', 'loans'):
        abort(404)
    low_stock = (Component.is_active.is_(True), Component.physical_stock - Component.reserved_stock <= Component.low_stock_threshold)
    inventory = inventory_context()
    pagination = None
    if tab == 'inventory':
        query = db.select(Component)
        if inventory.get('low'):
            query = query.where(*low_stock)
        if inventory.get('q'):
            term = '%' + inventory['q'] + '%'
            query = query.where(or_(Component.name.ilike(term), Component.specification.ilike(term), Component.sku.ilike(term)))
        pagination = db.paginate(query.order_by(Component.id), page=inventory.get('page', 1), per_page=25, error_out=False)
    lockers = db.session.scalars(db.select(Locker).order_by(Locker.code)).all()
    outstanding = Loan.returned_quantity < Loan.issued_quantity
    return page('Staff operations', view='staff', tab=tab, pagination=pagination, inventory=inventory,
         pagination_filters=dict(inventory, tab=tab),
        low_count=db.session.scalar(db.select(db.func.count(Component.id)).where(*low_stock)),
        packing=db.session.execute(db.select(ComponentRequest, LockerAssignment, Locker)
            .outerjoin(LockerAssignment, (LockerAssignment.request_id == ComponentRequest.id) & LockerAssignment.released_at.is_(None))
            .outerjoin(Locker, Locker.id == LockerAssignment.locker_id)
            .where(ComponentRequest.status.in_((RequestStatus.APPROVED_PENDING_PACKING,
                                                RequestStatus.LOADING_IN_PROGRESS)))
            .order_by(ComponentRequest.id)).all() if tab == 'packing' else [],
        recoveries=db.session.execute(db.select(ComponentRequest, LockerAssignment, Locker)
            .join(LockerAssignment, LockerAssignment.request_id == ComponentRequest.id)
            .join(Locker, Locker.id == LockerAssignment.locker_id)
            .where(ComponentRequest.status == RequestStatus.EXPIRED_UNCLAIMED, LockerAssignment.released_at.is_(None))
            .order_by(Locker.code)).all() if tab == 'lockers' else [],
        **live_lockers(lockers),
        available_lockers=[locker for locker in lockers if is_assignable(locker)],
        commissioned_codes={locker.code for locker in lockers if is_commissioned(locker)},
        loan_count=db.session.scalar(db.select(db.func.count(Loan.id)).where(outstanding)),
        loans=db.session.execute(db.select(Loan, User, RequestItem, ComponentRequest)
            .join(User, User.id == Loan.student_id)
            .join(RequestItem, RequestItem.id == Loan.request_item_id)
            .join(ComponentRequest, ComponentRequest.id == RequestItem.request_id)
            .where(outstanding).order_by(Loan.id)).all() if tab == 'loans' else [])


@bp.get('/staff/lockers/status')
@roles(Role.STAFF)
def locker_status():
    response = jsonify(live_lockers(db.session.scalars(db.select(Locker).order_by(Locker.code))))
    response.cache_control.no_store = True
    return response


@bp.post('/staff/locker-assignments/<int:identity>/reset')
@roles(Role.STAFF)
def reset_bay(identity):
    tab = 'lockers' if request.args.get('tab') == 'lockers' else 'packing'
    code = reset_assignment(g.user, identity)
    db.session.commit()
    flash(f'Bay {code} unassigned. The request is ready to reassign and its stock remains reserved.')
    return redirect(url_for('portal.staff', tab=tab))


@bp.post('/staff/lockers/<int:identity>/clear-fault')
@roles(Role.STAFF)
def clear_bay_fault(identity):
    clear_inspection(g.user, identity)
    db.session.commit()
    flash('Server inspection fault cleared. This action does not reset the ESP32 journal.')
    return redirect(url_for('portal.staff', tab='lockers'))


@bp.post('/staff/lockers/<int:identity>/request-controller-clearance')
@roles(Role.STAFF)
def request_controller_clearance(identity):
    from flask import current_app
    locker = locked(Locker, identity)
    if locker is None:
        abort(404)
    maintenance.queue(g.user, current_app.config['ESP32_DEVICE_ID'], locker, now())
    db.session.commit()
    flash(f'Controller clearance requested for {locker.code}. Wait for a clean report; if it stays faulted, reconcile the controller before trying again.')
    return redirect(url_for('portal.staff', tab='lockers'))


@bp.post('/staff/lockers/<int:identity>/open')
@roles(Role.STAFF)
def open_bay(identity):
    from flask import current_app
    locker = locked(Locker, identity)
    if locker is None:
        abort(404)
    try:
        commands.queue_open(g.user, current_app.config['ESP32_DEVICE_ID'], locker, now())
        db.session.commit()
        flash(f'Open command queued for {locker.code}. The controller unlocks within one heartbeat.')
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc))
    return redirect(url_for('portal.staff', tab='lockers'))


@bp.post('/staff/lockers/<int:identity>/tare')
@roles(Role.STAFF)
def weight_tare(identity):
    from flask import current_app
    locker = locked(Locker, identity)
    if locker is None:
        abort(404)
    try:
        commands.queue_tare(g.user, current_app.config['ESP32_DEVICE_ID'], locker, now())
        db.session.commit()
        flash(f'Tare queued for {locker.code}. Keep the platform empty until the controller confirms.')
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc))
    return redirect(url_for('portal.staff', tab='lockers'))


@bp.post('/staff/lockers/<int:identity>/calibrate')
@roles(Role.STAFF)
def weight_calibrate(identity):
    from flask import current_app
    locker = locked(Locker, identity)
    if locker is None:
        abort(404)
    try:
        grams = float(request.form.get('grams', ''))
    except (TypeError, ValueError):
        raise ValueError('Enter the known mass in grams.')
    try:
        commands.queue_calibrate(g.user, current_app.config['ESP32_DEVICE_ID'], locker, now(), grams)
        db.session.commit()
        flash(f'Calibration queued for {locker.code} with {grams:g} g. Keep the mass on the platform.')
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc))
    return redirect(url_for('portal.staff', tab='lockers'))


@bp.post('/staff/lockers/<int:identity>/weight-check')
@roles(Role.STAFF)
def weight_check(identity):
    locker = locked(Locker, identity)
    if locker is None:
        abort(404)
    locker.weight_check_enabled = not locker.weight_check_enabled
    audit(g.user, 'WEIGHT_CHECK_TOGGLED', 'locker', locker.code, enabled=locker.weight_check_enabled)
    db.session.commit()
    flash(f'Weight check for {locker.code} is now {("on" if locker.weight_check_enabled else "off")}. '
          'The controller applies it on its next heartbeat.')
    return redirect(url_for('portal.staff', tab='lockers'))


@bp.post('/staff/requests/<int:identity>/assign')
@roles(Role.STAFF)
def assign_route(identity):
    assignment = assign(g.user, identity, number('locker_id'))
    code = db.session.get(Locker, assignment.locker_id).code
    assigned_to_me = assignment.assigned_staff_id == g.user.id
    db.session.commit()
    if assigned_to_me:
        flash(f'Locker {code} assigned to you. Tap your staff RFID card at the locker to start loading.')
    else:
        flash(f'Locker {code} is already assigned. The assigned staff member must tap their RFID card to start loading.')
    return redirect(url_for('portal.staff'))


@bp.post('/staff/requests/<int:identity>/clearance')
@roles(Role.STAFF)
def clearance(identity):
    initiate_clearance(g.user, identity)
    active_assignment = db.session.scalar(db.select(LockerAssignment.id)
        .where(LockerAssignment.request_id == identity, LockerAssignment.released_at.is_(None)))
    db.session.commit()
    if active_assignment is None:
        flash('Recovery complete. The locker is available and stock reservations were released.')
    else:
        flash('Recovery started. Scan your staff card at the locker, remove the contents, and close the door. Then confirm contents recovered here.')
    return redirect(url_for('portal.staff', tab='lockers'))


@bp.post('/staff/loans/<int:identity>/return')
@roles(Role.STAFF)
def loan_return(identity):
    quantity = number('quantity')
    return_loan(g.user, identity, quantity, request.form.get('note', '')[:2000])
    remaining = db.session.get(Loan, identity).outstanding_quantity
    db.session.commit()
    if remaining:
        flash(f'Partial return recorded for loan {identity}: {quantity} returned, {remaining} still outstanding.')
    else:
        flash(f'Full return recorded for loan {identity}. No items remain outstanding.')
    return redirect(url_for('portal.staff', tab='loans'))


@bp.route('/staff/components/new', methods=['GET', 'POST'])
@bp.route('/staff/components/<int:identity>/edit', methods=['GET', 'POST'])
@roles(Role.STAFF)
def component_edit(identity=None):
    component = locked(Component, identity) if identity else None
    if identity and not component:
        abort(404)
    if request.method == 'POST':
        values = {key: request.form.get(key, '').strip() for key in FIELDS}
        values['is_active'] = 'true' if request.form.get('is_active') else 'false'
        import csv, io
        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow(values)
        values = parse_csv(stream.getvalue())[0]
        stock = values.pop('physical_stock')
        if not component:
            component = Component(**values, physical_stock=0, reserved_stock=0)
            db.session.add(component)
            db.session.flush()
        else:
            for key, value in values.items():
                setattr(component, key, value)
        movement(component, g.user, stock - component.physical_stock, 0, 'STAFF_EDIT')
        audit(g.user, 'COMPONENT_EDIT', 'component', component.id, fields=list(values))
        db.session.commit()
        return redirect(inventory_url(inventory_context()))
    return page('Edit component' if component else 'Add component', view='component', component=component, fields=FIELDS,
                back_to_inventory=inventory_url(inventory_context()))


@bp.post('/staff/components/<int:identity>/adjust')
@roles(Role.STAFF)
def adjust(identity):
    component = locked(Component, identity)
    if not component:
        abort(404)
    reason = request.form.get('reason', '').strip()
    if not reason:
        raise ValueError('Adjustment reason is required')
    delta = number('delta')
    movement(component, g.user, delta, 0, 'STAFF_ADJUSTMENT')
    audit(g.user, 'STOCK_ADJUSTMENT', 'component', identity, delta=delta, reason=reason[:500])
    db.session.commit()
    return redirect(inventory_url(inventory_context()))


@bp.route('/staff/import', methods=['GET', 'POST'])
@roles(Role.STAFF)
def csv_import():
    rows = None
    existing_skus = set()
    if request.method == 'POST':
        text = request.form.get('csv', '')
        rows = parse_csv(text)
        for row in rows:
            existing = db.session.execute(db.select(Component).filter_by(sku=row['sku'])).scalar_one_or_none()
            if existing:
                existing_skus.add(row['sku'])
                if row['physical_stock'] < existing.reserved_stock:
                    raise ValueError('CSV stock cannot fall below existing reservations: ' + row['sku'])
        if request.form.get('action') == 'apply':
            digest = hashlib.sha256(text.encode()).hexdigest()
            if not secrets.compare_digest(session.get('import_digest', ''), digest):
                raise ValueError('Preview this exact CSV before applying')
            for values in sorted(rows, key=lambda row: row['sku']):
                values = dict(values)
                component = db.session.execute(db.select(Component).filter_by(sku=values['sku']).with_for_update()).scalar_one_or_none()
                stock = values.pop('physical_stock')
                if not component:
                    component = Component(**values, physical_stock=0, reserved_stock=0)
                    db.session.add(component)
                    db.session.flush()
                else:
                    for key, value in values.items():
                        setattr(component, key, value)
                movement(component, g.user, stock - component.physical_stock, 0, 'CSV_IMPORT')
                audit(g.user, 'CSV_IMPORT', 'component', component.id)
            db.session.commit()
            session.pop('import_digest', None)
            flash('Import applied atomically.')
            return redirect(inventory_url(inventory_context()))
        session['import_digest'] = hashlib.sha256(text.encode()).hexdigest()
    return page('CSV import preview', view='import', rows=rows, fields=FIELDS, existing_skus=existing_skus,
                back_to_inventory=inventory_url(inventory_context()))


@bp.get('/staff/export/<kind>.csv')
@roles(Role.STAFF)
def csv_export(kind):
    if kind == 'inventory':
        headers = FIELDS
        rows = [[str(getattr(c, key).value if isinstance(getattr(c, key), ItemType) else getattr(c, key)).lower() if key == 'is_active' else getattr(c, key).value if key == 'item_type' else getattr(c, key) for key in FIELDS] for c in db.session.execute(db.select(Component).order_by(Component.id)).scalars()]
    elif kind == 'transactions':
        headers = ['id', 'component_id', 'physical_delta', 'reserved_delta', 'reason', 'created_at']
        rows = [[getattr(m, key) for key in headers] for m in db.session.execute(db.select(InventoryMovement).order_by(InventoryMovement.id)).scalars()]
    else:
        abort(404)
    return Response(export_csv(headers, rows), mimetype='text/csv', headers={'Content-Disposition': f'attachment; filename="{kind}.csv"'})


@bp.route('/staff/accounts', methods=['GET', 'POST'])
@roles(Role.STAFF)
def accounts():
    q = (request.form if request.method == 'POST' else request.args).get('q', '').strip()[:200]
    if request.method == 'POST':
        identity = number('user_id')
        user = locked(User, identity) if identity else None
        if identity and not user:
            abort(404)
        if not user:
            email = request.form.get('email', '').strip().lower()
            password = request.form.get('password', '')
            name, institution = request.form.get('full_name', '').strip(), request.form.get('institutional_id', '').strip()
            if not valid_email(Role.STAFF, email) or not 8 <= len(password) <= 256 or not name or len(name) > 160 or not institution or len(institution) > 64:
                raise ValueError('Valid staff identity, email and 8–256 character password required')
            user = User(full_name=name, institutional_id=institution.upper(), email=email, role=Role.STAFF, email_verified_at=now())
            user.set_password(password)
            db.session.add(user)
            db.session.flush()
        if user.id == g.user.id and not request.form.get('is_active'):
            raise ValueError('You cannot deactivate your own account')
        user.is_active = bool(request.form.get('is_active'))
        audit(g.user, 'ACCOUNT_UPDATE', 'user', user.id, active=user.is_active, rfid_bound=bool(user.rfid_uid))
        saved_role, saved_name = user.role.value, user.full_name
        db.session.commit()
        flash(f'Account saved for {saved_name}.')
        return redirect(url_for('portal.accounts', role=saved_role, **({'q': q} if q else {})))
    role = request.args.get('role', 'student')
    if role not in {r.value for r in Role}:
        abort(404)
    counts = dict(db.session.execute(db.select(User.role, db.func.count()).group_by(User.role)).all())
    users = db.session.scalars(db.select(User).filter_by(role=Role(role)).order_by(User.full_name, User.id)).all()
    matching_ids = {user.id for user in users
                    if q.lower() in f'{user.full_name} {user.email} {user.institutional_id}'.lower()}
    return page('Account management', view='accounts', role=role, users=users, matching_ids=matching_ids,
                counts={r.value: count for r, count in counts.items()}, account_query=q)


@bp.post('/staff/accounts/<int:user_id>/rfid')
@roles(Role.STAFF)
def account_rfid(user_id):
    """Remove an account's card. Linking/replacing is tap-only (account_rfid_start)."""
    user = locked(User, user_id)
    if user is None:
        abort(404)
    if user.role not in (Role.STUDENT, Role.STAFF):
        raise ValueError('RFID cards can only be managed for students and staff.')
    if request.form.get('action') != 'remove':
        raise ValueError('Link or replace a card by tap at the reader.')
    if not user.rfid_uid:
        abort(409, description='The card registration has changed. Refresh Accounts and try again.')
    user.rfid_uid = None
    audit(g.user, 'ACCOUNT_RFID_REMOVE', 'user', user.id)
    role, name = user.role.value, user.full_name
    q = request.form.get('q', '').strip()[:200]
    db.session.commit()
    flash(f'RFID card removed for {name}.')
    return redirect(url_for('portal.accounts', role=role, **({'q': q} if q else {})))


def account_rfid_response(user_id, operation, session_id=None):
    from app.services.rfid_enrollment import staff_operation
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    data, status = staff_operation(g.user, user, operation, session_id)
    response = jsonify(data)
    response.cache_control.no_store = True
    return response, status


@bp.post('/staff/accounts/<int:user_id>/rfid/start')
@roles(Role.STAFF)
def account_rfid_start(user_id):
    return account_rfid_response(user_id, 'start')


@bp.post('/staff/accounts/<int:user_id>/rfid/status')
@roles(Role.STAFF)
def account_rfid_status(user_id):
    return account_rfid_response(user_id, 'status')


@bp.post('/staff/accounts/<int:user_id>/rfid/cancel')
@roles(Role.STAFF)
def account_rfid_cancel(user_id):
    data = request.get_json(silent=True)
    session_id = data.get('session_id') if isinstance(data, dict) else None
    if type(session_id) is not int or session_id < 1:
        return jsonify(message='A valid registration session is required.'), 400
    return account_rfid_response(user_id, 'cancel', session_id)


@bp.post('/staff/rfid/dismiss')
@roles(Role.STAFF)
def staff_rfid_dismiss():
    session.pop('rfid_prompt', None)
    return redirect(url_for('portal.home'))


def init_portal(app):
    @app.context_processor
    def shell_context():
        image_dir = Path(app.static_folder) / 'img'
        logos = {key: 'img/' + filename for key, filename in (
            ('ftkek', 'ftkek-logo.png'), ('utem', 'utem-logo-clean.png'))
            if (image_dir / filename).is_file()}
        pending = packing = 0
        rfid_prompt = False
        if eligible(g.get('user')):
            if g.user.role == Role.LECTURER:
                pending = pending_approval_count()
            elif g.user.role == Role.STAFF:
                packing = db.session.scalar(db.select(db.func.count()).select_from(ComponentRequest).filter(
                    ComponentRequest.status.in_((RequestStatus.APPROVED_PENDING_PACKING,
                                                 RequestStatus.LOADING_IN_PROGRESS))))
                # Shown after a staff login when the account has no card linked yet.
                rfid_prompt = not g.user.rfid_uid and bool(session.get('rfid_prompt'))
        return dict(logos=logos, pending_count=pending, packing_count=packing, rfid_prompt=rfid_prompt)

    @app.before_request
    def checkout_body_limit():
        if request.endpoint == 'portal.submit':
            request.max_content_length = schematic_storage.MAX_CHECKOUT_BYTES

    app.before_request(load_user)
    CSRFProtect(app)

    @app.errorhandler(RequestEntityTooLarge)
    def body_too_large(exc):
        if request.endpoint == 'portal.submit' and eligible(g.get('user')) and g.user.role == Role.STUDENT:
            return cart_page(schematic_error='Upload one schematic of 10 MB or smaller. Re-enter the checkout details.'), 413
        return exc
    attempts = defaultdict(deque)
    import threading
    rate_lock = threading.Lock()

    @app.before_request
    def rate_limit():
        if request.method == 'POST' and request.endpoint in ('portal.login', 'portal.register', 'portal.resend', 'portal.forgot_password', 'portal.reset_password'):
            key = (request.remote_addr, request.endpoint)
            clock = time.monotonic()
            with rate_lock:
                bucket = attempts[key]
                while bucket and bucket[0] < clock - 60:
                    bucket.popleft()
                if len(bucket) >= int(current_app.config['AUTH_RATE_LIMIT']):
                    abort(429)
                bucket.append(clock)
                if len(attempts) > 10000:
                    for old in list(attempts):
                        if not attempts[old] or attempts[old][-1] < clock - 60:
                            del attempts[old]

    @app.errorhandler(ValueError)
    def validation_error(exc):
        db.session.rollback()
        return page('Please check your input', view='error', error=str(exc)), 400

    @app.errorhandler(IntegrityError)
    def conflict(exc):
        db.session.rollback()
        return page('Conflict', view='error', error='Duplicate identity, concurrent change, or invalid stock. Refresh and try again.'), 409

    @app.after_request
    def security_headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'same-origin'
        if request.path != '/health':
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.template_filter('malaysia_time')
    def malaysia_time(value):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        local = value.astimezone(ZoneInfo('Asia/Kuala_Lumpur'))
        return f'{local.day} {local:%b %Y}, {local:%I:%M %p}'.replace(', 0', ', ')

    app.jinja_env.filters['localtime'] = display_time
    app.register_blueprint(bp)
