"""Committed outbox delivery; SMTP is at-least-once, never inside business transactions."""
import hashlib
import hmac
import os
import smtplib
import ssl
import threading
from datetime import timedelta, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo
from flask import current_app, render_template
from sqlalchemy import or_
from app.extensions import db
from app.models import NotificationOutbox, NotificationState, User, now

TEMPLATES = {'password_reset', 'verification', 'lecturer_alert', 'approval', 'rejection', 'ready', 'receipt', 'expired_student', 'expired_staff'}


def setting(name, default):
    return current_app.config.get(name, os.getenv(name, default))


def verification_secret(token_id):
    return hmac.new(current_app.secret_key.encode(), f'verification:{token_id}'.encode(), hashlib.sha256).hexdigest()


def enqueue(key, user_id, template, payload):
    if template not in TEMPLATES:
        raise ValueError('Unknown notification template')
    db.session.add(NotificationOutbox(event_key=key, recipient_user_id=user_id, template=template, payload=payload))


def reset_secret(token_id):
    return hmac.new(current_app.secret_key.encode(), f'password-reset:{token_id}'.encode(), hashlib.sha256).hexdigest()


def display_time(value):
    if not value:
        return '—'
    if isinstance(value, str):
        from datetime import datetime
        value = datetime.fromisoformat(value)
    value = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return f"{value.astimezone(ZoneInfo('Asia/Kuala_Lumpur')):%Y-%m-%d %H:%M:%S %z} (Asia/Kuala_Lumpur) / {value.astimezone(timezone.utc):%Y-%m-%d %H:%M:%S UTC}"


def dispatch_one():
    clock = now()
    row = db.session.execute(db.select(NotificationOutbox).where(
        or_(NotificationOutbox.state == NotificationState.PENDING,
            (NotificationOutbox.state == NotificationState.SENDING) & (NotificationOutbox.lease_deadline <= clock)),
        or_(NotificationOutbox.next_attempt_at.is_(None), NotificationOutbox.next_attempt_at <= clock)
    ).order_by(NotificationOutbox.id).with_for_update(skip_locked=True).limit(1)).scalar_one_or_none()
    if not row:
        db.session.rollback()
        return False
    if row.attempts >= int(setting('EMAIL_MAX_ATTEMPTS', 5)):
        row.state = NotificationState.FAILED
        row.lease_deadline = None
        db.session.commit()
        return True
    row.state = NotificationState.SENDING
    row.attempts += 1
    row.lease_deadline = clock + timedelta(seconds=int(setting('EMAIL_LEASE_SECONDS', 60)))
    row_id = row.id
    db.session.commit()
    try:
        user = db.session.get(User, row.recipient_user_id)
        payload = dict(row.payload)
        if row.template == 'verification':
            token_id = payload['token_id']
            payload['url'] = setting('APP_BASE_URL', 'http://localhost:5000').rstrip('/') + f'/verify/{token_id}/{verification_secret(token_id)}'
        if row.template == 'password_reset':
            token_id = payload['token_id']
            payload['url'] = setting('APP_BASE_URL', 'http://localhost:5000').rstrip('/') + f'/reset-password/{token_id}/{reset_secret(token_id)}'
        message = EmailMessage()
        message['Subject'] = 'FTKEK Component Bank — ' + row.template.replace('_', ' ').title()
        message['From'] = setting('MAIL_FROM', 'component-bank@example.invalid')
        message['To'] = user.email
        message['Message-ID'] = f'<outbox-{row.id}@component-bank>'
        context = dict(payload=payload, name=user.full_name, display_time=display_time)
        message.set_content(render_template(f'email/{row.template}.txt', **context))
        message.add_alternative(render_template(f'email/{row.template}.html', **context), subtype='html')
        use_ssl = str(setting('SMTP_USE_SSL', 'false')).lower() == 'true'
        factory = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
        with factory(setting('SMTP_HOST', 'mailpit'), int(setting('SMTP_PORT', 1025)), timeout=int(setting('SMTP_TIMEOUT_SECONDS', 5))) as smtp:
            if not use_ssl and str(setting('SMTP_USE_TLS', 'false')).lower() == 'true':
                smtp.starttls(context=ssl.create_default_context())
            if setting('SMTP_USERNAME', ''):
                smtp.login(setting('SMTP_USERNAME', ''), setting('SMTP_PASSWORD', ''))
            smtp.send_message(message)
        row.state, row.sent_at, row.sanitized_error = NotificationState.SENT, now(), None
        if row.template in ('verification', 'password_reset'):
            row.payload = {}  # no reusable link retained after delivery
    except Exception as exc:
        db.session.rollback()
        row = db.session.get(NotificationOutbox, row_id)
        row.sanitized_error = type(exc).__name__
        current_app.logger.warning('Outbox delivery failed id=%s error=%s', row_id, type(exc).__name__)
        row.state = NotificationState.FAILED if row.attempts >= int(setting('EMAIL_MAX_ATTEMPTS', 5)) else NotificationState.PENDING
        row.next_attempt_at = now() + timedelta(seconds=int(setting('EMAIL_RETRY_SECONDS', 60)) * 2 ** min(row.attempts - 1, 6))
    row.lease_deadline = None
    db.session.commit()
    return True


def start_dispatcher(app):
    stop = threading.Event()
    def run():
        while not stop.wait(2):
            with app.app_context():
                try:
                    dispatch_one()
                except Exception as exc:
                    db.session.rollback()
                    app.logger.warning('Outbox unavailable: %s', type(exc).__name__)
                finally:
                    db.session.remove()
    thread = threading.Thread(target=run, name='notification-outbox', daemon=True)
    thread.start()
    app.extensions['outbox_stop'] = stop
