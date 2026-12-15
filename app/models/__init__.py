from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import CheckConstraint, Index, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import validates
from werkzeug.security import generate_password_hash, check_password_hash
from app.extensions import db
from app.models.enums import *
from app.services.rfid import normalize_uid


def now():
    return datetime.now(timezone.utc)


def enum(cls):
    return db.Enum(cls, values_callable=lambda c: [v.value for v in c],
                   native_enum=False, create_constraint=True, name=cls.__name__.lower(), validate_strings=True)


def fk(table, nullable=False):
    return db.Column(db.Integer, db.ForeignKey(f"{table}.id", ondelete="RESTRICT"), nullable=nullable)


def timestamp(nullable=True):
    return db.Column(db.DateTime(timezone=True), nullable=nullable)


json_type = db.JSON().with_variant(JSONB(), "postgresql")


class Timestamps:
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now, onupdate=now)


class User(Timestamps, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(160), nullable=False)
    institutional_id = db.Column(db.String(64), nullable=False)
    email = db.Column(db.String(254), nullable=False, unique=True)
    password_hash = db.Column(db.String(512), nullable=False)
    role = db.Column(enum(Role), nullable=False)
    rfid_uid = db.Column(db.String(20), unique=True)
    email_verified_at = timestamp()
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    __table_args__ = (UniqueConstraint("role", "institutional_id"),)

    @validates("email")
    def normalize_email(self, key, value):
        return value.strip().lower()

    @validates("rfid_uid")
    def normalize_uid(self, key, value):
        if value is None:
            return None
        normalized = normalize_uid(value)
        if normalized is None:
            raise ValueError("Invalid RFID UID")
        return normalized

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class VerificationToken(db.Model):
    __tablename__ = "verification_tokens"
    id = db.Column(db.Integer, primary_key=True)
    user_id = fk("users")
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    expires_at = timestamp(False)
    used_at = timestamp()
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)


class PasswordResetToken(db.Model):
    __tablename__ = "password_reset_tokens"
    id = db.Column(db.Integer, primary_key=True)
    user_id = fk("users")
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    expires_at = timestamp(False)
    used_at = timestamp()
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)


class Component(Timestamps, db.Model):
    __tablename__ = "components"
    id = db.Column(db.Integer, primary_key=True)
    sku = db.Column(db.String(64), nullable=False, unique=True)
    category = db.Column(db.String(160), nullable=False)
    subcategory = db.Column(db.String(160), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    specification = db.Column(db.Text, nullable=False, default="")
    item_type = db.Column(enum(ItemType), nullable=False, default=ItemType.CONSUMABLE)
    remarks = db.Column(db.Text, nullable=False, default="")
    physical_stock = db.Column(db.Integer, nullable=False, default=0)
    reserved_stock = db.Column(db.Integer, nullable=False, default=0)
    low_stock_threshold = db.Column(db.Integer, nullable=False, default=5)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    __table_args__ = (
        CheckConstraint("physical_stock >= 0", name="physical_nonnegative"),
        CheckConstraint("reserved_stock >= 0 AND reserved_stock <= physical_stock", name="valid_reserved"),
        CheckConstraint("low_stock_threshold >= 0", name="threshold_nonnegative"),
        Index("ix_components_category_subcategory_active", "category", "subcategory", "is_active"),)

    @property
    def available_stock(self):
        return self.physical_stock - self.reserved_stock


class ComponentRequest(Timestamps, db.Model):
    __tablename__ = "requests"
    id = db.Column(db.Integer, primary_key=True)
    public_reference = db.Column(db.String(64), nullable=False, unique=True)
    student_id = fk("users")
    lecturer_id = fk("users")
    project_title = db.Column(db.String(255), nullable=False)
    purpose = db.Column(db.Text, nullable=False)
    schematic_storage_key = db.Column(db.String(40))
    schematic_original_filename = db.Column(db.String(255))
    schematic_mime_type = db.Column(db.String(32))
    schematic_size_bytes = db.Column(db.Integer)
    schematic_uploaded_at = timestamp()
    checkout_token = db.Column(db.String(64), unique=True)
    status = db.Column(enum(RequestStatus), nullable=False, default=RequestStatus.PENDING_APPROVAL)
    rejection_reason = db.Column(db.Text)
    decided_at = timestamp()
    loading_at = timestamp()
    ready_at = timestamp()
    expires_at = timestamp()
    collected_at = timestamp()
    items = db.relationship("RequestItem", backref="request")
    __table_args__ = (
        CheckConstraint("status != 'READY_FOR_COLLECTION' OR (ready_at IS NOT NULL AND expires_at IS NOT NULL)", name="ready_timestamps"),
        Index("ix_requests_student_created", "student_id", "created_at"),
        Index("ix_requests_lecturer_status", "lecturer_id", "status"),
        Index("ix_requests_status_expiry", "status", "expires_at"),)


class RequestItem(db.Model):
    __tablename__ = "request_items"
    id = db.Column(db.Integer, primary_key=True)
    request_id = fk("requests")
    component_id = fk("components")
    quantity = db.Column(db.Integer, nullable=False)
    snapshot_sku = db.Column(db.String(64), nullable=False)
    snapshot_name = db.Column(db.String(255), nullable=False)
    snapshot_specification = db.Column(db.Text, nullable=False)
    snapshot_item_type = db.Column(enum(ItemType), nullable=False)
    component = db.relationship("Component")
    __table_args__ = (UniqueConstraint("request_id", "component_id"), CheckConstraint("quantity > 0", name="quantity_positive"))


class Locker(Timestamps, db.Model):
    __tablename__ = "lockers"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(8), nullable=False, unique=True)
    state = db.Column(enum(LockerState), nullable=False, default=LockerState.AVAILABLE)
    door_state = db.Column(enum(DoorState), nullable=False, default=DoorState.UNKNOWN)
    last_event_at = timestamp()
    observed_door_state = db.Column(db.Enum(DoorState, native_enum=False, name='observed_door_state', validate_strings=True))
    observed_at = timestamp()
    inspection_fault = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    weight_warning = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    weight_check_enabled = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    cal_factor = db.Column(db.Float)


