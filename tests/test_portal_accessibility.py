from tests.test_phase2 import csrf, setup, signed


def test_registration_failure_keeps_linked_inline_errors(app):
    client = app.test_client()
    path = '/register'
    result = client.post(path, data={
        'csrf_token': csrf(client, path),
        'full_name': 'Example Student',
        'institutional_id': 'B12345',
        'email': 'different@student.utem.edu.my',
        'password': 'test-password-123',
        'password_confirm': 'test-password-123',
        'consent': 'yes',
    })
    assert result.status_code == 400
    assert b'role="alert" tabindex="-1" data-error-summary' in result.data
    for field in (b'auth-name', b'auth-id', b'auth-email'):
        assert b'href="#' + field + b'"' in result.data
        assert b'id="' + field + b'-error"' in result.data
    assert b'auth-email-hint auth-email-error' in result.data
    assert b'test-password-123' not in result.data


def test_student_navigation_has_no_script_dependency_and_named_count(app, setup):
    client = app.test_client()
    signed(client, setup[0])
    result = client.get('/catalogue')
    assert result.status_code == 200
    assert b'<div id="navigation">' in result.data
    assert b'aria-controls="navigation" hidden' in result.data
    assert b'aria-current="page">Catalogue' in result.data
    assert b'<span data-cart-count>0</span><span class="sr-only"> items in cart</span>' in result.data
    assert b'class="header-action header-cart" href="/student/cart" aria-label="Cart, 0 items"' in result.data
    assert b'aria-label="Open menu" aria-expanded="false"' in result.data
    with client.session_transaction() as session:
        session['cart'] = {'1': 2}
    result = client.get('/catalogue')
    assert b'aria-label="Cart, 2 items"' in result.data
    assert b'data-header-cart-count aria-hidden="true">2</span>' in result.data


def test_guest_header_has_accessible_icon_theme_toggle_without_student_cart(app):
    result = app.test_client().get('/', follow_redirects=True)
    assert result.status_code == 200
    assert b'id="theme-toggle" aria-label="Dark theme" aria-pressed="false" title="Switch to dark theme"' in result.data
    assert b'class="theme-moon"' in result.data
    assert b'class="theme-sun"' in result.data
    assert b'data-header-cart-count' not in result.data
