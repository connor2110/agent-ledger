"""The ledger: an append-only JSONL file of usage rows, and ``record()``."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ._lock import exclusive_lock
from .timeutil import iso, now_utc, parse_ts

DEFAULT_LEDGER = Path("~/.agent-ledger/ledger.jsonl")
TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
OPTIONAL_FIELDS = ("repo", "cost_usd", "turns", "note", "session")


@dataclass
class Row:
    """One usage record. Token counts are integers; optional fields may be None."""

    at: datetime
    agent: str
    source: str
    model: str = "unknown"
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    repo: str | None = None
    cost_usd: float | None = None
    turns: int | None = None
    note: str | None = None
    session: str | None = None
    extra: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "at": iso(self.at),
            "agent": self.agent,
            "source": self.source,
            "model": self.model,
        }
        for name in TOKEN_FIELDS:
            d[name] = int(getattr(self, name))
        for name in OPTIONAL_FIELDS:
            value = getattr(self, name)
            if value is not None:
                d[name] = value
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Row:
        at = parse_ts(d.get("at"))
        if at is None:
            raise ValueError("row has no valid 'at' timestamp")
        agent = d.get("agent")
        if not isinstance(agent, str) or not agent:
            raise ValueError("row has no 'agent'")
        known = {"at", "agent", "source", "model", *TOKEN_FIELDS, *OPTIONAL_FIELDS}
        cost = d.get("cost_usd")
        turns = d.get("turns")
        return cls(
            at=at,
            agent=agent,
            source=str(d.get("source") or "ledger"),
            model=str(d.get("model") or "unknown"),
            **{name: _int(d.get(name)) for name in TOKEN_FIELDS},
            repo=d.get("repo") if isinstance(d.get("repo"), str) else None,
            cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
            turns=int(turns) if isinstance(turns, (int, float)) else None,
            note=d.get("note") if isinstance(d.get("note"), str) else None,
            session=d.get("session") if isinstance(d.get("session"), str) else None,
            extra={k: v for k, v in d.items() if k not in known},
        )


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    return 0


def default_ledger_path() -> Path:
    env = os.environ.get("AGENT_LEDGER_FILE")
    return Path(env).expanduser() if env else DEFAULT_LEDGER.expanduser()


def append_rows(path: Path | str, rows: Iterable[Row], timeout: float = 10.0) -> int:
    """Append rows to the ledger under an exclusive lock. Returns the number written."""
    p = Path(path).expanduser()
    lines = [json.dumps(r.to_dict(), separators=(",", ":"), ensure_ascii=False) for r in rows]
    if not lines:
        return 0
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    p.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_lock(p, timeout=timeout):
        # A crashed writer may have left a partial last line; start on a fresh line.
        needs_newline = False
        if p.exists() and p.stat().st_size > 0:
            with open(p, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                needs_newline = fh.read(1) != b"\n"
        with open(p, "ab") as fh:
            if needs_newline:
                fh.write(b"\n")
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
    return len(lines)


def record(
    agent: str,
    *,
    model: str = "unknown",
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    source: str = "record",
    repo: str | None = None,
    cost_usd: float | None = None,
    turns: int | None = None,
    note: str | None = None,
    session: str | None = None,
    at: datetime | None = None,
    path: Path | str | None = None,
) -> Row:
    """Append one usage row to the ledger and return it.

    ``path`` defaults to ``$AGENT_LEDGER_FILE`` or ``~/.agent-ledger/ledger.jsonl``.
    Safe to call from several processes at once.
    """
    row = Row(
        at=at or now_utc(),
        agent=agent,
        source=source,
        model=model,
        input_tokens=int(input_tokens),
        output_tokens=int(output_tokens),
        cache_read_tokens=int(cache_read_tokens),
        cache_write_tokens=int(cache_write_tokens),
        repo=repo,
        cost_usd=cost_usd,
        turns=turns,
        note=note,
        session=session,
    )
    append_rows(path if path is not None else default_ledger_path(), [row])
    return row


def read_ledger(path: Path | str, errors: list[str] | None = None) -> Iterator[Row]:
    """Yield rows from a ledger file, skipping (and optionally reporting) bad lines."""
    p = Path(path).expanduser()
    if not p.exists():
        return
    with open(p, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                if not isinstance(d, dict):
                    raise ValueError("not an object")
                yield Row.from_dict(d)
            except ValueError as exc:
                if errors is not None:
                    errors.append(f"{p.name}:{lineno}: {exc}")
