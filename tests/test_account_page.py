"""The Account page is a hub: profile details plus links to its sub-pages."""
from tests.test_phase2 import setup, signed


def test_account_page_shows_profile_and_links(app, setup):
    student = setup[0]
    client = app.test_client()
    signed(client, student)
    html = client.get('/account').get_data(as_text=True)
    assert student.full_name in html
    assert student.email in html
    assert 'href="/account/password"' in html
    assert 'href="/student/rfid"' in html


def test_staff_account_page_has_no_rfid_section(app, setup):
    client = app.test_client()
    signed(client, setup[2])
    html = client.get('/account').get_data(as_text=True)
    assert 'Change password' in html
    assert '/student/rfid' not in html


def test_account_page_requires_login(app):
    assert app.test_client().get('/account').status_code == 302
