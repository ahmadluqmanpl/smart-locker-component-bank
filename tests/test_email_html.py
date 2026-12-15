"""The HTML emails share a branded, table-based layout with inline styles."""
from flask import render_template

from app.models import now
from app.services.notifications import display_time
from tests.test_phase2 import setup  # noqa: F401  (app fixture)


def test_html_emails_share_the_branded_layout(app):
    payload = {'reference': 'REQ-1', 'locker': 'L01', 'expires_at': now().isoformat()}
    html = render_template('email/ready.html', payload=payload, name='Test', display_time=display_time)
    assert 'Smart Locker Component Bank' in html
    assert 'role="presentation"' in html and 'max-width:600px' in html
    assert '<style>' in html and 'color:#1e3a8a' in html
    assert 'Locker' in html and 'L01' in html
    assert 'UTC is authoritative. Local time is Asia/Kuala_Lumpur (+0800).' in html


def test_verification_and_reset_html_have_a_button(app):
    verify = render_template('email/verification.html',
                             payload={'url': 'http://localhost:5000/verify/a/b', 'role': 'student',
                                      'locker': 'L01', 'expires_at': now().isoformat()},
                             name='Test', display_time=display_time)
    reset = render_template('email/password_reset.html',
                            payload={'url': 'http://localhost:5000/reset-password/a/b', 'expires_at': now().isoformat()},
                            name='Test', display_time=display_time)
    assert 'class="btn"' in verify and 'Verify account and register my card' in verify
    assert 'locker' in verify and 'Before you verify' in verify
    assert 'class="btn"' in reset and 'Choose a new password' in reset
    assert '<html' in reset and 'Smart Locker Component Bank' in reset


def test_lecturer_verification_email_has_no_locker_instructions(app):
    html = render_template('email/verification.html',
                           payload={'url': 'http://localhost:5000/verify/a/b', 'role': 'lecturer',
                                    'expires_at': now().isoformat()},
                           name='Test', display_time=display_time)
    text = render_template('email/verification.txt',
                           payload={'url': 'http://localhost:5000/verify/a/b', 'role': 'lecturer',
                                    'expires_at': now().isoformat()},
                           name='Test', display_time=display_time)
    for body in (html, text):
        assert 'go to the locker bank' not in body.lower()
        assert 'before you verify' not in body.lower()
        assert 'register my card' not in body.lower()
    assert 'Verify email' in html and 'Verify your account' in text
