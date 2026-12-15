import re
from functools import wraps
from flask import abort, current_app, g, redirect, session, url_for
from email_validator import validate_email, EmailNotValidError
from app.extensions import db
from app.models import User, Role


def valid_email(role, email, identity=""):
    email = email.strip().lower()
    if role == Role.STUDENT:
        return bool(re.fullmatch(r"[a-z0-9]+@student\.utem\.edu\.my", email)) and email.split('@')[0] == identity.strip().lower()
    if role == Role.LECTURER:
        return bool(re.fullmatch(r"[a-z0-9._-]+@utem\.edu\.my", email)) or (
            current_app.config['ENABLE_TEST_LECTURER'] and email == current_app.config['TEST_LECTURER_EMAIL'])
    try:
        validate_email(email, check_deliverability=False, test_environment=True)
        return True
    except EmailNotValidError:
        return False


def eligible(user):
    return user and user.is_active and user.email_verified_at and (
        user.role == Role.STAFF or valid_email(user.role, user.email, user.institutional_id))


def roles(*allowed):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if not g.user:
                return redirect(url_for('portal.login'))
            if not eligible(g.user) or g.user.role not in allowed:
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return decorate


def load_user():
    g.user = db.session.get(User, session.get('user_id')) if session.get('user_id') else None
