"""Unit tests for SourceRegistry and get_registry().

Tests verify env-driven adapter enable/disable, warning logs for unimplemented
adapters, and that the registry is never cached across calls.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.config import Settings
from app.services.sources.kap import KapAdapter
from app.services.sources.registry import SourceRegistry, get_registry
from app.services.sources.sec_edgar import SecEdgarAdapter

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_settings(**overrides: object) -> Settings:
    """Return a Settings with required fields set and source flags overridable."""
    base: dict[str, object] = {
        "DATABASE_URL": "postgresql+asyncpg://u:p@h/d",
        "REDIS_URL": "redis://h:6379/0",
        "APP_SECRET_KEY": "x" * 64,
        "KAP_SCRAPING_ENABLED": False,
        "KAP_FIXTURE_MODE": False,
        "SEC_EDGAR_ENABLED": False,
        "SEC_USER_AGENT": None,
        "TCMB_EVDS_ENABLED": False,
        "TUIK_ENABLED": False,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[call-arg]


def _make_registry(settings: Settings, fixture_dir: Path | None = None) -> SourceRegistry:
    """Build a SourceRegistry from settings with a mock httpx client and session."""
    mock_client = AsyncMock(spec=httpx.AsyncClient)
    mock_session = MagicMock()
    return get_registry(
        settings=settings,
        http_client=mock_client,
        session=mock_session,
        fixture_dir=fixture_dir,
    )


# ---------------------------------------------------------------------------
# Registry -- empty when all flags off
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_registry_empty_when_all_flags_false() -> None:
    # Arrange
    settings = _make_settings(KAP_SCRAPING_ENABLED=False, KAP_FIXTURE_MODE=False)

    # Act
    registry = _make_registry(settings)

    # Assert
    assert registry.enabled_adapters() == []


# ---------------------------------------------------------------------------
# Registry -- KAP_SCRAPING_ENABLED
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_registry_includes_kap_when_kap_scraping_enabled() -> None:
    # Arrange
    settings = _make_settings(KAP_SCRAPING_ENABLED=True)

    # Act
    registry = _make_registry(settings)
    adapters = registry.enabled_adapters()

    # Assert
    assert len(adapters) == 1
    assert isinstance(adapters[0], KapAdapter)
    assert adapters[0].name == "kap"


# ---------------------------------------------------------------------------
# Registry -- KAP_FIXTURE_MODE auto-enables KAP with warning
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_registry_fixture_mode_auto_enables_kap_with_warning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    settings = _make_settings(KAP_FIXTURE_MODE=True, KAP_SCRAPING_ENABLED=False)

    warning_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def warning(self, event: str, **kwargs: object) -> None:
            warning_calls.append({"event": event, **kwargs})

        def info(self, *_args: object, **_kwargs: object) -> None:
            pass

    monkeypatch.setattr("app.services.sources.registry.logger", _CapturingLogger())

    # Act
    registry = _make_registry(settings)
    adapters = registry.enabled_adapters()

    # Assert -- adapter is enabled
    assert len(adapters) == 1
    assert isinstance(adapters[0], KapAdapter)

    # Assert -- warning was emitted
    assert any(call["event"] == "kap_scraping_enabled_by_fixture_mode" for call in warning_calls), (
        f"Expected kap_scraping_enabled_by_fixture_mode warning, got: {warning_calls}"
    )


# ---------------------------------------------------------------------------
# Registry -- unimplemented adapter warnings
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_registry_includes_sec_edgar_adapter_when_enabled_with_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- SEC_EDGAR_ENABLED=True with a valid SEC_USER_AGENT
    settings = _make_settings(
        SEC_EDGAR_ENABLED=True,
        SEC_USER_AGENT="TestApp contact@test.com",
        KAP_SCRAPING_ENABLED=False,
    )

    # Act
    registry = _make_registry(settings)
    adapters = registry.enabled_adapters()

    # Assert -- SecEdgarAdapter registered
    assert len(adapters) == 1
    assert isinstance(adapters[0], SecEdgarAdapter)
    assert adapters[0].name == "sec_edgar"


@pytest.mark.unit
def test_registry_logs_error_and_skips_sec_edgar_when_user_agent_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- SEC_EDGAR_ENABLED but no SEC_USER_AGENT
    settings = _make_settings(
        SEC_EDGAR_ENABLED=True,
        SEC_USER_AGENT=None,
        KAP_SCRAPING_ENABLED=False,
    )

    error_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def warning(self, event: str, **kwargs: object) -> None:
            pass

        def error(self, event: str, **kwargs: object) -> None:
            error_calls.append({"event": event, **kwargs})

        def info(self, *_args: object, **_kwargs: object) -> None:
            pass

    monkeypatch.setattr("app.services.sources.registry.logger", _CapturingLogger())

    # Act
    registry = _make_registry(settings)

    # Assert -- error logged
    assert any(call["event"] == "sec_edgar_user_agent_missing" for call in error_calls), (
        f"Expected sec_edgar_user_agent_missing error, got: {error_calls}"
    )

    # Assert -- adapter was NOT registered
    assert registry.enabled_adapters() == []


@pytest.mark.unit
def test_registry_logs_error_when_tcmb_enabled_without_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- TCMB_EVDS_ENABLED=True but no api key set
    settings = _make_settings(TCMB_EVDS_ENABLED=True, TCMB_EVDS_API_KEY=None)

    error_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def warning(self, *_args: object, **_kwargs: object) -> None:
            pass

        def info(self, *_args: object, **_kwargs: object) -> None:
            pass

        def error(self, event: str, **kwargs: object) -> None:
            error_calls.append({"event": event, **kwargs})

    monkeypatch.setattr("app.services.sources.registry.logger", _CapturingLogger())

    # Act
    registry = _make_registry(settings)

    # Assert -- error emitted for missing API key; adapter not registered
    assert any(call["event"] == "tcmb_evds_api_key_missing" for call in error_calls), (
        f"Expected tcmb_evds_api_key_missing error, got: {error_calls}"
    )
    assert registry.enabled_adapters() == []


@pytest.mark.unit
def test_registry_warns_on_unimplemented_tuik(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    settings = _make_settings(TUIK_ENABLED=True)

    warning_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def warning(self, event: str, **kwargs: object) -> None:
            warning_calls.append({"event": event, **kwargs})

        def info(self, *_args: object, **_kwargs: object) -> None:
            pass

    monkeypatch.setattr("app.services.sources.registry.logger", _CapturingLogger())

    # Act
    registry = _make_registry(settings)

    # Assert
    assert any(
        call["event"] == "source_adapter_enabled_but_not_implemented"
        and call.get("source") == "tuik"
        for call in warning_calls
    ), f"Expected tuik warning, got: {warning_calls}"
    assert registry.enabled_adapters() == []


# ---------------------------------------------------------------------------
# Registry.get()
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_registry_get_returns_adapter_by_name() -> None:
    # Arrange
    settings = _make_settings(KAP_SCRAPING_ENABLED=True)
    registry = _make_registry(settings)

    # Act
    adapter = registry.get("kap")

    # Assert
    assert adapter is not None
    assert isinstance(adapter, KapAdapter)
    assert adapter.name == "kap"


@pytest.mark.unit
def test_registry_get_returns_none_for_unknown_source() -> None:
    # Arrange
    settings = _make_settings(KAP_SCRAPING_ENABLED=True)
    registry = _make_registry(settings)

    # Act
    adapter = registry.get("bloomberg")

    # Assert
    assert adapter is None


@pytest.mark.unit
def test_registry_get_returns_none_when_no_adapters_enabled() -> None:
    # Arrange
    settings = _make_settings()
    registry = _make_registry(settings)

    # Act
    adapter = registry.get("kap")

    # Assert
    assert adapter is None


# ---------------------------------------------------------------------------
# get_registry -- not cached (singleton guard)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_registry_not_cached_across_calls() -> None:
    # Arrange
    settings = _make_settings(KAP_SCRAPING_ENABLED=True)

    # Act -- two separate calls
    registry_a = _make_registry(settings)
    registry_b = _make_registry(settings)

    # Assert -- different instances (not a singleton)
    assert registry_a is not registry_b
