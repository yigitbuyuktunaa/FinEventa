"""Unit tests for operational CLI scripts."""

import pytest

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