class LockerAssignment(db.Model):
    __tablename__ = "locker_assignments"
    id = db.Column(db.Integer, primary_key=True)
    locker_id = fk("lockers")
    request_id = fk("requests")
    assigned_staff_id = fk("users")
    assigned_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    released_at = timestamp()
    clearance_confirmed_at = timestamp()
    __table_args__ = tuple(Index(f"uq_active_assignment_{col}", col, unique=True,
        postgresql_where=text("released_at IS NULL"), sqlite_where=text("released_at IS NULL"))
        for col in ("locker_id", "request_id"))


class RFIDEnrollmentSession(db.Model):
    __tablename__ = 'rfid_enrollment_sessions'
    id = db.Column(db.Integer, primary_key=True)
    user_id = fk('users')
    # Who opened the window: the account itself (self-enrolment) or the staff member
    # linking a card for this account from Accounts.
    actor_id = fk('users')
    # True when a staff member opened the window from Accounts (even for their own
    # row, where actor == user). Self-enrolment from the RFID page is False.
    staff_managed = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    locker_id = fk('lockers')
    status = db.Column(db.String(10), nullable=False, default='pending', server_default='pending')
    error_code = db.Column(db.String(40))
    failure_reason = db.Column(db.String(200))
    created_at = timestamp(False)
    expires_at = timestamp(False)
    completed_at = timestamp()
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'completed', 'failed', 'expired', 'cancelled')", name='rfid_enrollment_status'),
        Index('uq_pending_rfid_enrollment_locker', 'locker_id', unique=True,
              postgresql_where=text("status = 'pending'"), sqlite_where=text("status = 'pending'")),
        Index('ix_rfid_enrollment_user_id', 'user_id', 'id'),
    )


class AccessSession(Timestamps, db.Model):
    __tablename__ = "access_sessions"
    id = db.Column(db.Uuid, primary_key=True, default=uuid4)
    assignment_id = fk("locker_assignments")
    locker_id = fk("lockers")
    actor_id = fk("users")
    purpose = db.Column(enum(AccessPurpose), nullable=False)
    state = db.Column(enum(AccessState), nullable=False, default=AccessState.AUTHORIZED)
    authorization_deadline = timestamp(False)
    opened_at = timestamp()
    closed_at = timestamp()
    __table_args__ = (Index("uq_active_session_locker", "locker_id", unique=True,
        postgresql_where=text("state IN ('AUTHORIZED', 'OPENED')"),
        sqlite_where=text("state IN ('AUTHORIZED', 'OPENED')")),)


