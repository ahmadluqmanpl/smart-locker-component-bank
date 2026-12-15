from pathlib import Path

from flask import Flask, jsonify
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.middleware.proxy_fix import ProxyFix
from app.config import configuration, validate_configuration
from app.version import __version__
from app.extensions import db


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(configuration())
    app.config.setdefault('APP_VERSION', __version__)
    if not app.config['SCHEMATIC_UPLOAD_DIR']:
        app.config['SCHEMATIC_UPLOAD_DIR'] = Path(app.instance_path) / 'uploads' / 'schematics'
    if test_config:
        app.config.update(test_config)
    validate_configuration(app.config)
    if app.config['TRUST_PROXY_HEADERS']:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    db.init_app(app)
    from app import models  # noqa: F401
    from app.portal import init_portal
    init_portal(app)
    from app.esp32 import init_api
    init_api(app)

    @app.get("/health")
    def health():
        try:
            db.session.execute(text("SELECT 1"))
            return jsonify(status="ok", database="ready", version=__version__)
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify(status="unavailable", database="unavailable", version=__version__), 503

    return app
