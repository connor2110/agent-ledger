import re
from datetime import timedelta

import pytest

from agent_ledger.check import OK, OVER, WARN, run_check
from agent_ledger.config import ClaudePSource, Config, ProjectRule
from agent_ledger.html_report import MAX_SERIES, render_html
from agent_ledger.ledger import Row, append_rows
from agent_ledger.pricing import Price, PriceTable
from agent_ledger.report import aggregate, format_table, human, metric_tokens
from agent_ledger.sources import gather
from tests.conftest import CLAUDE_P, PROJECTS, utc


def row(agent="a", model="claude-opus-5-5", day=10, **tokens):
    return Row(at=utc(2026, 1, day, 12), agent=agent, source="t", model=model, **tokens)


def test_price_lookup_longest_prefix():
    t = PriceTable()
    assert t.lookup("claude-opus-4-8").input == 5.0
    assert t.lookup("claude-opus-4-20250514").input == 15.0
    assert t.lookup("claude-opus-5-5").input == 4.0
    assert t.lookup("claude-opus-5").input == 5.0
    assert t.lookup("gpt-something") is None


def test_estimate_and_fallback():
    t = PriceTable()
    r = row(
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
    )
    assert t.estimate(r) == pytest.approx(4 + 20 + 5 + 0.2)
    unknown = Row(at=utc(2026, 1, 1), agent="a", source="t", model="mystery", cost_usd=0.3)
    assert t.estimate(unknown) == 0.3
    unknown.cost_usd = None
    assert t.estimate(unknown) is None


def test_price_overrides():
    t = PriceTable({}).with_overrides({"my-model": {"input": 2, "output": 8}})
    assert t.lookup("my-model-v2") == Price(2.0, 8.0, 2.5, 0.2)
    t2 = PriceTable().with_overrides({"claude-opus-5-5": {"output": 30}})
    assert t2.lookup("claude-opus-5-5") == Price(4.0, 30.0, 5.0, 0.2)


def test_aggregate_by_agent_and_day():
    rows = [
        row("a", input_tokens=10),
        row("a", day=11, output_tokens=5),
        row("b", output_tokens=1_000_000, model="claude-haiku-5-5"),
    ]
    lines, total = aggregate(rows, ["agent"], PriceTable())
    assert [ln.key for ln in lines] == [("b",), ("a",)]  # sorted by estimated cost
    assert total.input_tokens == 10 and total.output_tokens == 1_000_005
    days, _ = aggregate(rows, ["day"], PriceTable())
    assert [ln.key for ln in days] == [("2026-01-10",), ("2026-01-11",)]
    pairs, _ = aggregate(rows, ["agent", "model"], PriceTable())
    assert ("b", "claude-haiku-5-5") in [ln.key for ln in pairs]
    with pytest.raises(ValueError):
        aggregate(rows, ["colour"], PriceTable())


def test_format_table_has_total_and_marks_unpriced():
    rows = [row("a", input_tokens=1234567), row("b", model="mystery", output_tokens=1)]
    lines, total = aggregate(rows, ["agent"], PriceTable())
    out = format_table(lines, total, ["agent"])
    assert "1.23M" in out and "TOTAL" in out and "$" in out
    assert re.search(r"\$0\.00\*", out)  # b has no price and no cost_usd
    assert "1,234,567" in format_table(lines, total, ["agent"], raw=True)


def test_human():
    assert [human(x) for x in (950, 12_345, 4_560_000, 1.2e9)] == ["950", "12.3k", "4.56M", "1.20B"]


def test_metric_tokens():
    r = row(input_tokens=1, output_tokens=2, cache_read_tokens=4, cache_write_tokens=8)
    assert metric_tokens(r, "all") == 15
    assert metric_tokens(r, "uncached") == 11
    assert metric_tokens(r, "output") == 2


