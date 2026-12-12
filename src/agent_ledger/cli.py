"""Command-line interface: ``agent-ledger report | check | record``."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__
from .check import run_check
from .collectors.claude_p import collect_file
from .config import ClaudePSource, Config, load_config
from .html_report import render_html
from .ledger import append_rows, record
from .report import GROUP_KEYS, METRICS, aggregate, format_table
from .sources import gather
from .timeutil import now_utc, parse_budget, parse_duration, parse_since


def _claude_p_arg(text: str) -> ClaudePSource:
    agent, sep, pattern = text.partition("=")
    if not sep or not agent or not pattern:
        raise argparse.ArgumentTypeError("use AGENT=GLOB, e.g. reviewer=logs/*.json")
    return ClaudePSource(glob=pattern, agent=agent)


def _add_source_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("sources")
    g.add_argument("--ledger", type=Path, help="ledger file (default from config)")
    g.add_argument("--no-ledger", action="store_true", help="skip the ledger file")
    g.add_argument("--projects-dir", type=Path, help="Claude Code projects folder")
    g.add_argument("--no-transcripts", action="store_true", help="skip Claude Code transcripts")
    g.add_argument(
        "--claude-p",
        type=_claude_p_arg,
        action="append",
        metavar="AGENT=GLOB",
        help="claude -p JSON results or logs for an agent (repeatable)",
    )
    g.add_argument("--agent", action="append", help="only these agents (repeatable)")


def _gather(args: argparse.Namespace, cfg: Config, since, until):
    if args.projects_dir:
        cfg.projects_dir = args.projects_dir.expanduser()
    g = gather(
        cfg,
        since=since,
        until=until,
        use_ledger=not args.no_ledger,
        use_transcripts=False if args.no_transcripts else None,
        extra_claude_p=args.claude_p,
        ledger_path=args.ledger,
    )
    if args.agent:
        wanted = set(args.agent)
        g.rows = [r for r in g.rows if r.agent in wanted]
    for w in g.warnings[:5]:
        print(f"warning: skipped bad ledger line {w}", file=sys.stderr)
    return g


def cmd_report(args: argparse.Namespace, cfg: Config) -> int:
    until = now_utc()
    since = parse_since(args.since, until)
    by = [k.strip() for k in args.by.split(",") if k.strip()]
    for k in by:
        if k not in GROUP_KEYS:
            print(f"error: --by {k!r}: use one of {', '.join(GROUP_KEYS)}", file=sys.stderr)
            return 2
    g = _gather(args, cfg, since, until)
    lines, total = aggregate(g.rows, by, cfg.prices)
    if args.json:
        print(
            json.dumps(
                {
                    "since": since.isoformat(),
                    "until": until.isoformat(),
                    "by": by,
                    "lines": [ln.to_dict(by) for ln in lines],
                    "total": total.to_dict(["total"]),
                    "sources": g.counts,
                    "estimate_note": "est_cost_usd is an estimate at API list prices",
                },
                indent=2,
            )
        )
    else:
        src = ", ".join(f"{k} {v}" for k, v in g.counts.items()) or "none"
        print(f"Usage since {since:%Y-%m-%d %H:%M} UTC  (rows from: {src})")
        if g.dropped_duplicates:
            print(f"({g.dropped_duplicates} rows dropped: same session seen in a better source)")
        print()
        print(format_table(lines, total, by, raw=args.raw))
        print()
        print("est. $ = estimated cost at API list prices, not a bill: subscription usage")
        print("is not charged per token. * = some rows had no price for their model.")
    if args.html:
        html = render_html(g.rows, cfg.prices, since, until, metric=args.chart, title=args.title)
        Path(args.html).write_text(html, encoding="utf-8")
        print(f"wrote {args.html}", file=sys.stderr)
    return 0


def cmd_check(args: argparse.Namespace, cfg: Config) -> int:
    budget = args.budget or cfg.budget.limit
    if not budget:
        print("error: no budget: pass --budget or set [budget] limit in config", file=sys.stderr)
        return 2
    try:
        unit, limit = parse_budget(budget)
        window = args.window or cfg.budget.window
        until = now_utc()
        since = until - parse_duration(window)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    g = _gather(args, cfg, since, until)
    res = run_check(
        g.rows,
        unit,
        limit,
        window,
        cfg.prices,
        warn_at=args.warn_at if args.warn_at is not None else cfg.budget.warn_at,
        metric=args.metric or cfg.budget.metric,
    )
    print(res.message(), file=sys.stderr if res.status else sys.stdout)
    return res.status


def cmd_record(args: argparse.Namespace, cfg: Config) -> int:
    path = args.ledger or cfg.ledger
    if args.from_claude_p:
        rows = []
        for f in args.from_claude_p:
            rows += collect_file(Path(f), args.agent_name, args.repo)
        if args.note:
            for r in rows:
                r.note = args.note
        n = append_rows(path, rows)
        print(f"recorded {n} row(s) to {path}")
        return 0 if n else 1
    record(
        args.agent_name,
        model=args.model,
        input_tokens=args.input_tokens,
        output_tokens=args.output_tokens,
        cache_read_tokens=args.cache_read_tokens,
        cache_write_tokens=args.cache_write_tokens,
        source=args.source,
        repo=args.repo,
        cost_usd=args.cost_usd,
        turns=args.turns,
        note=args.note,
        session=args.session,
        path=path,
    )
    print(f"recorded 1 row to {path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="agent-ledger",
        description="Who used what: a usage ledger for AI agents sharing one Claude plan.",
    )
    p.add_argument("--version", action="version", version=f"agent-ledger {__version__}")
    p.add_argument("--config", type=Path, help="TOML config (default ~/.agent-ledger/config.toml)")
    sub = p.add_subparsers(dest="command", required=True)

    r = sub.add_parser("report", help="usage table (and optional HTML report)")
    r.add_argument("--since", default="7d", help="7d, 24h, 2w or an ISO date (default 7d)")
    r.add_argument("--by", default="agent", help=f"group by one or more of {','.join(GROUP_KEYS)}")
    r.add_argument("--html", metavar="OUT.html", help="also write a standalone HTML report")
    r.add_argument(
        "--chart",
        default="cost",
        choices=["cost", *METRICS],
        help="what the HTML chart shows (default: estimated cost)",
    )
    r.add_argument("--title", default="Agent usage", help="HTML report title")
    r.add_argument("--json", action="store_true", help="print JSON instead of a table")
    r.add_argument("--raw", action="store_true", help="exact token counts instead of 1.2M")
    _add_source_args(r)
    r.set_defaults(func=cmd_report)

    c = sub.add_parser(
        "check",
        help="exit non-zero when usage in a window nears a budget",
        description="Exit 0 = OK, 1 = at or above --warn-at of the budget, 2 = over budget "
        "(or a usage error).",
    )
    c.add_argument("--budget", help="token budget (5M, 800k) or dollars ($40)")
    c.add_argument("--window", help="look-back window, e.g. 5h (default from config, else 5h)")
    c.add_argument("--warn-at", type=float, help="warn at this fraction of the budget (0.8)")
    c.add_argument(
        "--metric",
        choices=list(METRICS),
        help="which tokens count against a token budget (default: uncached = "
        "input + output + cache writes)",
    )
    _add_source_args(c)
    c.set_defaults(func=cmd_check)

    w = sub.add_parser("record", help="append a row to the ledger")
    w.add_argument("agent_name", metavar="AGENT")
    w.add_argument("--from-claude-p", nargs="+", metavar="FILE", help="claude -p JSON output")
    w.add_argument("--model", default="unknown")
    w.add_argument("--input-tokens", type=int, default=0)
    w.add_argument("--output-tokens", type=int, default=0)
    w.add_argument("--cache-read-tokens", type=int, default=0)
    w.add_argument("--cache-write-tokens", type=int, default=0)
    w.add_argument("--source", default="record")
    w.add_argument("--repo")
    w.add_argument("--cost-usd", type=float)
    w.add_argument("--turns", type=int)
    w.add_argument("--note")
    w.add_argument("--session")
    w.add_argument("--ledger", type=Path, help="ledger file (default from config)")
    w.set_defaults(func=cmd_record)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
        return int(args.func(args, cfg))
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
