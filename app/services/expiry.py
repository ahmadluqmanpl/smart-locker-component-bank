"""One worker thread with transaction-scoped PostgreSQL leadership."""
import sys
import threading
from sqlalchemy import text
from app.extensions import db
from app.models import now
from app.services.hardware import expire

_start_lock = threading.Lock()


def tick():
    if db.engine.dialect.name == 'postgresql':
        leader = db.session.scalar(text('SELECT pg_try_advisory_xact_lock(734240031)'))
        if not leader:
            db.session.rollback()
            return
    expire(now())


def start_scheduler(app):
    if app.testing or 'pytest' in sys.modules or not app.config['SCHEDULER_ENABLED']:
        return
    with _start_lock:
        if 'expiry_stop' in app.extensions:
            return
        stop = threading.Event()
        app.extensions['expiry_stop'] = stop
        def run():
            while not stop.wait(60):
                with app.app_context():
                    try:
                        tick()
                    except Exception as exc:
                        db.session.rollback()
                        app.logger.error('Expiry unavailable: %s', type(exc).__name__)
                    finally:
                        db.session.remove()
        threading.Thread(target=run, name='locker-expiry', daemon=True).start()
