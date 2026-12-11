from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app import create_app
from app.config import configuration
from app.extensions import db


@pytest.fixture(scope='module')
def pg(tmp_path_factory):
    name = 'component_bank_test_' + uuid4().hex
    url = make_url(configuration()['SQLALCHEMY_DATABASE_URI']).set(database=name)
    assert url.get_backend_name() == 'postgresql'
    admin = create_engine(url.set(database='postgres'), isolation_level='AUTOCOMMIT')
    with admin.connect() as conn:
        conn.exec_driver_sql(f'CREATE DATABASE {name}')
        try:
            with pytest.MonkeyPatch.context() as env:
                env.setenv('DATABASE_URL', url.render_as_string(hide_password=False))
                command.upgrade(Config('alembic.ini'), 'head')
                app = create_app({'TESTING': True, 'ESP32_API_KEY': 'phase4-key',
                                  'SCHEMATIC_UPLOAD_DIR': str(tmp_path_factory.mktemp('pg-schematics'))})
                with app.app_context():
                    yield app
                    db.session.remove()
                    db.engine.dispose()
        finally:
            conn.exec_driver_sql(f'DROP DATABASE {name} WITH (FORCE)')
    admin.dispose()
