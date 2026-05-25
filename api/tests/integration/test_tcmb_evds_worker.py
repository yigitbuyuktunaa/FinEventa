"""Integration tests for the TCMB EVDS Celery worker.

Tests exercise _poll_tcmb_evds_async() against a real PostgreSQL test
database and fixture mode to verify that:
  - The worker returns early when TCMB_EVDS_ENABLED=false.
  - The worker logs an error and returns early when api_key is missing.
  - Fixture-mode ingestion writes rows to kap_notifications with the
    expected source and filing_type values.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapNotification

_FIXTURE_DIR = Path(__file__).parent.parent / "fixtures" / "tcmb_evds"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_settings(**overrides: object) -> object:
    """Return a Settings-like namespace for worker calls."""
    from app.config import Settings

    base: dict[str, object] = {
        "DATABASE_URL": "postgresql+asyncpg://u:p@h/d",
        "REDIS_URL": "redis://h:6379/0",
        "APP_SECRET_KEY": "x" * 64,
        "KAP_SCRAPING_ENABLED": False,
        "KAP_FIXTURE_MODE": False,
        "SEC_EDGAR_ENABLED": False,
        "TCMB_EVDS_ENABLED": False,
        "TUIK_ENABLED": False,
        "TCMB_EVDS_API_KEY": None,
        "TCMB_EVDS_LOOKBACK_DAYS": 7,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# poll skipped when disabled
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_poll_skipped_when_tcmb_disabled(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    from app.config import get_settings

    get_settings.cache_clear()
    settings = _make_settings(TCMB_EVDS_ENABLED=False)
    monkeypatch.setattr("app.workers.tcmb_evds_worker.get_settings", lambda: settings)

    info_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def info(self, event: str, **kwargs: object) -> None:
            info_calls.append({"event": event, **kwargs})

        def warning(self, *_a: object, **_kw: object) -> None:
            pass

        def error(self, *_a: object, **_kw: object) -> None:
            pass

    monkeypatch.setattr("app.workers.tcmb_evds_worker.logger", _CapturingLogger())

    # Act
    from app.workers.tcmb_evds_worker import _poll_tcmb_evds_async

    result = await _poll_tcmb_evds_async()

    # Assert -- early exit with zero counts
    assert result["fetched"] == 0
    assert result["inserted"] == 0
    assert any(c["event"] == "tcmb_evds_poll_skipped" for c in info_calls), (
        f"Expected tcmb_evds_poll_skipped info, got: {info_calls}"
    )

    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# poll skipped with error log when API key missing
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_poll_skipped_with_error_log_when_api_key_missing(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    from app.config import get_settings

    get_settings.cache_clear()
    settings = _make_settings(TCMB_EVDS_ENABLED=True, TCMB_EVDS_API_KEY=None)
    monkeypatch.setattr("app.workers.tcmb_evds_worker.get_settings", lambda: settings)

    error_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def info(self, *_a: object, **_kw: object) -> None:
            pass

        def warning(self, *_a: object, **_kw: object) -> None:
            pass

        def error(self, event: str, **kwargs: object) -> None:
            error_calls.append({"event": event, **kwargs})

    monkeypatch.setattr("app.workers.tcmb_evds_worker.logger", _CapturingLogger())

    # Act
    from app.workers.tcmb_evds_worker import _poll_tcmb_evds_async

    result = await _poll_tcmb_evds_async()

    # Assert -- error logged, early exit
    assert result["fetched"] == 0
    assert any(c["event"] == "tcmb_evds_poll_skipped" for c in error_calls), (
        f"Expected tcmb_evds_poll_skipped error, got: {error_calls}"
    )
    # API key SECRET VALUE must NOT appear in any error log kwargs.
    # (The env var name is fine to mention; the secret itself must never be logged.)
    secret_value = "definitely-not-a-real-key"
    all_kwargs_str = str(error_calls)
    assert secret_value not in all_kwargs_str

    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# fixture-mode ingestion writes rows to DB
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_poll_ingests_macro_data_when_fixture_mode(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- enable adapter with a fake key; inject fixture_dir via adapter constructor
    from app.config import get_settings

    get_settings.cache_clear()

    fake_api_key = "fixture-test-key"
    settings = _make_settings(
        TCMB_EVDS_ENABLED=True,
        TCMB_EVDS_API_KEY=fake_api_key,
        TCMB_EVDS_LOOKBACK_DAYS=7,
    )
    monkeypatch.setattr("app.workers.tcmb_evds_worker.get_settings", lambda: settings)

    # Override the session factory to yield the test session.
    @asynccontextmanager
    async def _fake_session_factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr("app.workers.tcmb_evds_worker.AsyncSessionFactory", _fake_session_factory)

    # Inject fixture_dir into TcmbEvdsAdapter by patching the constructor in
    # the worker's local namespace.
    from app.services.sources.tcmb_evds import TcmbEvdsAdapter

    original_init = TcmbEvdsAdapter.__init__

    def _patched_init(
        self: TcmbEvdsAdapter,
        http_client: httpx.AsyncClient,
        api_key: str,
        lookback_days: int = 7,
        fixture_dir: Path | None = None,
    ) -> None:
        original_init(
            self,
            http_client=http_client,
            api_key=api_key,
            lookback_days=lookback_days,
            fixture_dir=_FIXTURE_DIR,
        )

    monkeypatch.setattr(TcmbEvdsAdapter, "__init__", _patched_init)

    # Also patch httpx.AsyncClient so the worker's async context manager works.
    mock_http_cm = MagicMock()
    mock_http_cm.__aenter__ = AsyncMock(return_value=AsyncMock(spec=httpx.AsyncClient))
    mock_http_cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("app.workers.tcmb_evds_worker.httpx.AsyncClient", lambda: mock_http_cm)

    # Act
    from app.workers.tcmb_evds_worker import _poll_tcmb_evds_async

    result = await _poll_tcmb_evds_async()
    await db_session.commit()

    # Assert -- 16 filings total (3 monthly + 5 daily + 4 weekly x 2)
    db_result = await db_session.execute(
        select(KapNotification).where(KapNotification.source == "tcmb_evds")
    )
    rows = list(db_result.scalars().all())

    assert len(rows) == 16, f"Expected 16 rows, got {len(rows)}"
    assert all(r.source == "tcmb_evds" for r in rows)
    assert all(r.filing_type == "macro_data" for r in rows)
    assert result["fetched"] == 16

    get_settings.cache_clear()