def test_gather_dedupes_sessions_by_source_priority(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    # The ledger holds an explicit row for session r1, which beats the claude -p file.
    append_rows(
        ledger,
        [
            Row(
                at=utc(2026, 1, 10, 12),
                agent="reviewer",
                source="record",
                session="r1",
                output_tokens=1,
            )
        ],
    )
    cfg = Config(
        ledger=ledger,
        projects_dir=PROJECTS,
        project_rules=[
            ProjectRule(match="*nightly-runs-*", agent="nightly-report"),
            ProjectRule(match="*code-webapp", agent="interactive"),
        ],
        claude_p=[
            ClaudePSource(glob=str(CLAUDE_P / "review-*.json"), agent="reviewer"),
            ClaudePSource(glob=str(CLAUDE_P / "*.log"), agent="nightly-report"),
        ],
    )
    g = gather(cfg)
    assert g.counts == {"ledger": 1, "transcript": 4, "claude-p": 4}
    # Dropped: two claude-p rows for r1, two transcript rows for s2.
    assert g.dropped_duplicates == 4
    by_session = {}
    for r in g.rows:
        by_session.setdefault(r.session, set()).add(r.source)
    assert by_session == {
        "r1": {"record"},
        "s1": {"transcript"},
        "s2": {"claude-p"},
        "s3": {"claude-p"},
    }


def test_gather_since_until(tmp_path):
    cfg = Config(
        ledger=tmp_path / "none.jsonl",
        transcripts_enabled=False,
        claude_p=[ClaudePSource(glob=str(CLAUDE_P / "*.log"), agent="n")],
    )
    g = gather(cfg, since=utc(2026, 1, 12), until=utc(2026, 1, 13))
    assert [r.session for r in g.rows] == ["s3"]


def test_check_statuses():
    rows = [row(output_tokens=700, cache_read_tokens=10_000)]
    t = PriceTable()
    assert run_check(rows, "tokens", 800, "5h", t).status == WARN
    assert run_check(rows, "tokens", 2000, "5h", t).status == OK
    assert run_check(rows, "tokens", 700, "5h", t).status == OVER
    assert run_check(rows, "tokens", 20_000, "5h", t, metric="all").status == OK
    res = run_check(rows, "usd", 0.01, "5h", t)
    assert res.status == OVER and "OVER" in res.message() and "$" in res.message()
    assert run_check([], "usd", 0, "5h", t).status == OVER


def test_html_is_standalone_and_labelled():
    rows = [
        row("reviewer", input_tokens=10, output_tokens=50_000),
        row("nightly-report", day=11, output_tokens=20_000),
        row("<script>", day=11, output_tokens=1),
    ]
    html = render_html(rows, PriceTable(), utc(2026, 1, 9), utc(2026, 1, 12))
    assert html.startswith("<!doctype html>")
    assert "<svg" in html and "<rect" in html
    assert "estimate" in html.lower() and "not billed per token" in html
    assert "&lt;script&gt;" in html and "<script>" not in html
    # Nothing external: no http(s) references, no src/href attributes.
    assert not re.search(r"https?://", html)
    assert not re.search(r"\b(src|href)=", html)
    # One x label per day in range.
    for d in ("09 Jan", "10 Jan", "11 Jan"):
        assert d in html


def test_html_folds_extra_agents_into_other():
    rows = [row(f"agent{i}", output_tokens=1000 * (i + 1)) for i in range(12)]
    html = render_html(rows, PriceTable(), utc(2026, 1, 10), utc(2026, 1, 11), metric="output")
    legend = re.findall(r'<span class="sw s(\d)">', html)
    assert len(legend) == MAX_SERIES
    assert "</span>Other<" in html and "</span>agent11<" in html
    assert "</span>agent0<" not in html
    assert "Tokens per day (output)" in html


def test_html_empty_range():
    html = render_html([], PriceTable(), utc(2026, 1, 10), utc(2026, 1, 10) + timedelta(days=1))
    assert "<svg" in html and "$0.00" in html
