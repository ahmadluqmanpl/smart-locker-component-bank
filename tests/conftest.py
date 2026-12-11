import pytest
import os

def pytest_ignore_collect(collection_path, config):
    if collection_path.name == 'postgres' and os.getenv('RUN_PG_CONCURRENCY_TESTS') != 'true':
        return True
from sqlalchemy import event
from app import create_app
from app.extensions import db


@pytest.fixture
def app(tmp_path):
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
                      "ENABLE_DEMO_SEED": True, "ENABLE_TEST_LECTURER": True,
                      "TEST_LECTURER_EMAIL": "test-lecturer@example.test",
                      "SCHEMATIC_UPLOAD_DIR": str(tmp_path / 'schematics')})
    with app.app_context():
        @event.listens_for(db.engine, "connect")
        def foreign_keys(connection, record):
            connection.execute("PRAGMA foreign_keys=ON")
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()
