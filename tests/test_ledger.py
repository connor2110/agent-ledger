import json
import multiprocessing as mp
from pathlib import Path

from agent_ledger import Row, append_rows, read_ledger, record
from agent_ledger.ledger import default_ledger_path
from tests.conftest import utc


def test_record_roundtrip(ledger_path: Path):
    row = record(
        "reviewer",
        model="claude-opus-5-5",
        input_tokens=10,
        output_tokens=20,
        cache_read_tokens=30,
        cache_write_tokens=40,
        repo="example-repo",
        turns=3,
        cost_usd=0.12,
        note="PR 12",
        session="abc",
        at=utc(2026, 1, 10, 9),
        path=ledger_path,
    )
    (back,) = list(read_ledger(ledger_path))
    assert back == row
    assert back.total_tokens == 100


def test_optional_fields_omitted(ledger_path: Path):
    record("nightly-report", at=utc(2026, 1, 10), path=ledger_path)
    d = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert d == {
        "at": "2026-01-10T00:00:00Z",
        "agent": "nightly-report",
        "source": "record",
        "model": "unknown",
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
    }


def test_bad_lines_are_skipped_and_reported(ledger_path: Path):
    ledger_path.write_text(
        "\n".join(
            [
                '{"at":"2026-01-10T00:00:00Z","agent":"a","input_tokens":5}',
                "not json",
                '{"agent":"no-time"}',
                '{"at":"2026-01-10T00:00:00Z"}',
                "[1,2]",
                "",
                '{"at":"2026-01-11T00:00:00Z","agent":"b","output_tokens":-3,"x":1}',
            ]
        ),
        encoding="utf-8",
    )
    errors: list[str] = []
    rows = list(read_ledger(ledger_path, errors=errors))
    assert [r.agent for r in rows] == ["a", "b"]
    assert rows[0].input_tokens == 5
    assert rows[1].output_tokens == 0  # negative counts are clamped
    assert rows[1].extra == {"x": 1}  # unknown fields survive in extra
    assert len(errors) == 4


def test_missing_ledger_reads_empty(tmp_path: Path):
    assert list(read_ledger(tmp_path / "nope.jsonl")) == []


def test_append_after_partial_line_starts_fresh_line(ledger_path: Path):
    ledger_path.write_bytes(b'{"at":"2026-01-10T00:00:00Z","agent":"a"}\n{"at":"2026-01-1')
    append_rows(ledger_path, [Row(at=utc(2026, 1, 12), agent="c", source="t")])
    errors: list[str] = []
    rows = list(read_ledger(ledger_path, errors=errors))
    assert [r.agent for r in rows] == ["a", "c"]
    assert len(errors) == 1


def test_default_path_from_env(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("AGENT_LEDGER_FILE", str(tmp_path / "x.jsonl"))
    assert default_ledger_path() == tmp_path / "x.jsonl"
    record("a", at=utc(2026, 1, 1))
    assert (tmp_path / "x.jsonl").exists()


def _writer(path: str, agent: str, n: int) -> None:
    for i in range(n):
        record(agent, input_tokens=i, note="x" * 200, path=path)


def test_concurrent_writers_do_not_interleave(ledger_path: Path):
    n, agents = 40, ["w1", "w2", "w3"]
    ctx = mp.get_context("spawn")
    procs = [ctx.Process(target=_writer, args=(str(ledger_path), a, n)) for a in agents]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0
    errors: list[str] = []
    rows = list(read_ledger(ledger_path, errors=errors))
    assert errors == []
    assert len(rows) == n * len(agents)
    for a in agents:
        assert sorted(r.input_tokens for r in rows if r.agent == a) == list(range(n))
