"""Integration tests for scraper worker with registry-based adapter dispatch.

Tests exercise run_polling_loop() with max_iterations=1 against a real
PostgreSQL test database and fixture mode to verify that:
  - The worker is idle when no adapters are enabled.
  - The worker ingests KAP rows when fixture mode is active.
  - Unimplemented adapter flags emit the correct warning log.

The kap_notifications table requires companies as FK (ON DELETE SET NULL).
We seed the tickers that appear in the fixture file before each test.

Test naming convention: test_<subject>_<expected_outcome>_when_<condition>
"""

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KapNotification
from app.db.repositories.companies import CompanyRepository

# Tickers that appear in the JSON fixture.
_FIXTURE_TICKERS = ["AKBNK", "THYAO", "EREGL", "GARAN", "BIMAS"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _seed_companies(session: AsyncSession) -> None:
    """Insert the companies referenced by the fixture notifications."""
    repo = CompanyRepository(session)
    for ticker in _FIXTURE_TICKERS:
        await repo.upsert(
            ticker=ticker,
            name=f"{ticker} Test Company",
            sector="Finance",
            market="BIST100",
        )
    await session.commit()


def _make_settings(**overrides: object) -> object:
    """Return a Settings-like namespace for get_registry() calls."""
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
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# Idle when no adapters enabled
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_worker_idle_when_no_adapters_enabled(
    db_session: AsyncSession,
    kap_fixture_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- disable all adapters; fixture mode off
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("KAP_SCRAPING_ENABLED", "false")
    monkeypatch.setenv("KAP_FIXTURE_MODE", "false")
    monkeypatch.setenv("SEC_EDGAR_ENABLED", "false")
    monkeypatch.setenv("TCMB_EVDS_ENABLED", "false")
    monkeypatch.setenv("TUIK_ENABLED", "false")

    idle_logged: list[str] = []

    class _CapturingLogger:
        def info(self, event: str, **_kwargs: object) -> None:
            idle_logged.append(event)

        def warning(self, *_a: object, **_kw: object) -> None:
            pass

        def error(self, *_a: object, **_kw: object) -> None:
            pass

    monkeypatch.setattr("app.workers.scraper_worker.get_logger", lambda _: _CapturingLogger())

    # Patch _resolve_fixture_dir so the worker does not accidentally activate
    # fixture mode via the env var the previous test may have set.
    monkeypatch.setattr("app.workers.scraper_worker._resolve_fixture_dir", lambda: None)

    # Act
    from app.workers.scraper_worker import run_polling_loop

    await run_polling_loop(interval_seconds=0, max_iterations=1)

    # Assert -- DB has no rows
    result = await db_session.execute(select(KapNotification))
    rows = list(result.scalars().all())
    assert rows == []

    # Assert -- idle log was emitted
    assert "scraper_worker_idle" in idle_logged, f"Expected scraper_worker_idle in {idle_logged}"

    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# KAP adapter runs when fixture mode active
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_worker_runs_kap_adapter_when_fixture_mode(
    db_session: AsyncSession,
    kap_fixture_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    await _seed_companies(db_session)

    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("KAP_FIXTURE_MODE", "true")
    monkeypatch.setenv("KAP_SCRAPING_ENABLED", "false")

    # Point worker's fixture dir to the real fixture directory.
    monkeypatch.setattr("app.workers.scraper_worker._resolve_fixture_dir", lambda: kap_fixture_dir)

    # Also patch get_settings so registry sees KAP_FIXTURE_MODE=True.
    settings = _make_settings(KAP_FIXTURE_MODE=True, KAP_SCRAPING_ENABLED=False)
    monkeypatch.setattr("app.workers.scraper_worker.get_settings", lambda: settings)

    # Override the session factory to yield the test session.
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _fake_session_factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr("app.workers.scraper_worker.AsyncSessionFactory", _fake_session_factory)

    # Act
    from app.workers.scraper_worker import run_polling_loop

    await run_polling_loop(interval_seconds=0, max_iterations=1)

    # Commit to flush any unflushed rows.
    await db_session.commit()

    # Assert -- fixture has 5 notifications; all ingested with source='kap'
    result = await db_session.execute(select(KapNotification))
    rows = list(result.scalars().all())

    assert len(rows) == 5, f"Expected 5 rows, got {len(rows)}"
    assert all(r.source == "kap" for r in rows)
    assert all(r.external_id is not None for r in rows)

    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# SEC EDGAR enabled without User-Agent emits error and skips adapter
# (PR-6: adapter is implemented; failure mode is missing User-Agent now)
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_worker_logs_error_when_sec_edgar_enabled_without_user_agent(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    from app.config import get_settings

    get_settings.cache_clear()

    settings = _make_settings(
        SEC_EDGAR_ENABLED=True,
        SEC_USER_AGENT=None,
        KAP_SCRAPING_ENABLED=False,
        KAP_FIXTURE_MODE=False,
    )
    monkeypatch.setattr("app.workers.scraper_worker.get_settings", lambda: settings)
    monkeypatch.setattr("app.workers.scraper_worker._resolve_fixture_dir", lambda: None)

    error_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def warning(self, *_a: object, **_kw: object) -> None:
            pass

        def info(self, *_a: object, **_kw: object) -> None:
            pass

        def error(self, event: str, **kwargs: object) -> None:
            error_calls.append({"event": event, **kwargs})

    monkeypatch.setattr("app.services.sources.registry.logger", _CapturingLogger())

    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _fake_session_factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr("app.workers.scraper_worker.AsyncSessionFactory", _fake_session_factory)
    monkeypatch.setattr("app.workers.scraper_worker.get_logger", lambda _: _CapturingLogger())

    # Act
    from app.workers.scraper_worker import run_polling_loop

    await run_polling_loop(interval_seconds=0, max_iterations=1)

    # Assert -- error was emitted for missing User-Agent
    assert any(call["event"] == "sec_edgar_user_agent_missing" for call in error_calls), (
        f"Expected sec_edgar_user_agent_missing error, got: {error_calls}"
    )

    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# TCMB EVDS enabled without API key emits error and skips adapter
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_worker_logs_error_when_tcmb_evds_enabled_without_api_key(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    from app.config import get_settings

    get_settings.cache_clear()

    settings = _make_settings(
        TCMB_EVDS_ENABLED=True,
        TCMB_EVDS_API_KEY=None,
        KAP_SCRAPING_ENABLED=False,
        KAP_FIXTURE_MODE=False,
    )
    monkeypatch.setattr("app.workers.scraper_worker.get_settings", lambda: settings)
    monkeypatch.setattr("app.workers.scraper_worker._resolve_fixture_dir", lambda: None)

    error_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def warning(self, *_a: object, **_kw: object) -> None:
            pass

        def info(self, *_a: object, **_kw: object) -> None:
            pass

        def error(self, event: str, **kwargs: object) -> None:
            error_calls.append({"event": event, **kwargs})

    monkeypatch.setattr("app.services.sources.registry.logger", _CapturingLogger())

    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _fake_session_factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr("app.workers.scraper_worker.AsyncSessionFactory", _fake_session_factory)
    monkeypatch.setattr("app.workers.scraper_worker.get_logger", lambda _: _CapturingLogger())

    # Act
    from app.workers.scraper_worker import run_polling_loop

    await run_polling_loop(interval_seconds=0, max_iterations=1)

    # Assert -- error was emitted for missing API key
    assert any(call["event"] == "tcmb_evds_api_key_missing" for call in error_calls), (
        f"Expected tcmb_evds_api_key_missing error, got: {error_calls}"
    )

    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# TUiK adapter registers and emits placeholder warning; no rows inserted
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_worker_registers_tuik_adapter_when_enabled(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TUIK_ENABLED=true registers TuikAdapter; worker stays idle (no rows inserted)
    because the placeholder returns empty."""
    from app.config import get_settings

    get_settings.cache_clear()

    settings = _make_settings(
        TUIK_ENABLED=True,
        KAP_SCRAPING_ENABLED=False,
        KAP_FIXTURE_MODE=False,
        SEC_EDGAR_ENABLED=False,
        TCMB_EVDS_ENABLED=False,
    )
    monkeypatch.setattr("app.workers.scraper_worker.get_settings", lambda: settings)
    monkeypatch.setattr("app.workers.scraper_worker._resolve_fixture_dir", lambda: None)

    placeholder_warnings: list[str] = []

    class _CapturingLogger:
        def warning(self, event: str, **_kwargs: object) -> None:
            placeholder_warnings.append(event)

        def info(self, *_a: object, **_kw: object) -> None:
            pass

        def error(self, *_a: object, **_kw: object) -> None:
            pass

    monkeypatch.setattr("app.services.sources.tuik.logger", _CapturingLogger())
    monkeypatch.setattr("app.workers.scraper_worker.get_logger", lambda _: _CapturingLogger())

    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _fake_session_factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr("app.workers.scraper_worker.AsyncSessionFactory", _fake_session_factory)

    from app.workers.scraper_worker import run_polling_loop

    await run_polling_loop(interval_seconds=0, max_iterations=1)

    # Assert -- placeholder warning was emitted (adapter ran)
    assert "tuik_adapter_placeholder" in placeholder_warnings, (
        f"Expected tuik_adapter_placeholder in {placeholder_warnings}"
    )

    # Assert -- no rows inserted (placeholder returns empty)
    result = await db_session.execute(select(KapNotification))
    rows = list(result.scalars().all())
    assert rows == []

    get_settings.cache_clear()
