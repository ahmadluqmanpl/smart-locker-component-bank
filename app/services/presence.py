"""UTC presence and freshness rules shared by the staff UI and workflows."""
from datetime import timedelta, timezone

STALE_AFTER = timedelta(seconds=45)


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def fresh(timestamp, clock):
    return timestamp is not None and clock - utc(timestamp) <= STALE_AFTER


def display(presence, clock):
    seen = presence.last_heartbeat_at if presence else None
    boot = presence.last_boot_at if presence else None
    seconds = max(0, int((clock - utc(seen)).total_seconds())) if seen else None
    if seconds is None:
        last_seen = 'Never connected'
    else:
        age = f'{seconds}s' if seconds < 60 else f'{seconds // 60}m' if seconds < 3600 else f'{seconds // 3600}h' if seconds < 86400 else f'{seconds // 86400}d'
        last_seen = f'Last seen {age} ago'
    online = fresh(seen, clock)
    return dict(device_id=presence.device_id if presence else None, online=online,
                status='Online' if online else 'Offline', last_seen=last_seen,
                last_heartbeat_at=utc(seen).isoformat() if seen else None,
                last_boot_at=utc(boot).isoformat() if boot else None,
                fault=presence.fault if presence else None, halted=presence.halted if presence else None)
