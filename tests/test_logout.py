"""Logout: the header button POSTs with CSRF; GET /logout asks for confirmation."""
from tests.test_phase2 import csrf, setup, signed  # noqa: F401  (setup is a fixture)


def test_logout_button_post_clears_the_session(app, setup):
    client = app.test_client()
    signed(client, setup[0])
    token = csrf(client, '/catalogue')
    response = client.post('/logout', data={'csrf_token': token})
    assert response.status_code == 302 and response.location == '/login'
    assert client.get('/catalogue').status_code == 302


def test_get_logout_is_a_confirmation_form_not_a_mutation(app, setup):
    client = app.test_client()
    signed(client, setup[0])
    for path in ('/logout', '/logout/'):
        response = client.get(path)
        assert response.status_code == 200
        assert b'<form method="post" action="/logout"' in response.data
        assert b'name="csrf_token"' in response.data
        # The session stays alive until the confirmation is posted.
        assert client.get('/catalogue').status_code == 200


def test_confirming_the_logout_form_logs_out(app, setup):
    client = app.test_client()
    signed(client, setup[0])
    token = csrf(client, '/logout')
    response = client.post('/logout', data={'csrf_token': token}, follow_redirects=True)
    assert response.status_code == 200
    assert b'You have been logged out.' in response.data
    assert client.get('/catalogue').status_code == 302


def test_logout_post_still_requires_csrf(app, setup):
    client = app.test_client()
    signed(client, setup[0])
    assert client.post('/logout').status_code == 400
    assert client.get('/catalogue').status_code == 200
