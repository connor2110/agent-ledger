"""Estimated list-price cost from a per-model price table.

These are *estimates*. Usage on a Claude subscription is not billed per token;
the figure answers "what would this have cost at API list prices", which is a
useful common unit for comparing agents. Prices are USD per million tokens.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .ledger import Row

PRICES_AS_OF = "2026-11"


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_write: float
    cache_read: float


def _p(inp: float, out: float, cache_read: float | None = None) -> Price:
    # Cache writes at the 5-minute rate (1.25x input); reads at 0.1x unless stated.
    return Price(inp, out, inp * 1.25, cache_read if cache_read is not None else inp * 0.1)


# Matched by longest prefix of the model id, so "claude-opus-4-8" beats "claude-opus-4".
DEFAULT_PRICES: dict[str, Price] = {
    "claude-fable-5-2": _p(8.0, 40.0, 0.20),
    "claude-fable-5-1": _p(10.0, 50.0),
    "claude-fable-5": _p(10.0, 50.0),
    "claude-opus-5-5": _p(4.0, 20.0, 0.20),
    "claude-opus-5": _p(5.0, 25.0),
    "claude-opus-4-8": _p(5.0, 25.0),
    "claude-opus-4-7": _p(5.0, 25.0),
    "claude-opus-4-6": _p(5.0, 25.0),
    "claude-opus-4-5": _p(5.0, 25.0),
    "claude-opus-4": _p(15.0, 75.0),
    "claude-sonnet-5-5": _p(2.0, 10.0, 0.10),
    "claude-sonnet-5": _p(2.0, 10.0),
    "claude-sonnet-4": _p(3.0, 15.0),
    "claude-haiku-5-5": _p(0.10, 0.50),
    "claude-haiku-4-5": _p(1.0, 5.0),
}


class PriceTable:
    def __init__(self, prices: Mapping[str, Price] | None = None) -> None:
        self.prices: dict[str, Price] = dict(DEFAULT_PRICES if prices is None else prices)

    def with_overrides(self, overrides: Mapping[str, Mapping[str, float]]) -> PriceTable:
        """Return a table with entries added or replaced from config.

        A partial override (e.g. only ``input``) derives the missing fields
        the same way the defaults do.
        """
        merged = dict(self.prices)
        for model, spec in overrides.items():
            base = merged.get(model)
            inp = float(spec.get("input", base.input if base else 0.0))
            merged[model] = Price(
                input=inp,
                output=float(spec.get("output", base.output if base else 0.0)),
                cache_write=float(
                    spec.get("cache_write", base.cache_write if base else inp * 1.25)
                ),
                cache_read=float(spec.get("cache_read", base.cache_read if base else inp * 0.1)),
            )
        return PriceTable(merged)

    def lookup(self, model: str) -> Price | None:
        best: str | None = None
        for key in self.prices:
            if model.startswith(key) and (best is None or len(key) > len(best)):
                best = key
        return self.prices[best] if best is not None else None

    def estimate(self, row: Row) -> float | None:
        """Estimated list-price USD for a row.

        Falls back to the row's own ``cost_usd`` (for example the figure
        ``claude -p`` reports) when the model is not in the table.
        """
        price = self.lookup(row.model)
        if price is None:
            return row.cost_usd
        return (
            row.input_tokens * price.input
            + row.output_tokens * price.output
            + row.cache_write_tokens * price.cache_write
            + row.cache_read_tokens * price.cache_read
        ) / 1_000_000
