import json
from pathlib import Path

import pytest

from agent_ledger.cli import main
from agent_ledger.ledger import read_ledger
from tests.conftest import CLAUDE_P, PROJECTS


@pytest.fixture
def config(tmp_path: Path) -> Path:
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f"""
ledger = '{(tmp_path / "ledger.jsonl").as_posix()}'

[transcripts]
projects_dir = '{PROJECTS.as_posix()}'

[[transcripts.map]]
match = "*nightly-runs-*"
agent = "nightly-report"

[[transcripts.map]]
match = "*code-webapp"
agent = "interactive"
repo = "webapp"

[[claude_p]]
glob = '{(CLAUDE_P / "review-*.json").as_posix()}'
agent = "reviewer"

[prices.claude-haiku-5-5]
input = 1.0
output = 5.0

[budget]
limit = "$100"
window = "5h"
""",
        encoding="utf-8",
    )
    return cfg


def test_report_json(config, capsys):
    assert main(["--config", str(config), "report", "--since", "2026-01-01", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    agents = {ln["agent"]: ln for ln in data["lines"]}
    assert set(agents) == {"interactive", "nightly-report", "reviewer"}
    assert agents["reviewer"]["output_tokens"] == 3000
    assert agents["interactive"]["sessions"] == 1
    # Config price override is applied: haiku 10 in + 500 out + 1000 cache write.
    assert data["total"]["est_cost_usd"] > 0
    assert data["sources"] == {"ledger": 0, "transcript": 4, "claude-p": 2}


def test_report_table_and_html(config, tmp_path, capsys):
    out = tmp_path / "r.html"
    rc = main(
        [
            "--config",
            str(config),
            "report",
            "--since",
            "2026-01-01",
            "--by",
            "repo,model",
            "--html",
            str(out),
            "--no-transcripts",
        ]
    )
    assert rc == 0
    text = capsys.readouterr().out
    assert "TOTAL" in text and "not a bill" in text
    assert out.read_text(encoding="utf-8").startswith("<!doctype html>")


def test_report_bad_group(config, capsys):
    assert main(["--config", str(config), "report", "--by", "colour"]) == 2


def test_report_agent_filter_and_extra_claude_p(config, capsys):
    rc = main(
        [
            "--config",
            str(config),
            "report",
            "--since",
            "2026-01-01",
            "--json",
            "--no-transcripts",
            "--claude-p",
            f"nightly={(CLAUDE_P / '*.log').as_posix()}",
            "--agent",
            "nightly",
        ]
    )
    assert rc == 0
    data = json.loads(capsys.readouterr().out)
    assert [ln["agent"] for ln in data["lines"]] == ["nightly"]


def test_record_and_check(config, tmp_path, capsys):
    ledger = tmp_path / "ledger.jsonl"
    base = ["--config", str(config)]
    assert (
        main(
            [
                *base,
                "record",
                "reviewer",
                "--model",
                "claude-opus-5-5",
                "--output-tokens",
                "900000",
                "--note",
                "batch",
            ]
        )
        == 0
    )
    (row,) = list(read_ledger(ledger))
    assert row.output_tokens == 900_000 and row.note == "batch"

    common = ["--no-transcripts"]
    assert main([*base, "check", "--budget", "2M", *common]) == 0
    assert main([*base, "check", "--budget", "1M", *common]) == 1
    assert main([*base, "check", "--budget", "800k", *common]) == 2
    assert main([*base, "check", "--budget", "$10", "--window", "1h", *common]) == 2  # $18 est.
    assert main([*base, "check", *common]) == 0  # $100 budget from config
    assert main([*base, "check", "--budget", "1M", "--warn-at", "0.95", *common]) == 0
    assert main([*base, "check", "--budget", "lots", *common]) == 2
    err = capsys.readouterr().err
    assert "WARN" in err and "OVER" in err


def test_record_from_claude_p(config, tmp_path, capsys):
    rc = main(
        [
            "--config",
            str(config),
            "record",
            "reviewer",
            "--from-claude-p",
            str(CLAUDE_P / "review-01.json"),
            "--note",
            "PR 7",
        ]
    )
    assert rc == 0
    rows = list(read_ledger(tmp_path / "ledger.jsonl"))
    assert len(rows) == 2 and all(r.note == "PR 7" and r.source == "claude-p" for r in rows)


def test_check_without_budget(tmp_path, capsys, monkeypatch):
    empty = tmp_path / "empty.toml"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("AGENT_LEDGER_CONFIG", str(empty))
    assert main(["check", "--no-transcripts"]) == 2
    assert "no budget" in capsys.readouterr().err
    monkeypatch.setenv("AGENT_LEDGER_CONFIG", str(tmp_path / "missing.toml"))
    assert main(["check"]) == 2


def test_no_config_uses_defaults(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AGENT_LEDGER_CONFIG", raising=False)
    monkeypatch.setenv("AGENT_LEDGER_FILE", str(tmp_path / "l.jsonl"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    rc = main(["report", "--no-transcripts", "--json"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["lines"] == []


def test_example_config_parses():
    from agent_ledger.config import load_config

    cfg = load_config(Path(__file__).parent.parent / "examples" / "config.toml")
    assert [r.agent for r in cfg.project_rules] == ["reviewer", "nightly-report", None]
    assert cfg.project_rules[2].ignore
    assert [s.agent for s in cfg.claude_p] == ["reviewer", "nightly-report"]
    assert cfg.budget.limit == "$40" and cfg.budget.window == "5h"
    assert cfg.prices.lookup("claude-opus-5-5").cache_read == 0.20
