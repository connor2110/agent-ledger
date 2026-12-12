"""Aggregate rows into a report table."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from .ledger import Row
from .pricing import PriceTable
from .timeutil import day_of

GROUP_KEYS = ("agent", "day", "model", "repo", "source")

# Which token counts make up each metric (used by `check` and the chart).
METRICS = {
    "all": ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"),
    "uncached": ("input_tokens", "output_tokens", "cache_write_tokens"),
    "output": ("output_tokens",),
}


def metric_tokens(row: Row, metric: str) -> int:
    return sum(getattr(row, f) for f in METRICS[metric])


def group_value(row: Row, key: str) -> str:
    if key == "agent":
        return row.agent
    if key == "day":
        return day_of(row.at).isoformat()
    if key == "model":
        return row.model
    if key == "repo":
        return row.repo or "-"
    if key == "source":
        return row.source
    raise ValueError(f"unknown group key {key!r}; use one of {', '.join(GROUP_KEYS)}")


@dataclass
class Line:
    key: tuple[str, ...]
    rows: int = 0
    sessions: set[str] = field(default_factory=set)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    est_cost_usd: float = 0.0
    unpriced_rows: int = 0

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
        )

    def add(self, row: Row, prices: PriceTable) -> None:
        self.rows += 1
        if row.session:
            self.sessions.add(row.session)
        self.input_tokens += row.input_tokens
        self.output_tokens += row.output_tokens
        self.cache_read_tokens += row.cache_read_tokens
        self.cache_write_tokens += row.cache_write_tokens
        cost = prices.estimate(row)
        if cost is None:
            self.unpriced_rows += 1
        else:
            self.est_cost_usd += cost

    def to_dict(self, keys: Sequence[str]) -> dict[str, object]:
        d: dict[str, object] = dict(zip(keys, self.key, strict=True))
        d.update(
            rows=self.rows,
            sessions=len(self.sessions),
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cache_read_tokens=self.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens,
            total_tokens=self.total_tokens,
            est_cost_usd=round(self.est_cost_usd, 4),
        )
        return d


def aggregate(
    rows: Iterable[Row], by: Sequence[str], prices: PriceTable
) -> tuple[list[Line], Line]:
    """Group rows; returns lines sorted by estimated cost (days chronologically) and a total."""
    for k in by:
        if k not in GROUP_KEYS:
            raise ValueError(f"unknown group key {k!r}; use one of {', '.join(GROUP_KEYS)}")
    lines: dict[tuple[str, ...], Line] = {}
    total = Line(key=("TOTAL",))
    for row in rows:
        key = tuple(group_value(row, k) for k in by)
        line = lines.get(key)
        if line is None:
            line = lines[key] = Line(key=key)
        line.add(row, prices)
        total.add(row, prices)
    out = list(lines.values())
    if list(by) == ["day"]:
        out.sort(key=lambda ln: ln.key)
    else:
        out.sort(key=lambda ln: (-ln.est_cost_usd, -ln.total_tokens, ln.key))
    return out, total


def human(n: float) -> str:
    """Compact token count: 950, 12.3k, 4.56M, 1.20B."""
    n = float(n)
    for div, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if abs(n) >= div:
            v = n / div
            return f"{v:.2f}{suffix}" if v < 10 else f"{v:.1f}{suffix}"
    return f"{int(n)}"


def money(x: float) -> str:
    return f"${x:,.2f}"


def format_table(lines: list[Line], total: Line, by: Sequence[str], raw: bool = False) -> str:
    fmt = (lambda n: f"{n:,}") if raw else human
    headers = [*by, "sessions", "input", "output", "cache write", "cache read", "total", "est. $"]
    body: list[list[str]] = []
    for ln in [*lines, total]:
        key = list(ln.key) if ln is not total else ["TOTAL"] + [""] * (len(by) - 1)
        body.append(
            [
                *key,
                str(len(ln.sessions)),
                fmt(ln.input_tokens),
                fmt(ln.output_tokens),
                fmt(ln.cache_write_tokens),
                fmt(ln.cache_read_tokens),
                fmt(ln.total_tokens),
                money(ln.est_cost_usd) + ("*" if ln.unpriced_rows else ""),
            ]
        )
    widths = [max(len(h), *(len(r[i]) for r in body)) for i, h in enumerate(headers)]
    nkeys = len(by)

    def render(cells: list[str]) -> str:
        parts = [
            c.ljust(w) if i < nkeys else c.rjust(w)
            for i, (c, w) in enumerate(zip(cells, widths, strict=True))
        ]
        return "  ".join(parts).rstrip()

    out = [render(headers), "  ".join("-" * w for w in widths)]
    out += [render(r) for r in body[:-1]]
    out.append("  ".join("-" * w for w in widths))
    out.append(render(body[-1]))
    return "\n".join(out)
