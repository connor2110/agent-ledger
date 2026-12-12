"""Collect usage from Claude Code session transcripts.

Claude Code writes one JSONL file per session under
``~/.claude/projects/<project>/<session>.jsonl``, and subagent transcripts
under ``<project>/<session>/subagents/*.jsonl``. Assistant entries carry
``message.usage`` and ``message.model``.

Privacy: only ``type``, ``timestamp``, ``requestId``, ``message.id``,
``message.model`` and ``message.usage`` are looked at. Lines that do not
contain a usage block are skipped before being parsed, and nothing else from
a transcript is kept, returned or written anywhere.

One API response can be logged as several entries (one per content block),
each repeating the same usage; entries are de-duplicated by message id.
"""

from __future__ import annotations

import fnmatch
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from ..config import ProjectRule
from ..ledger import Row
from ..timeutil import UTC, day_of, parse_ts

SOURCE = "transcript"
_SKIP_MODELS = {"<synthetic>"}


def default_agent_name(folder: str, home: Path | None = None) -> str:
    """Turn a project folder name into a readable agent name.

    Claude Code names the folder after the working directory with every
    non-alphanumeric character replaced by ``-``. The home-directory prefix
    is dropped so ``C--Users-me-code-site`` becomes ``code-site``.
    """
    home = home or Path.home()
    prefix = re.sub(r"[^A-Za-z0-9]", "-", str(home)).strip("-").lower()
    name = folder.strip("-")
    low = name.lower()
    if prefix and (low == prefix or low.startswith(prefix + "-")):
        name = name[len(prefix) :]
    name = name.strip("-")
    return name or "home"


def resolve_project(
    folder: str, rules: Iterable[ProjectRule], home: Path | None = None
) -> tuple[str, str | None] | None:
    """Return ``(agent, repo)`` for a project folder, or None if it is ignored."""
    for rule in rules:
        if fnmatch.fnmatchcase(folder, rule.match):
            if rule.ignore:
                return None
            return (rule.agent or default_agent_name(folder, home), rule.repo)
    return (default_agent_name(folder, home), None)


@dataclass
class _Usage:
    at: datetime
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int


def _num(d: dict[str, Any], key: str) -> int:
    v = d.get(key)
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def iter_usage(path: Path) -> Iterator[tuple[str, _Usage]]:
    """Yield ``(dedupe_key, usage)`` for each assistant usage entry in a transcript."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for n, line in enumerate(fh):
            if '"usage"' not in line or '"assistant"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or entry.get("type") != "assistant":
                continue
            msg = entry.get("message")
            if not isinstance(msg, dict):
                continue
            usage = msg.get("usage")
            model = msg.get("model")
            at = parse_ts(entry.get("timestamp"))
            if not isinstance(usage, dict) or at is None:
                continue
            if not isinstance(model, str) or model in _SKIP_MODELS:
                continue
            msg_id = msg.get("id")
            req_id = entry.get("requestId")
            key = f"{msg_id}|{req_id}" if msg_id or req_id else f"line{n}"
            yield (
                key,
                _Usage(
                    at=at,
                    model=model,
                    input_tokens=_num(usage, "input_tokens"),
                    output_tokens=_num(usage, "output_tokens"),
                    cache_read_tokens=_num(usage, "cache_read_input_tokens"),
                    cache_write_tokens=_num(usage, "cache_creation_input_tokens"),
                ),
            )


@dataclass
class _Bucket:
    at: datetime
    calls: int = 0
    tokens: list[int] = field(default_factory=lambda: [0, 0, 0, 0])


def session_files(projects_dir: Path) -> Iterator[tuple[str, str, Path]]:
    """Yield ``(project_folder, session_id, file)`` for sessions and their subagents."""
    if not projects_dir.is_dir():
        return
    for project in sorted(p for p in projects_dir.iterdir() if p.is_dir()):
        for f in sorted(project.glob("*.jsonl")):
            yield project.name, f.stem, f
        for f in sorted(project.glob("*/subagents/*.jsonl")):
            yield project.name, f.parent.parent.name, f


def collect_transcripts(
    projects_dir: Path,
    rules: Iterable[ProjectRule] = (),
    since: datetime | None = None,
    until: datetime | None = None,
    home: Path | None = None,
) -> list[Row]:
    """Roll transcript usage up to one row per (session, model, UTC day).

    Splitting by day keeps daily charts honest for sessions that run past
    midnight. ``turns`` on these rows counts API responses, not user turns.
    """
    rules = list(rules)
    buckets: dict[tuple[str, str, str, date], _Bucket] = {}
    meta: dict[str, tuple[str, str | None]] = {}
    seen: set[str] = set()
    for folder, session, path in session_files(projects_dir):
        resolved = resolve_project(folder, rules, home)
        if resolved is None:
            continue
        if since is not None:
            try:
                mtime = datetime.fromtimestamp(path.stat().st_mtime, UTC)
            except OSError:
                continue
            if mtime < since:
                continue
        meta[folder] = resolved
        for key, u in iter_usage(path):
            if key in seen:
                continue
            seen.add(key)
            if since is not None and u.at < since:
                continue
            if until is not None and u.at >= until:
                continue
            bk = (folder, session, u.model, day_of(u.at))
            b = buckets.get(bk)
            if b is None:
                b = buckets[bk] = _Bucket(at=u.at)
            b.at = max(b.at, u.at)
            b.calls += 1
            for i, v in enumerate(
                (u.input_tokens, u.output_tokens, u.cache_read_tokens, u.cache_write_tokens)
            ):
                b.tokens[i] += v
    rows = []
    for (folder, session, model, _day), b in buckets.items():
        agent, repo = meta[folder]
        rows.append(
            Row(
                at=b.at,
                agent=agent,
                source=SOURCE,
                model=model,
                input_tokens=b.tokens[0],
                output_tokens=b.tokens[1],
                cache_read_tokens=b.tokens[2],
                cache_write_tokens=b.tokens[3],
                repo=repo,
                turns=b.calls,
                session=session,
            )
        )
    rows.sort(key=lambda r: r.at)
    return rows
