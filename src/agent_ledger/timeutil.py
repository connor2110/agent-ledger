"""Small helpers for durations, timestamps and budget strings."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhdw])\s*$", re.IGNORECASE)
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def now_utc() -> datetime:
    return datetime.now(UTC)


def parse_duration(text: str) -> timedelta:
    """Parse ``30m``, ``5h``, ``7d``, ``2w`` into a timedelta."""
    m = _DURATION.match(text)
    if not m:
        raise ValueError(f"not a duration: {text!r} (use e.g. 30m, 5h, 7d, 2w)")
    return timedelta(seconds=float(m.group(1)) * _UNIT_SECONDS[m.group(2).lower()])


def parse_ts(value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp (``Z`` suffix allowed). Naive values are UTC."""
    if not isinstance(value, str) or not value:
        return None
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_since(text: str, now: datetime | None = None) -> datetime:
    """``7d`` means seven days before now; an ISO date or datetime is taken as is."""
    now = now or now_utc()
    try:
        return now - parse_duration(text)
    except ValueError:
        pass
    dt = parse_ts(text)
    if dt is None:
        raise ValueError(f"not a duration or ISO date: {text!r}")
    return dt


def iso(dt: datetime) -> str:
    """UTC ISO-8601 with a ``Z`` suffix, second precision."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def day_of(dt: datetime) -> date:
    return dt.astimezone(UTC).date()


_TOKEN_SUFFIX = {"": 1, "k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def parse_budget(text: str) -> tuple[str, float]:
    """Parse a budget string.

    ``$20``, ``20usd`` or ``20$`` -> ``("usd", 20.0)``;
    ``5M``, ``500k``, ``1200000`` -> ``("tokens", 5_000_000.0)``.
    """
    t = text.strip().lower().replace(",", "").replace("_", "")
    if t.startswith("$"):
        return "usd", float(t[1:])
    if t.endswith("usd"):
        return "usd", float(t[:-3])
    if t.endswith("$"):
        return "usd", float(t[:-1])
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([kmb]?)(?:tokens?)?$", t)
    if not m:
        raise ValueError(f"not a budget: {text!r} (use e.g. 5M, 800k or $20)")
    return "tokens", float(m.group(1)) * _TOKEN_SUFFIX[m.group(2)]
