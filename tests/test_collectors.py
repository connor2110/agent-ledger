from pathlib import Path

from agent_ledger.collectors.claude_p import collect_claude_p, collect_file, iter_results
from agent_ledger.collectors.transcripts import (
    collect_transcripts,
    default_agent_name,
    resolve_project,
)
from agent_ledger.config import ProjectRule
from tests.conftest import CLAUDE_P, FAKE_HOME, PROJECTS, utc


def _by(rows, **match):
    return [r for r in rows if all(getattr(r, k) == v for k, v in match.items())]


def test_default_agent_name_strips_home_prefix():
    assert default_agent_name("home-user-code-webapp", FAKE_HOME) == "code-webapp"
    assert default_agent_name("-home-user-code-webapp", FAKE_HOME) == "code-webapp"
    assert default_agent_name("home-user", FAKE_HOME) == "home"
    assert default_agent_name("home-username-x", FAKE_HOME) == "home-username-x"
    assert default_agent_name("C--Users-sam-proj", Path("C:/Users/sam")) == "proj"


def test_resolve_project_rules():
    rules = [
        ProjectRule(match="*-scratch*", ignore=True),
        ProjectRule(match="*nightly-runs-*", agent="nightly-report", repo="reports"),
    ]
    assert resolve_project("home-user-scratch", rules, FAKE_HOME) is None
    assert resolve_project("home-user-nightly-runs-2026-01-10", rules, FAKE_HOME) == (
        "nightly-report",
        "reports",
    )
    assert resolve_project("home-user-code-webapp", rules, FAKE_HOME) == ("code-webapp", None)


def test_transcripts_roll_up_per_session_model_day():
    rows = collect_transcripts(PROJECTS, home=FAKE_HOME)
    web = _by(rows, agent="code-webapp")
    assert {(r.session, r.model) for r in web} == {
        ("s1", "claude-opus-5-5"),
        ("s1", "claude-sonnet-5-5"),  # subagent rolled into its parent session
    }
    (opus,) = _by(web, model="claude-opus-5-5")
    # msg_1 is logged twice with the same usage and counts once; <synthetic> is skipped.
    assert (opus.input_tokens, opus.output_tokens) == (15, 150)
    assert (opus.cache_read_tokens, opus.cache_write_tokens) == (3000, 200)
    assert opus.turns == 2
    assert opus.at == utc(2026, 1, 10, 9, 1, 10)
    assert opus.source == "transcript"
    (sonnet,) = _by(web, model="claude-sonnet-5-5")
    assert (sonnet.input_tokens, sonnet.output_tokens, sonnet.cache_write_tokens) == (
        1000,
        300,
        4000,
    )


def test_transcripts_split_at_midnight_and_map_agent():
    rules = [ProjectRule(match="*nightly-runs-*", agent="nightly-report")]
    rows = _by(collect_transcripts(PROJECTS, rules, home=FAKE_HOME), agent="nightly-report")
    assert sorted((r.at.date().isoformat(), r.output_tokens) for r in rows) == [
        ("2026-01-10", 1000),
        ("2026-01-11", 2000),
    ]


def test_transcripts_since_until_filter_messages():
    rows = collect_transcripts(
        PROJECTS, since=utc(2026, 1, 10, 9, 1), until=utc(2026, 1, 11), home=FAKE_HOME
    )
    # Note: since filters by file mtime too, which is recent for fixtures.
    assert sum(r.output_tokens for r in rows) == 50 + 300 + 1000


def test_transcripts_never_return_content():
    rows = collect_transcripts(PROJECTS, home=FAKE_HOME)
    dumped = repr([r.to_dict() for r in rows]) + repr([r.extra for r in rows])
    assert "fixture" not in dumped


def test_missing_projects_dir(tmp_path: Path):
    assert collect_transcripts(tmp_path / "nope") == []


def test_claude_p_json_file_one_row_per_model():
    rows = collect_file(CLAUDE_P / "review-01.json", "reviewer", repo="example-repo")
    assert [r.model for r in rows] == ["claude-haiku-5-5", "claude-opus-5-5"]
    haiku, opus = rows
    assert (opus.output_tokens, opus.cache_read_tokens, opus.cost_usd) == (2500, 50000, 0.45)
    assert haiku.cache_write_tokens == 1000
    assert [r.turns for r in rows] == [7, None]  # turns counted once
    assert {r.session for r in rows} == {"r1"}
    assert all(r.at == utc(2026, 1, 10, 12) and r.repo == "example-repo" for r in rows)
    assert "fixture" not in repr([r.to_dict() for r in rows])


def test_claude_p_log_with_timestamp_prefix():
    rows = collect_file(CLAUDE_P / "nightly.log", "nightly-report")
    assert [(r.session, r.at, r.model, r.turns) for r in rows] == [
        ("s2", utc(2026, 1, 11, 0, 15), "unknown", 3),
        ("s3", utc(2026, 1, 12, 0, 15), "unknown", 2),
    ]
    assert rows[0].cost_usd == 0.07
    assert rows[1].cache_write_tokens == 50


def test_claude_p_glob():
    rows = collect_claude_p(str(CLAUDE_P / "*"), "x")
    assert len(rows) == 4


def test_iter_results_ignores_non_results():
    text = '{"type":"system","usage":{}}\n[1,2\n{"type":"result","usage":{"output_tokens":1}}'
    assert len(list(iter_results(text))) == 1
    (only,) = iter_results('[{"type":"result","usage":{}}, {"type":"x"}]')
    assert only[1] is None


def test_claude_p_undated_result_uses_mtime(tmp_path: Path):
    f = tmp_path / "r.json"
    f.write_text('{"type":"result","usage":{"output_tokens":9}}', encoding="utf-8")
    (row,) = collect_file(f, "a")
    assert row.output_tokens == 9 and row.model == "unknown"
    assert abs(row.at.timestamp() - f.stat().st_mtime) < 1
