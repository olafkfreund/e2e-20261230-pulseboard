"""UTC time helpers using the 'YYYY-MM-DDTHH:MM:SSZ' wire format."""

from datetime import UTC, datetime

_FMT = "%Y-%m-%dT%H:%M:%SZ"


def utcnow() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


def to_iso(dt: datetime) -> str:
    """Format a datetime as 'YYYY-MM-DDTHH:MM:SSZ' (naive is treated as UTC)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime(_FMT)


def utcnow_iso() -> str:
    return to_iso(utcnow())


def parse_iso(s: str) -> datetime:
    """Parse an ISO-8601 string into an aware UTC datetime (naive is treated as UTC)."""
    dt = datetime.fromisoformat(s.strip())
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
