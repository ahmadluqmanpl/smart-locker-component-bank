import hashlib
import json
from pathlib import Path
import pytest
from sqlalchemy.exc import IntegrityError
from app.extensions import db
from app.models import Component, Locker, User, InventoryMovement
from seed import seed_database
from scripts.parse_catalog import parse


def test_catalogue_determinism(tmp_path):
    paths = [Path("data/components_catalog.json"), Path("data/catalogue_review.json")]
    before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
    catalog, report = parse(tmp_path)
    assert before == [hashlib.sha256((tmp_path / p.name).read_bytes()).hexdigest() for p in paths]
    borrowed, = [r for r in catalog['components'] if r['item_type'] == 'borrow_only']
    assert borrowed['provenance']['original_source_text'][1] == 'Raspberry Pie 3'
    assert borrowed['name'] == 'Raspberry Pi 3'
    assert len(catalog["categories"]) == 25
    assert len(catalog["components"]) == 1086
    assert report["borrow_only"] == 1
    assert not report["blockers"]
    fixed = [r for r in catalog["components"] if r["subcategory"] == "Fixed Resistor"]
    assert {r["specification"] for r in fixed} == {"1/4 W", "1/2 W", "1 W", "5 W", "10 W"}
    for page, start, end, products in [(3, 1, 44, 155), (4, 45, 91, 94), (5, 92, 112, 40)]:
        cells = [r['provenance'] for r in fixed if r['provenance']['pdf_page'] == page]
        assert len(cells) == products and all(c['printed_page'] == page - 1 for c in cells)
        assert {c['source_row'] for c in cells} == set(range(start, end + 1))
        assert len({(c['source_row'], c['matrix_column']) for c in cells}) == products


def test_seed_preserves_existing_data(app, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "Phase1!")
    with pytest.raises(ValueError, match="at least 8 characters"):
        seed_database()
    assert db.session.query(User).count() == 0
    db.session.rollback()
    monkeypatch.setenv("DEMO_PASSWORD", "Phase1!!")
    assert seed_database() == {"components": 1086, "lockers": 4, "users": 5}
    c = db.session.execute(db.select(Component).order_by(Component.id)).scalars().first()
    c.physical_stock, c.reserved_stock = 11, 3
    user = db.session.execute(db.select(User)).scalars().first()
    user.rfid_uid = "AA:BB:CC:DD"
    original_hash = user.password_hash
    locker = db.session.execute(db.select(Locker)).scalars().first()
    locker.door_state = "CLOSED"
    db.session.commit()
    monkeypatch.setenv("DEMO_PASSWORD", "different-test-password")
    assert seed_database() == {"components": 1086, "lockers": 4, "users": 5}
    assert (c.physical_stock, c.reserved_stock) == (11, 3)
    assert user.password_hash == original_hash and user.rfid_uid == "AABBCCDD"
    assert locker.door_state == "CLOSED"
    assert db.session.query(InventoryMovement).count() == 1086


def test_stock_constraint(app):
    db.session.add(Component(sku="BAD", category="Test", subcategory="General", name="Test", physical_stock=1, reserved_stock=2))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_health(app):
    response = app.test_client().get("/health")
    assert response.status_code == 200
    from app.version import __version__
    assert response.json == {"status": "ok", "database": "ready", "version": __version__}


def test_no_demo_accounts_by_default(app):
    app.config.update(ENABLE_DEMO_SEED=False, ENABLE_TEST_LECTURER=False)
    assert seed_database()["users"] == 0


def test_initial_migration(monkeypatch):
    from alembic import command
    from alembic.config import Config
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    command.upgrade(Config("alembic.ini"), "head")


def test_health_database_failure(app, monkeypatch):
    from sqlalchemy.exc import OperationalError
    def fail(*args, **kwargs):
        raise OperationalError("SELECT 1", {}, Exception("private credentials"))
    monkeypatch.setattr(db.session, "execute", fail)
    response = app.test_client().get("/health")
    assert response.status_code == 503
    assert "private" not in response.get_data(as_text=True)
