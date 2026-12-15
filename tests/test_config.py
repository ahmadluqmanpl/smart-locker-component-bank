import pytest

from app import create_app
from app import config
from app.extensions import db


@pytest.fixture
def production_env(monkeypatch):
    # Exercise the real env-to-app path without loading the developer's private .env.
    monkeypatch.setattr(config, 'load_dotenv', lambda: None)
    for key in ('DATABASE_URL', 'ENABLE_DEMO_SEED', 'ENABLE_TEST_LECTURER', 'DEMO_PASSWORD'):
        monkeypatch.delenv(key, raising=False)
    for key, value in {
        'APP_ENV': ' Production ',
        'SECRET_KEY': 'fixtures-session-signing-key',
        'ESP32_API_KEY': 'fixtures-device-key',
        'POSTGRES_PASSWORD': 'fixtures-database-password',
        'SMTP_HOST': 'smtp.utem.edu.my',
        'SMTP_PORT': ' 00587 ',
        'SMTP_USERNAME': 'fixture-user',
        'SMTP_PASSWORD': 'fixtures-smtp-password',
        'SMTP_USE_TLS': 'true',
        'SMTP_USE_SSL': 'false',
        'MAIL_FROM': 'component-bank@utem.edu.my',
    }.items():
        monkeypatch.setenv(key, value)
    return monkeypatch


@pytest.mark.parametrize(('key', 'value', 'error_key'), [
    ('SECRET_KEY', None, 'SECRET_KEY'),
    ('SECRET_KEY', 'replace-with-random-secret', 'SECRET_KEY'),
    ('ESP32_API_KEY', ' YOUR_DEVICE_KEY ', 'ESP32_API_KEY'),
    ('POSTGRES_PASSWORD', None, 'POSTGRES_PASSWORD'),
    ('POSTGRES_PASSWORD', 'replace-with-local-password', 'POSTGRES_PASSWORD'),
    ('DATABASE_URL', 'postgresql+psycopg://user@db/bank', 'DATABASE_URL'),
    ('DATABASE_URL', 'postgresql+psycopg://user:pass%77ord@db/bank', 'DATABASE_URL'),
    ('DATABASE_URL', 'not-a-url-with-credentials', 'DATABASE_URL'),
    ('SMTP_HOST', 'mailpit', 'SMTP_HOST'),
    ('SMTP_PORT', '', 'SMTP_PORT'),
    ('SMTP_PORT', 'smtp', 'SMTP_PORT'),
    ('SMTP_PORT', '0', 'SMTP_PORT'),
    ('SMTP_PORT', '65536', 'SMTP_PORT'),
    ('MAIL_FROM', None, 'MAIL_FROM'),
    ('MAIL_FROM', 'not an address@utem.edu.my', 'MAIL_FROM'),
    ('MAIL_FROM', 'first@utem.edu.my,second@utem.edu.my', 'MAIL_FROM'),
    ('MAIL_FROM', 'sender@utem.edu.my\r\nBcc: other@utem.edu.my', 'MAIL_FROM'),
    ('SMTP_USERNAME', None, 'SMTP_USERNAME'),
    ('SMTP_PASSWORD', None, 'SMTP_PASSWORD'),
    ('SMTP_PASSWORD', 'replace-with-smtp-password', 'SMTP_PASSWORD'),
    ('SMTP_USE_TLS', 'false', 'SMTP_USE_TLS'),
    ('SMTP_USE_SSL', 'true', 'SMTP_USE_SSL'),
    ('ENABLE_DEMO_SEED', 'true', 'DEMO_PASSWORD'),
])
def test_invalid_production_configuration_fails_before_db_init(production_env, key, value, error_key):
    if value is None:
        production_env.delenv(key, raising=False)
    else:
        production_env.setenv(key, value)
    production_env.setattr(db, 'init_app', lambda app: pytest.fail('DB initialized before config validation'))

    with pytest.raises(RuntimeError, match='Invalid production configuration') as error:
        create_app()

    assert error_key in str(error.value)
    if key == 'DATABASE_URL':
        assert value not in str(error.value)


@pytest.mark.parametrize('value', ['prodution', 'prod', '', '   '])
def test_unknown_app_env_fails_before_db_init(production_env, value):
    production_env.setenv('APP_ENV', value)
    production_env.setattr(db, 'init_app', lambda app: pytest.fail('DB initialized before config validation'))

    with pytest.raises(RuntimeError, match='APP_ENV must be development or production'):
        create_app()


def test_production_accepts_postgres_password_and_authenticated_smtp(production_env):
    from app.services.notifications import setting

    production_env.setenv('MAIL_FROM', '  Locker@UTEM.EDU.MY  ')
    app = create_app()

    assert app.config['APP_ENV'] == 'production'
    # The sender uses these config values, not a second read of the environment.
    production_env.setenv('SMTP_PORT', '1025')
    production_env.setenv('MAIL_FROM', 'changed@example.invalid')
    with app.app_context():
        assert db.engine.url.password == 'fixtures-database-password'
        assert setting('SMTP_PORT', 1025) == 587
        assert setting('MAIL_FROM', 'component-bank@example.invalid') == 'Locker@utem.edu.my'


def test_production_accepts_database_url_and_unauthenticated_relay(production_env):
    production_env.setenv('DATABASE_URL', 'postgresql+psycopg://fixture:encoded%40fixture-password@db/bank')
    production_env.setenv('POSTGRES_PASSWORD', 'replace-with-local-password')  # not used by the app
    for key in ('SMTP_USERNAME', 'SMTP_PASSWORD'):
        production_env.delenv(key)
    app = create_app()

    with app.app_context():
        assert db.engine.url.password == 'encoded@fixture-password'


@pytest.mark.parametrize('email', ['', 'not-an-email', 'fixture@utem.edu.my', 'fixture@student.utem.edu.my'])
def test_test_lecturer_requires_explicit_non_institutional_address(production_env, email):
    production_env.setenv('APP_ENV', 'development')
    production_env.setenv('ENABLE_TEST_LECTURER', 'true')
    production_env.setenv('TEST_LECTURER_EMAIL', email)

    with pytest.raises(RuntimeError, match='TEST_LECTURER_EMAIL'):
        create_app()


def test_development_can_use_sqlite_and_mailpit(production_env):
    production_env.setenv('APP_ENV', 'development')
    production_env.delenv('SECRET_KEY')
    production_env.setenv('SMTP_HOST', 'mailpit')
    app = create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:'})

    assert app.config['SMTP_HOST'] == 'mailpit'
    with app.app_context():
        assert db.engine.dialect.name == 'sqlite'


def test_auth_rate_limit_accepts_a_plain_count_or_the_legacy_form():
    from app.config import _rate_limit

    assert _rate_limit('10/minute') == 10
    assert _rate_limit(' 7 ') == 7
