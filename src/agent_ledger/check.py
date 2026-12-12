"""Budget check: is usage in the recent window close to a limit?"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .ledger import Row
from .pricing import PriceTable
from .report import human, metric_tokens, money

OK, WARN, OVER = 0, 1, 2


@dataclass
class CheckResult:
    status: int
    used: float
    limit: float
    unit: str  # "tokens" or "usd"
    window: str
    metric: str
    rows: int

    @property
    def fraction(self) -> float:
        return self.used / self.limit if self.limit > 0 else float("inf")

    def message(self) -> str:
        fmt = money if self.unit == "usd" else human
        what = "estimated cost" if self.unit == "usd" else f"{self.metric} tokens"
        label = {OK: "OK", WARN: "WARN", OVER: "OVER"}[self.status]
        return (
            f"{label}: {what} in the last {self.window}: {fmt(self.used)} of {fmt(self.limit)} "
            f"({self.fraction:.0%}, {self.rows} rows)"
        )


def run_check(
    rows: Sequence[Row],
    unit: str,
    limit: float,
    window: str,
    prices: PriceTable,
    warn_at: float = 0.8,
    metric: str = "uncached",
) -> CheckResult:
    if unit == "usd":
        used = sum(prices.estimate(r) or 0.0 for r in rows)
    else:
        used = float(sum(metric_tokens(r, metric) for r in rows))
    frac = used / limit if limit > 0 else float("inf")
    status = OVER if frac >= 1.0 else WARN if frac >= warn_at else OK
    return CheckResult(status, used, limit, unit, window, metric, len(rows))
