"""Integration tests for the SEC EDGAR filings Celery worker.

Tests exercise _poll_sec_filings_async() against a real PostgreSQL test
database and fixture mode to verify that:
  - The worker returns early when SEC_EDGAR_ENABLED=false.
  - The worker logs an error and returns early when SEC_USER_AGENT is missing.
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

_FIXTURE_DIR = Path(__file__).parent.parent / "fixtures" / "sec_edgar"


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
        "SEC_USER_AGENT": None,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[call-arg]


# ---------------------------------------------------------------------------
# poll skipped when SEC_EDGAR_ENABLED=False
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_poll_skipped_when_sec_edgar_disabled(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    from app.config import get_settings

    get_settings.cache_clear()
    settings = _make_settings(SEC_EDGAR_ENABLED=False)
    monkeypatch.setattr("app.workers.sec_edgar_worker.get_settings", lambda: settings)

    info_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def info(self, event: str, **kwargs: object) -> None:
            info_calls.append({"event": event, **kwargs})

        def warning(self, *_a: object, **_kw: object) -> None:
            pass

        def error(self, *_a: object, **_kw: object) -> None:
            pass

    monkeypatch.setattr("app.workers.sec_edgar_worker.logger", _CapturingLogger())

    # Act
    from app.workers.sec_edgar_worker import _poll_sec_filings_async

    result = await _poll_sec_filings_async()

    # Assert -- early exit with zero counts
    assert result["fetched"] == 0
    assert result["inserted"] == 0
    assert result["updated"] == 0
    assert result["failed"] == 0
    assert result["duration_ms"] == 0
    assert any(c["event"] == "sec_filings_poll_skipped" for c in info_calls), (
        f"Expected sec_filings_poll_skipped info, got: {info_calls}"
    )

    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# poll skipped with error log when SEC_USER_AGENT missing
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_poll_skipped_with_error_log_when_user_agent_missing(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    from app.config import get_settings

    get_settings.cache_clear()
    settings = _make_settings(SEC_EDGAR_ENABLED=True, SEC_USER_AGENT=None)
    monkeypatch.setattr("app.workers.sec_edgar_worker.get_settings", lambda: settings)

    error_calls: list[dict[str, object]] = []

    class _CapturingLogger:
        def info(self, *_a: object, **_kw: object) -> None:
            pass

        def warning(self, *_a: object, **_kw: object) -> None:
            pass

        def error(self, event: str, **kwargs: object) -> None:
            error_calls.append({"event": event, **kwargs})

    monkeypatch.setattr("app.workers.sec_edgar_worker.logger", _CapturingLogger())

    # Act
    from app.workers.sec_edgar_worker import _poll_sec_filings_async

    result = await _poll_sec_filings_async()

    # Assert -- error logged, early exit
    assert result["fetched"] == 0
    assert any(c["event"] == "sec_filings_poll_skipped" for c in error_calls), (
        f"Expected sec_filings_poll_skipped error, got: {error_calls}"
    )
    # SEC_USER_AGENT value must NOT appear in any error log kwargs.
    # (The env var name is fine; the value itself must never be logged.)
    all_kwargs_str = str(error_calls)
    assert "definitely-not-a-real-user-agent" not in all_kwargs_str

    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# fixture-mode ingestion writes 8-K rows to DB
# ---------------------------------------------------------------------------


@pytest.mark.integration
async def test_poll_ingests_8k_filings_when_fixture_mode(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange -- enable adapter with a fake user-agent; inject fixture_dir via adapter constructor
    from app.config import get_settings

    get_settings.cache_clear()

    fake_user_agent = "BorsaDataTest contact@borsadata.io"
    settings = _make_settings(
        SEC_EDGAR_ENABLED=True,
        SEC_USER_AGENT=fake_user_agent,
    )
    monkeypatch.setattr("app.workers.sec_edgar_worker.get_settings", lambda: settings)

    # Override the session factory to yield the test session.
    @asynccontextmanager
    async def _fake_session_factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    monkeypatch.setattr("app.workers.sec_edgar_worker.AsyncSessionFactory", _fake_session_factory)

    # Inject fixture_dir into SecEdgarAdapter by patching the constructor in
    # the worker's local namespace. The SEC adapter also takes company_repo
    # so _patched_init must accept and forward it.
    from app.services.sources.sec_edgar import SecEdgarAdapter

    original_init = SecEdgarAdapter.__init__

    def _patched_init(
        self: SecEdgarAdapter,
        http_client: httpx.AsyncClient,
        company_repo: object,
        user_agent: str,
        fixture_dir: Path | None = None,
    ) -> None:
        original_init(
            self,
            http_client=http_client,
            company_repo=company_repo,  # type: ignore[arg-type]
            user_agent=user_agent,
            fixture_dir=_FIXTURE_DIR,
        )

    monkeypatch.setattr(SecEdgarAdapter, "__init__", _patched_init)

    # Also patch httpx.AsyncClient so the worker's async context manager works.
    mock_http_cm = MagicMock()
    mock_http_cm.__aenter__ = AsyncMock(return_value=AsyncMock(spec=httpx.AsyncClient))
    mock_http_cm.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr("app.workers.sec_edgar_worker.httpx.AsyncClient", lambda: mock_http_cm)

    # Act
    from app.workers.sec_edgar_worker import _poll_sec_filings_async

    result = await _poll_sec_filings_async()
    await db_session.commit()

    # Assert -- fixture has 5 entries (AAPL, MSFT, Alphabet, Tesla, NVIDIA)
    db_result = await db_session.execute(
        select(KapNotification).where(KapNotification.source == "sec_edgar")
    )
    rows = list(db_result.scalars().all())

    assert len(rows) == 5, f"Expected 5 rows, got {len(rows)}"
    assert all(r.source == "sec_edgar" for r in rows)
    assert all(r.filing_type == "8-K" for r in rows)
    assert result["fetched"] == 5

    get_settings.cache_clear()
