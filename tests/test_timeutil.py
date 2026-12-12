from datetime import timedelta

import pytest

from agent_ledger.timeutil import iso, parse_budget, parse_duration, parse_since, parse_ts
from tests.conftest import utc


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("30m", timedelta(minutes=30)),
        ("5h", timedelta(hours=5)),
        ("7d", timedelta(days=7)),
        ("2w", timedelta(weeks=2)),
        ("1.5h", timedelta(minutes=90)),
        (" 10S ", timedelta(seconds=10)),
    ],
)
def test_parse_duration(text, expected):
    assert parse_duration(text) == expected


@pytest.mark.parametrize("bad", ["", "5", "h5", "5y", "five hours"])
def test_parse_duration_rejects(bad):
    with pytest.raises(ValueError):
        parse_duration(bad)


def test_parse_ts_variants():
    assert parse_ts("2026-01-10T09:00:05.000Z") == utc(2026, 1, 10, 9, 0, 5)
    assert parse_ts("2026-01-10T10:00:00+01:00") == utc(2026, 1, 10, 9, 0, 0)
    assert parse_ts("2026-01-10") == utc(2026, 1, 10)
    assert parse_ts("nope") is None
    assert parse_ts(None) is None
    assert parse_ts(12345) is None


def test_parse_since_duration_and_date():
    now = utc(2026, 1, 10, 12)
    assert parse_since("7d", now) == utc(2026, 1, 3, 12)
    assert parse_since("2026-01-01", now) == utc(2026, 1, 1)
    with pytest.raises(ValueError):
        parse_since("last tuesday", now)


def test_iso_is_utc_z():
    assert iso(utc(2026, 1, 10, 9, 0, 5)) == "2026-01-10T09:00:05Z"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("$20", ("usd", 20.0)),
        ("12.5usd", ("usd", 12.5)),
        ("7$", ("usd", 7.0)),
        ("5M", ("tokens", 5_000_000.0)),
        ("800k", ("tokens", 800_000.0)),
        ("1,200,000", ("tokens", 1_200_000.0)),
        ("2b", ("tokens", 2e9)),
        ("300ktokens", ("tokens", 300_000.0)),
    ],
)
def test_parse_budget(text, expected):
    assert parse_budget(text) == expected


def test_parse_budget_rejects():
    with pytest.raises(ValueError):
        parse_budget("lots")
