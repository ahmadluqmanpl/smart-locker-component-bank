from flask import current_app

from app.models import LockerState


def is_commissioned(locker):
    return locker.code in current_app.config['COMMISSIONED_LOCKERS']


def is_assignable(locker):
    return is_commissioned(locker) and locker.state == LockerState.AVAILABLE and not locker.inspection_fault
