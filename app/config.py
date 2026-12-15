import os

from dotenv import load_dotenv
from email_validator import EmailNotValidError, validate_email
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


_DEVELOPMENT_SECRET = "development-only-change-me"
_PLACEHOLDERS = {
    _DEVELOPMENT_SECRET, "change-me", "changeme", "password", "secret", "placeholder",
    "simulator-only", "simulator-device-only", "local-simulator-only",
}


def _missing_or_placeholder(value):
    value = str(value or "").strip().lower()
    return (
        not value
        or value in _PLACEHOLDERS
        or value.startswith(("replace-", "replace_", "your-", "your_", "<"))
    )


def _rate_limit(value):
    """AUTH_RATE_LIMIT accepts the historical '10/minute' form or a plain count."""
    return int(str(value).strip().split("/", 1)[0])


def validate_configuration(config):
    if config["APP_ENV"] not in ("development", "production"):
        raise RuntimeError("APP_ENV must be development or production")

    if config["ENABLE_TEST_LECTURER"]:
        email = config["TEST_LECTURER_EMAIL"]
        message = "Set TEST_LECTURER_EMAIL to an explicit address outside @utem.edu.my and @student.utem.edu.my"
        try:
            address = validate_email(email, check_deliverability=False, test_environment=True)
        except EmailNotValidError:
            raise RuntimeError(message) from None
        if address.domain in {"utem.edu.my", "student.utem.edu.my"}:
            raise RuntimeError(message)

    if config["APP_ENV"] != "production":
        return

    problems = []
    for name in ("SECRET_KEY", "ESP32_API_KEY"):
        if _missing_or_placeholder(config[name]):
            problems.append(f"{name} must be set to a non-placeholder value")

    try:
        database = make_url(config["SQLALCHEMY_DATABASE_URI"])
    except (ArgumentError, TypeError, ValueError):
        problems.append("DATABASE_URL must be a valid PostgreSQL URL")
    else:
        if database.get_backend_name() != "postgresql":
            problems.append("DATABASE_URL must use PostgreSQL")
        if _missing_or_placeholder(database.password):
            problems.append("Set a non-placeholder PostgreSQL password in DATABASE_URL or POSTGRES_PASSWORD")

    smtp_host = config["SMTP_HOST"].strip().lower().rstrip(".")
    if _missing_or_placeholder(smtp_host) or smtp_host == "mailpit" or smtp_host.endswith(('.example', '.invalid')):
        problems.append("SMTP_HOST must identify a production relay, not Mailpit or a placeholder")
    port = config["SMTP_PORT"]
    try:
        if isinstance(port, str) and port.strip().isascii() and port.strip().isdecimal():
            port = int(port)
    except ValueError:
        pass
    if type(port) is not int or not 1 <= port <= 65535:
        problems.append("SMTP_PORT must be an integer from 1 to 65535")
    else:
        config["SMTP_PORT"] = port

    mail_from = str(config["MAIL_FROM"] or "").strip(" \t")
    try:
        address = validate_email(mail_from, check_deliverability=False, allow_smtputf8=False)
    except EmailNotValidError:
        address = None
    if _missing_or_placeholder(mail_from) or address is None:
        problems.append("MAIL_FROM must be a single production sender email address")
    else:
        config["MAIL_FROM"] = address.ascii_email
    smtp_user, smtp_password = config["SMTP_USERNAME"], config["SMTP_PASSWORD"]
    use_tls = str(config["SMTP_USE_TLS"]).lower() == "true"
    use_ssl = str(config["SMTP_USE_SSL"]).lower() == "true"
    if use_tls and use_ssl:
        problems.append("Enable only one of SMTP_USE_TLS and SMTP_USE_SSL")
    if smtp_user or smtp_password:
        if _missing_or_placeholder(smtp_user) or _missing_or_placeholder(smtp_password):
            problems.append("SMTP_USERNAME and SMTP_PASSWORD must both be non-placeholder values when using SMTP authentication")
        if not (use_tls or use_ssl):
            problems.append("Authenticated SMTP requires SMTP_USE_TLS or SMTP_USE_SSL")

    if (config["ENABLE_DEMO_SEED"] or config["ENABLE_TEST_LECTURER"]) and _missing_or_placeholder(os.getenv("DEMO_PASSWORD")):
        problems.append("DEMO_PASSWORD must be set to a non-placeholder value when demo/test seeding is enabled")

    if problems:
        raise RuntimeError("Invalid production configuration: " + "; ".join(problems))


