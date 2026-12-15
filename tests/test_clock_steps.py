"""A backward host clock step must not log a signed-in test client out.

Windows/WSL time sync steps this host's clock backwards by a second or two now
and then. itsdangerous treats a timestamp in the future (``age < 0``) as expired,
so Flask silently drops the session cookie and a CSRF token fails validation.
The test app skips only those age checks (signatures and the session comparison
stay enforced); this test simulates the backward step deterministically.
"""
import time

from tests.test_phase2 import csrf, setup, signed  # noqa: F401  (setup is a fixture)


def test_backward_clock_step_keeps_the_session_and_csrf_valid(app, setup, monkeypatch):
    client = app.test_client()
    signed(client, setup[0])
    path = f'/student/cart/items/{setup[3].id}'
    headers = {'X-CSRFToken': csrf(client, '/catalogue')}
    assert client.post(path, json={'quantity': 2}, headers=headers).json['count'] == 2

    real_time = time.time
    monkeypatch.setattr(time, 'time', lambda: real_time() - 120)

    assert client.get('/student/cart/items').json['count'] == 2
    assert client.post(path, json={'quantity': 1}, headers=headers).json['count'] == 3
