"""Time helpers."""
from datetime import datetime, timezone


def _system_now():
    return datetime.now(timezone.utc)


_source = _system_now


def now():
    """The current moment as an aware datetime."""
    return _source()


def stamp(moment):
    """An aware moment as UTC text."""
    if moment.tzinfo is None:
        raise ValueError("moment must be timezone-aware")
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
