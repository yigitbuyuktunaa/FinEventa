"""Unit tests for the TUiK placeholder adapter (Sprint 3 PR-8)."""

from unittest.mock import MagicMock

import pytest

from app.services.sources.tuik import TuikAdapter


@pytest.mark.unit
def test_adapter_name_is_tuik() -> None:
    assert TuikAdapter.name == "tuik"


@pytest.mark.unit
async def test_fetch_latest_returns_empty_list_when_called() -> None:
    adapter = TuikAdapter()
    result = await adapter.fetch_latest()
    assert result == []


@pytest.mark.unit
async def test_fetch_latest_logs_placeholder_warning_when_called(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warning_spy = MagicMock()
    monkeypatch.setattr("app.services.sources.tuik.logger.warning", warning_spy)

    adapter = TuikAdapter()
    await adapter.fetch_latest()

    warning_spy.assert_called_once()
    assert warning_spy.call_args.args[0] == "tuik_adapter_placeholder"


@pytest.mark.unit
async def test_fetch_latest_respects_limit_param_signature_when_called() -> None:
    # Contract: SourceAdapter.fetch_latest accepts `limit` kwarg. Placeholder
    # must keep the signature so the worker can call it uniformly.
    adapter = TuikAdapter()
    result = await adapter.fetch_latest(limit=10)
    assert result == []
