from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.extensions import db
from app.models import DevicePresence, DoorState, Locker, RFIDEnrollmentSession, Role, User, now
from app.services.rfid_enrollment import student_operation

pytestmark = pytest.mark.postgres


def test_two_students_compete_for_same_reader(pg):
    clock = now()
    locker = Locker(code='L01', door_state=DoorState.CLOSED, observed_door_state=DoorState.CLOSED, observed_at=clock)
    db.session.add(locker)
    db.session.add(DevicePresence(device_id=pg.config['ESP32_DEVICE_ID'], last_heartbeat_at=clock, last_status_at=clock))
    students = [User(full_name=f'Student {idx}', institutional_id=f'student{idx}',
                     email=f'student{idx}@student.utem.edu.my', role=Role.STUDENT,
                     password_hash='unused', email_verified_at=clock) for idx in range(2)]
    db.session.add_all(students)
    db.session.commit()
    ids = [student.id for student in students]
    barrier = Barrier(2, timeout=10)

    def start(student_id):
        with pg.app_context():
            student = db.session.get(User, student_id)
            barrier.wait()
            return student_operation(student, 'start')

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(start, ids))
    winner, loser = sorted(results, key=lambda result: result[1])
    assert winner[1] == 201 and winner[0]['session']['status'] == 'pending'
    assert loser[1] == 409 and loser[0]['reader_readiness'] == 'busy' and loser[0]['session'] is None
    assert db.session.query(RFIDEnrollmentSession).filter_by(status='pending').count() == 1
