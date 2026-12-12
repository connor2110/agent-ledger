"""Gather rows from every configured source and de-duplicate across them."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .collectors.claude_p import collect_claude_p
from .collectors.transcripts import collect_transcripts
from .config import ClaudePSource, Config
from .ledger import Row, read_ledger

# When the same session shows up in more than one source, the most explicit wins:
# a row someone recorded on purpose, then a claude -p result, then the transcript.
PRIORITY = {"ledger": 3, "claude-p": 2, "transcript": 1}


@dataclass
class Gathered:
    rows: list[Row]
    counts: dict[str, int] = field(default_factory=dict)
    dropped_duplicates: int = 0
    warnings: list[str] = field(default_factory=list)


def dedupe_sessions(tagged: list[tuple[str, Row]]) -> tuple[list[Row], int]:
    best: dict[str, int] = {}
    for origin, row in tagged:
        if row.session:
            best[row.session] = max(best.get(row.session, 0), PRIORITY[origin])
    kept: list[Row] = []
    dropped = 0
    for origin, row in tagged:
        if row.session and PRIORITY[origin] < best[row.session]:
            dropped += 1
            continue
        kept.append(row)
    return kept, dropped


def gather(
    cfg: Config,
    since: datetime | None = None,
    until: datetime | None = None,
    use_ledger: bool = True,
    use_transcripts: bool | None = None,
    extra_claude_p: list[ClaudePSource] | None = None,
    ledger_path: Path | None = None,
) -> Gathered:
    tagged: list[tuple[str, Row]] = []
    warnings: list[str] = []
    counts: dict[str, int] = {}

    def keep(row: Row) -> bool:
        return (since is None or row.at >= since) and (until is None or row.at < until)

    if use_ledger:
        path = ledger_path or cfg.ledger
        rows = [r for r in read_ledger(path, errors=warnings) if keep(r)]
        counts["ledger"] = len(rows)
        tagged += [("ledger", r) for r in rows]

    if use_transcripts if use_transcripts is not None else cfg.transcripts_enabled:
        rows = collect_transcripts(cfg.projects_dir, cfg.project_rules, since=since, until=until)
        counts["transcript"] = len(rows)
        tagged += [("transcript", r) for r in rows]

    n = 0
    for src in [*cfg.claude_p, *(extra_claude_p or [])]:
        rows = [r for r in collect_claude_p(src.glob, src.agent, src.repo) if keep(r)]
        n += len(rows)
        tagged += [("claude-p", r) for r in rows]
    if n or cfg.claude_p or extra_claude_p:
        counts["claude-p"] = n

    rows, dropped = dedupe_sessions(tagged)
    rows.sort(key=lambda r: r.at)
    return Gathered(rows=rows, counts=counts, dropped_duplicates=dropped, warnings=warnings)
