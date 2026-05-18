"""Unit tests for operational CLI scripts."""

import pytest

from scripts.initial_backfill import _date_range
from scripts.initial_backfill import parse_args as parse_backfill_args
from scripts.reprocess import parse_args as parse_reprocess_args


@pytest.mark.unit
def test_reprocess_parse_args_accepts_id() -> None:
    args = parse_reprocess_args(["--id", "123"])
    assert args.notification_id == 123
    assert args.limit == 100


@pytest.mark.unit
def test_reprocess_parse_args_requires_id_or_status() -> None:
    with pytest.raises(SystemExit):
        parse_reprocess_args([])


@pytest.mark.unit
def test_reprocess_parse_args_rejects_limit_above_cap() -> None:
    with pytest.raises(SystemExit):
        parse_reprocess_args(["--status", "failed", "--limit", "501"])


@pytest.mark.unit
def test_backfill_date_range_is_inclusive() -> None:
    args = parse_backfill_args(["--tickers", "AKBNK", "--from", "2026-05-01", "--to", "2026-05-03"])
    days = _date_range(args.from_date, args.to_date)
    assert [day.isoformat() for day in days] == ["2026-05-01", "2026-05-02", "2026-05-03"]


@pytest.mark.unit
def test_backfill_parse_args_rejects_reversed_dates() -> None:
    with pytest.raises(SystemExit):
        parse_backfill_args(["--from", "2026-05-03", "--to", "2026-05-01"])
