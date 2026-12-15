"""The single eligibility gate must re-check institutional email policy for every role."""
from app.models import Role, User, now
from app.services.security import eligible


def candidate(role, identity, email, verified=True):
    return User(full_name='Test', institutional_id=identity, email=email, role=role, is_active=True,
                password_hash='unused', email_verified_at=now() if verified else None)


def test_student_email_is_revalidated_on_every_request(app):
    assert eligible(candidate(Role.STUDENT, 'ABC123', 'abc123@student.utem.edu.my'))
    assert not eligible(candidate(Role.STUDENT, 'ABC123', 'other@student.utem.edu.my'))
    assert not eligible(candidate(Role.STUDENT, 'ABC123', 'abc123@utem.edu.my'))


def test_lecturer_email_keeps_its_domain_rule(app):
    assert eligible(candidate(Role.LECTURER, 'L1', 'lecturer@utem.edu.my'))
    assert not eligible(candidate(Role.LECTURER, 'L1', 'lecturer@student.utem.edu.my'))


def test_staff_accepts_any_valid_address(app):
    assert eligible(candidate(Role.STAFF, 'S1', 'staff@example.com'))


def test_unverified_or_inactive_accounts_stay_ineligible(app):
    assert not eligible(candidate(Role.STUDENT, 'ABC123', 'abc123@student.utem.edu.my', verified=False))
    inactive = candidate(Role.STAFF, 'S1', 'staff@example.com')
    inactive.is_active = False
    assert not eligible(inactive)