class DevicePresence(db.Model):
    __tablename__ = 'device_presence'
    device_id = db.Column(db.String(64), primary_key=True)
    last_heartbeat_at = timestamp(False)
    last_boot_at = timestamp()
    last_status_at = timestamp()
    fault = db.Column(db.Boolean)
    halted = db.Column(db.Boolean)


class LockerFaultClearance(db.Model):
    __tablename__ = 'locker_fault_clearances'
    device_id = db.Column(db.String(64), db.ForeignKey('device_presence.device_id', ondelete='CASCADE'), primary_key=True)
    locker_id = fk('lockers')
    requested_by_id = fk('users')
    token = db.Column(db.Uuid, nullable=False, default=uuid4)
    expires_at = timestamp(False)
    delivered_at = timestamp()


class LockerCommand(db.Model):
    __tablename__ = 'locker_commands'
    device_id = db.Column(db.String(64), db.ForeignKey('device_presence.device_id', ondelete='CASCADE'), primary_key=True)
    kind = db.Column(db.String(16), nullable=False)
    locker_id = fk('lockers')
    requested_by_id = fk('users')
    token = db.Column(db.Uuid, nullable=False, default=uuid4)
    grams = db.Column(db.Float)
    expires_at = timestamp(False)
    delivered_at = timestamp()


class DeviceEvent(db.Model):
    __tablename__ = "device_events"
    id = db.Column(db.Uuid, primary_key=True)
    device_id = db.Column(db.String(64), nullable=False)
    endpoint = db.Column(db.String(128), nullable=False)
    payload_fingerprint = db.Column(db.String(64), nullable=False)
    session_id = db.Column(db.Uuid, db.ForeignKey("access_sessions.id", ondelete="RESTRICT"))
    response = db.Column(json_type, nullable=False)
    response_status = db.Column(db.Integer, nullable=False)
    received_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)


class InventoryMovement(db.Model):
    __tablename__ = "inventory_movements"
    id = db.Column(db.Integer, primary_key=True)
    component_id = fk("components")
    request_id = fk("requests", True)
    request_item_id = fk("request_items", True)
    actor_id = fk("users", True)
    physical_delta = db.Column(db.Integer, nullable=False)
    reserved_delta = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(64), nullable=False)
    resulting_physical = db.Column(db.Integer, nullable=False)
    resulting_reserved = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)


class Loan(db.Model):
    __tablename__ = "loans"
    id = db.Column(db.Integer, primary_key=True)
    request_item_id = fk("request_items")
    student_id = fk("users")
    issued_quantity = db.Column(db.Integer, nullable=False)
    returned_quantity = db.Column(db.Integer, nullable=False, default=0)
    issued_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    __table_args__ = (UniqueConstraint("request_item_id"), CheckConstraint("issued_quantity > 0 AND returned_quantity >= 0 AND returned_quantity <= issued_quantity", name="valid_loan_quantities"))

    @property
    def outstanding_quantity(self):
        return self.issued_quantity - self.returned_quantity


class LoanReturn(db.Model):
    __tablename__ = "loan_returns"
    id = db.Column(db.Integer, primary_key=True)
    loan_id = fk("loans")
    quantity = db.Column(db.Integer, nullable=False)
    receiving_staff_id = fk("users")
    condition_note = db.Column(db.Text)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
    __table_args__ = (CheckConstraint("quantity > 0", name="return_positive"),)


class NotificationOutbox(db.Model):
    __tablename__ = "notification_outbox"
    id = db.Column(db.Integer, primary_key=True)
    event_key = db.Column(db.String(160), nullable=False, unique=True)
    recipient_user_id = fk("users")
    template = db.Column(db.String(80), nullable=False)
    payload = db.Column(json_type, nullable=False)
    state = db.Column(enum(NotificationState), nullable=False, default=NotificationState.PENDING)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    next_attempt_at = timestamp()
    lease_deadline = timestamp()
    sent_at = timestamp()
    sanitized_error = db.Column(db.String(255))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)


class AuditEvent(db.Model):
    __tablename__ = "audit_events"
    id = db.Column(db.Integer, primary_key=True)
    actor_id = fk("users", True)
    device_id = db.Column(db.String(64))
    action = db.Column(db.String(80), nullable=False)
    entity_type = db.Column(db.String(80), nullable=False)
    entity_reference = db.Column(db.String(80), nullable=False)
    previous_state = db.Column(db.String(64))
    new_state = db.Column(db.String(64))
    details = db.Column(json_type, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=now)
