"""Collect usage from ``claude -p --output-format json`` results.

A result object looks like::

    {"type": "result", "subtype": "success", "num_turns": 6,
     "session_id": "...", "total_cost_usd": 0.41,
     "usage": {"input_tokens": ..., "output_tokens": ...,
               "cache_read_input_tokens": ..., "cache_creation_input_tokens": ...},
     "modelUsage": {"claude-...": {"inputTokens": ..., "outputTokens": ...,
                                   "cacheReadInputTokens": ...,
                                   "cacheCreationInputTokens": ..., "costUSD": ...}}}

Files may hold one result (pretty-printed or not), or be logs with one result
per line, optionally behind a prefix such as a timestamp. Only the usage,
cost, turn count, session id and model names are read; ``result`` (the
model's answer) is ignored.
"""

from __future__ import annotations

import glob
import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

from ..ledger import Row
from ..timeutil import UTC, parse_ts

SOURCE = "claude-p"


def _num(d: dict[str, Any], *keys: str) -> int:
    for k in keys:
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return int(v)
    return 0


def _is_result(obj: object) -> bool:
    return (
        isinstance(obj, dict)
        and obj.get("type") == "result"
        and ("usage" in obj or "modelUsage" in obj)
    )


def iter_results(text: str) -> Iterator[tuple[dict[str, Any], datetime | None]]:
    """Yield ``(result, timestamp_prefix)`` for every result object in ``text``."""
    stripped = text.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        try:
            whole = json.loads(stripped)
        except ValueError:
            whole = None
        if whole is not None:
            items = whole if isinstance(whole, list) else [whole]
            for obj in items:
                if _is_result(obj):
                    yield obj, None
            return
    for line in text.splitlines():
        start = line.find("{")
        if start < 0:
            continue
        try:
            obj = json.loads(line[start:])
        except ValueError:
            continue
        if _is_result(obj):
            prefix_ts = parse_ts(line[:start].strip(" []|-\t")) if start else None
            yield obj, prefix_ts


def rows_from_result(
    obj: dict[str, Any], agent: str, at: datetime, repo: str | None = None
) -> list[Row]:
    """Turn one result object into ledger rows: one per model when ``modelUsage`` is there."""
    session = obj.get("session_id") if isinstance(obj.get("session_id"), str) else None
    turns = obj.get("num_turns") if isinstance(obj.get("num_turns"), int) else None
    total_cost = obj.get("total_cost_usd")
    total_cost = float(total_cost) if isinstance(total_cost, (int, float)) else None
    rows: list[Row] = []
    model_usage = obj.get("modelUsage")
    if isinstance(model_usage, dict) and model_usage:
        for i, (model, mu) in enumerate(sorted(model_usage.items())):
            if not isinstance(mu, dict):
                continue
            cost = mu.get("costUSD")
            rows.append(
                Row(
                    at=at,
                    agent=agent,
                    source=SOURCE,
                    model=str(model),
                    input_tokens=_num(mu, "inputTokens", "input_tokens"),
                    output_tokens=_num(mu, "outputTokens", "output_tokens"),
                    cache_read_tokens=_num(mu, "cacheReadInputTokens", "cache_read_input_tokens"),
                    cache_write_tokens=_num(
                        mu, "cacheCreationInputTokens", "cache_creation_input_tokens"
                    ),
                    repo=repo,
                    cost_usd=float(cost) if isinstance(cost, (int, float)) else None,
                    turns=turns if i == 0 else None,
                    session=session,
                )
            )
    if not rows:
        usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
        rows.append(
            Row(
                at=at,
                agent=agent,
                source=SOURCE,
                model=str(obj.get("model") or "unknown"),
                input_tokens=_num(usage, "input_tokens"),
                output_tokens=_num(usage, "output_tokens"),
                cache_read_tokens=_num(usage, "cache_read_input_tokens"),
                cache_write_tokens=_num(usage, "cache_creation_input_tokens"),
                repo=repo,
                cost_usd=total_cost,
                turns=turns,
                session=session,
            )
        )
    return rows


def collect_file(path: Path, agent: str, repo: str | None = None) -> list[Row]:
    """Rows for every result in one file. Undated results take the file's mtime."""
    text = path.read_text(encoding="utf-8", errors="replace")
    mtime = datetime.fromtimestamp(path.stat().st_mtime, UTC)
    rows: list[Row] = []
    for obj, prefix_ts in iter_results(text):
        at = parse_ts(obj.get("timestamp")) or prefix_ts or mtime
        rows.extend(rows_from_result(obj, agent, at, repo))
    return rows


def collect_claude_p(pattern: str, agent: str, repo: str | None = None) -> list[Row]:
    rows: list[Row] = []
    for name in sorted(glob.glob(str(Path(pattern).expanduser()), recursive=True)):
        p = Path(name)
        if p.is_file():
            rows.extend(collect_file(p, agent, repo))
    return rows
