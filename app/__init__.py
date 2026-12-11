from pathlib import Path

from flask import Flask, jsonify
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from app.config import configuration, validate_configuration
from app.extensions import db


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.update(configuration())
    if not app.config['SCHEMATIC_UPLOAD_DIR']:
        app.config['SCHEMATIC_UPLOAD_DIR'] = Path(app.instance_path) / 'uploads' / 'schematics'
    if test_config:
        app.config.update(test_config)
    validate_configuration(app.config)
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
            return jsonify(status="ok", database="ready")
        except SQLAlchemyError:
            db.session.rollback()
            return jsonify(status="unavailable", database="unavailable"), 503

    return app