def configuration():
    load_dotenv()
    return {
        "APP_ENV": os.getenv("APP_ENV", "development").strip().lower(),
        "SECRET_KEY": os.getenv("SECRET_KEY", _DEVELOPMENT_SECRET),
        "SMTP_HOST": os.getenv("SMTP_HOST", "mailpit"),
        "SMTP_PORT": os.getenv("SMTP_PORT", "1025"),
        "SMTP_USERNAME": os.getenv("SMTP_USERNAME", ""),
        "SMTP_PASSWORD": os.getenv("SMTP_PASSWORD", ""),
        "SMTP_USE_TLS": os.getenv("SMTP_USE_TLS", "false"),
        "SMTP_USE_SSL": os.getenv("SMTP_USE_SSL", "false"),
        "MAIL_FROM": os.getenv("MAIL_FROM", "component-bank@example.invalid"),
        "ESP32_API_KEY": os.getenv("ESP32_API_KEY", ""),
        "ESP32_DEVICE_ID": os.getenv("ESP32_DEVICE_ID", "FTKEK-ESP32-01"),
        "COMMISSIONED_LOCKERS": frozenset(
            code.strip().upper() for code in os.getenv("COMMISSIONED_LOCKERS", "L01").split(",") if code.strip()
        ),
        "ESP32_READER_LOCKER_ID": os.getenv("ESP32_READER_LOCKER_ID", "L01").strip().upper(),
        "ESP32_MAX_BODY_BYTES": int(os.getenv("ESP32_MAX_BODY_BYTES", "4096")),
        "ESP32_RATE_LIMIT": int(os.getenv("ESP32_RATE_LIMIT", "240")),
        "UNLOCK_DURATION_MS": int(os.getenv("UNLOCK_DURATION_MS", "1500")),
        "AUTHORIZATION_WINDOW_SECONDS": int(os.getenv("AUTHORIZATION_WINDOW_SECONDS", "30")),
        "SCHEDULER_ENABLED": os.getenv("SCHEDULER_ENABLED", "true").lower() == "true",
        "SQLALCHEMY_DATABASE_URI": os.getenv("DATABASE_URL") or URL.create(
            "postgresql+psycopg", username=os.getenv("POSTGRES_USER", "component_bank"),
            password=os.getenv("POSTGRES_PASSWORD", ""), host="db",
            database=os.getenv("POSTGRES_DB", "component_bank")),
        "SQLALCHEMY_TRACK_MODIFICATIONS": False,
        "SCHEMATIC_UPLOAD_DIR": os.getenv("SCHEMATIC_UPLOAD_DIR"),
        "MAX_CONTENT_LENGTH": 2 * 1024 * 1024,
        "SESSION_COOKIE_SECURE": os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true",
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": os.getenv("SESSION_COOKIE_SAMESITE", "Lax"),
        "TRUST_PROXY_HEADERS": os.getenv("TRUST_PROXY_HEADERS", "false").lower() == "true",
        "ENABLE_DEMO_SEED": os.getenv("ENABLE_DEMO_SEED", "false").lower() == "true",
        "ENABLE_TEST_LECTURER": os.getenv("ENABLE_TEST_LECTURER", "false").lower() == "true",
        "TEST_LECTURER_EMAIL": os.getenv("TEST_LECTURER_EMAIL", "").strip().lower(),
        "APP_BASE_URL": os.getenv("APP_BASE_URL", "http://localhost:5000"),
        "VERIFICATION_TOKEN_SECONDS": int(os.getenv("VERIFICATION_TOKEN_SECONDS", "3600")),
        "VERIFICATION_RESEND_SECONDS": int(os.getenv("VERIFICATION_RESEND_SECONDS", "60")),
        "AUTH_RATE_LIMIT": _rate_limit(os.getenv("AUTH_RATE_LIMIT", "10/minute")),
        "SMTP_TIMEOUT_SECONDS": int(os.getenv("SMTP_TIMEOUT_SECONDS", "5")),
        "EMAIL_MAX_ATTEMPTS": int(os.getenv("EMAIL_MAX_ATTEMPTS", "5")),
        "EMAIL_LEASE_SECONDS": int(os.getenv("EMAIL_LEASE_SECONDS", "60")),
        "EMAIL_RETRY_SECONDS": int(os.getenv("EMAIL_RETRY_SECONDS", "60")),
    }
