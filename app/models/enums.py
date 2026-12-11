from enum import Enum


class Role(str, Enum):
    STUDENT = "student"
    LECTURER = "lecturer"
    STAFF = "staff"


class ItemType(str, Enum):
    CONSUMABLE = "consumable"
    BORROW_ONLY = "borrow_only"


class RequestStatus(str, Enum):
    PENDING_APPROVAL = "PENDING_APPROVAL"
    REJECTED = "REJECTED"
    APPROVED_PENDING_PACKING = "APPROVED_PENDING_PACKING"
    LOADING_IN_PROGRESS = "LOADING_IN_PROGRESS"
    READY_FOR_COLLECTION = "READY_FOR_COLLECTION"
    COLLECTED = "COLLECTED"
    EXPIRED_UNCLAIMED = "EXPIRED_UNCLAIMED"


class LockerState(str, Enum):
    AVAILABLE = "AVAILABLE"
    RESERVED_FOR_LOADING = "RESERVED_FOR_LOADING"
    OCCUPIED = "OCCUPIED"
    OCCUPIED_EXPIRED = "OCCUPIED_EXPIRED"


class DoorState(str, Enum):
    UNKNOWN = "UNKNOWN"
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class AccessPurpose(str, Enum):
    LOAD = "LOAD"
    COLLECT = "COLLECT"
    CLEAR_EXPIRED = "CLEAR_EXPIRED"


class AccessState(str, Enum):
    AUTHORIZED = "AUTHORIZED"
    OPENED = "OPENED"
    COMPLETED = "COMPLETED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class NotificationState(str, Enum):
    PENDING = "PENDING"
    SENDING = "SENDING"
    SENT = "SENT"
    FAILED = "FAILED"
