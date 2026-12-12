"""Configuration, read from a TOML file.

Lookup order: ``--config PATH``, ``$AGENT_LEDGER_CONFIG``,
``~/.agent-ledger/config.toml``. Every setting has a default, so no file is needed.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .ledger import default_ledger_path
from .pricing import PriceTable

DEFAULT_CONFIG = Path("~/.agent-ledger/config.toml")


@dataclass
class ProjectRule:
    """Maps transcript project folders (glob on the folder name) to an agent."""

    match: str
    agent: str | None = None
    repo: str | None = None
    ignore: bool = False


@dataclass
class ClaudePSource:
    """Files holding ``claude -p --output-format json`` results for one agent."""

    glob: str
    agent: str
    repo: str | None = None


@dataclass
class Budget:
    limit: str | None = None  # e.g. "5M" or "$40"
    window: str = "5h"
    warn_at: float = 0.8
    metric: str = "uncached"


@dataclass
class Config:
    ledger: Path = field(default_factory=default_ledger_path)
    transcripts_enabled: bool = True
    projects_dir: Path = field(default_factory=lambda: Path("~/.claude/projects").expanduser())
    project_rules: list[ProjectRule] = field(default_factory=list)
    claude_p: list[ClaudePSource] = field(default_factory=list)
    prices: PriceTable = field(default_factory=PriceTable)
    budget: Budget = field(default_factory=Budget)
    source_path: Path | None = None


def _path(value: Any) -> Path:
    return Path(os.path.expandvars(str(value))).expanduser()


def config_from_dict(data: dict[str, Any], source_path: Path | None = None) -> Config:
    cfg = Config(source_path=source_path)
    if "ledger" in data:
        cfg.ledger = _path(data["ledger"])
    tr = data.get("transcripts", {})
    cfg.transcripts_enabled = bool(tr.get("enabled", True))
    if "projects_dir" in tr:
        cfg.projects_dir = _path(tr["projects_dir"])
    for rule in tr.get("map", []):
        cfg.project_rules.append(
            ProjectRule(
                match=str(rule["match"]),
                agent=rule.get("agent"),
                repo=rule.get("repo"),
                ignore=bool(rule.get("ignore", False)),
            )
        )
    for src in data.get("claude_p", []):
        cfg.claude_p.append(
            ClaudePSource(glob=str(src["glob"]), agent=str(src["agent"]), repo=src.get("repo"))
        )
    if "prices" in data:
        cfg.prices = PriceTable().with_overrides(data["prices"])
    b = data.get("budget", {})
    cfg.budget = Budget(
        limit=str(b["limit"]) if "limit" in b else None,
        window=str(b.get("window", "5h")),
        warn_at=float(b.get("warn_at", 0.8)),
        metric=str(b.get("metric", "uncached")),
    )
    return cfg


def load_config(path: str | Path | None = None) -> Config:
    if path is None:
        env = os.environ.get("AGENT_LEDGER_CONFIG")
        candidate = _path(env) if env else DEFAULT_CONFIG.expanduser()
        if not candidate.exists():
            if env:
                raise FileNotFoundError(f"config not found: {candidate}")
            return Config()
        path = candidate
    p = _path(path)
    with open(p, "rb") as fh:
        return config_from_dict(tomllib.load(fh), source_path=p)
