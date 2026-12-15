import pytest
from flask import request

from app import config, create_app


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    # Test the real os.getenv default, not whatever the private .env contains.
    monkeypatch.setattr(config, 'load_dotenv', lambda: None)
    monkeypatch.delenv('TRUST_PROXY_HEADERS', raising=False)


def client_ip_app(tmp_path, **overrides):
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                      "SCHEMATIC_UPLOAD_DIR": str(tmp_path / 'schematics'), **overrides})
    app.add_url_rule('/client-ip', 'client_ip', lambda: request.remote_addr)
    return app


def test_forwarded_client_ip_is_trusted_when_enabled(tmp_path):
    app = client_ip_app(tmp_path, TRUST_PROXY_HEADERS=True)
    result = app.test_client().get('/client-ip', environ_base={
        'REMOTE_ADDR': '127.0.0.1', 'HTTP_X_FORWARDED_FOR': '203.0.113.9'})

    assert app.config['TRUST_PROXY_HEADERS'] is True
    assert result.get_data(as_text=True) == '203.0.113.9'


def test_forwarded_client_ip_is_ignored_by_default(tmp_path):
    app = client_ip_app(tmp_path)
    result = app.test_client().get('/client-ip', environ_base={
        'REMOTE_ADDR': '127.0.0.1', 'HTTP_X_FORWARDED_FOR': '203.0.113.9'})

    assert app.config['TRUST_PROXY_HEADERS'] is False
    assert result.get_data(as_text=True) == '127.0.0.1'
