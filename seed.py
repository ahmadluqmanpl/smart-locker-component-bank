"""Explicit, non-destructive catalogue/demo seed; run after alembic upgrade head."""
import json
import os
from pathlib import Path
from app import create_app
from app.extensions import db
from app.models import Component, InventoryMovement, Locker, User, Role, now


def seed_database():
    catalog = json.loads((Path(__file__).parent / "data/components_catalog.json").read_text(encoding="utf-8"))
    from flask import current_app
    config = current_app.config
    with db.session.begin():
        for i, record in enumerate(catalog["components"]):
            if db.session.execute(db.select(Component).filter_by(sku=record["sku"])).scalar_one_or_none():
                continue
            stock = 0 if i % 41 == 0 else 2 if i % 23 == 0 else 3 if record["item_type"] == "borrow_only" else 100 if record["category"] in ("Resistor", "Capacitor") else 20
            component = Component(**{k: record[k] for k in ("sku", "category", "subcategory", "name", "specification", "item_type", "remarks")}, physical_stock=stock)
            db.session.add(component)
            db.session.flush()
            db.session.add(InventoryMovement(component_id=component.id, physical_delta=stock,
                reserved_delta=0, reason="INITIAL_SEED", resulting_physical=stock, resulting_reserved=0))
        for code in ("L01", "L02", "L03", "L04"):
            if not db.session.execute(db.select(Locker).filter_by(code=code)).scalar_one_or_none():
                db.session.add(Locker(code=code))
        fixtures = []
        if config["ENABLE_DEMO_SEED"]:
            fixtures = [
                ("Demo Student", "DEMOSTUDENT001", "demostudent001@student.utem.edu.my", Role.STUDENT),
                ("Demo FTKEK Electronics Lecturer 1 (Fixture)", "DEMO-LECT-001", "demo-lecturer-001@utem.edu.my", Role.LECTURER),
                ("Demo FTKEK Electronics Lecturer 2 (Fixture)", "DEMO-LECT-002", "demo-lecturer-002@utem.edu.my", Role.LECTURER),
                (os.getenv("SEED_STAFF_NAME", "Demo Staff"), os.getenv("SEED_STAFF_ID", "DEMO-STAFF-001"), os.getenv("SEED_STAFF_EMAIL", "staff@example.invalid"), Role.STAFF)]
        if config["ENABLE_TEST_LECTURER"]:
            fixtures.append(("Test Lecturer", "DEMO-LECT-TEST", config["TEST_LECTURER_EMAIL"], Role.LECTURER))
        for name, identity, email, role in fixtures:
            email = email.strip().lower()
            if db.session.execute(db.select(User).filter_by(email=email)).scalar_one_or_none():
                continue
            password = os.getenv("DEMO_PASSWORD", "")
            if len(password) < 8 or password.startswith("replace-"):
                raise ValueError("Set an explicit DEMO_PASSWORD of at least 8 characters before creating demo users")
            user = User(full_name=name, institutional_id=identity, email=email, role=role, email_verified_at=now())
            user.set_password(password)
            db.session.add(user)
    return {"components": db.session.query(Component).count(), "lockers": db.session.query(Locker).count(), "users": db.session.query(User).count()}


if __name__ == "__main__":
    with create_app().app_context():
        print(json.dumps(seed_database()))
