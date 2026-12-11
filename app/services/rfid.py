"""Shared RFID UID validation and ownership checks."""
import re

from app.extensions import db


def normalize_uid(value):
    if not isinstance(value, str) or len(value) > 64 or not value.isascii():
        return None
    value = re.sub('[: -]', '', value).upper()
    return value if len(value) in (8, 14, 20) and re.fullmatch('[0-9A-F]+', value) else None


def uid_owner(uid):
    from app.models import User

    return db.session.scalar(db.select(User).where(db.func.upper(User.rfid_uid) == uid).limit(1))


def is_uid_conflict(error):
    name = getattr(getattr(error.orig, 'diag', None), 'constraint_name', None)
    return name == 'uq_users_rfid_uid' or str(error.orig) == 'UNIQUE constraint failed: users.rfid_uid'
