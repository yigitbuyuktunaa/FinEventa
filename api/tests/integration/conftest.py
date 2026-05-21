"""Integration-level fixtures for auth middleware tests.

Provides:
  - seeded_api_key: inserts a User + active Subscription + ApiKey into the
    test DB and returns (plain_full_key, api_key_row).
  - seeded_free_api_key: same but tier="free" (10/min, 1000/month).
  - test_app: a minimal FastAPI app with one protected endpoint and the
    production error handlers registered; get_session is overridden to use
    the same db_session as the test fixture.
  - rate_limited_test_app: extends test_app with a /__test/rate_limited
    endpoint that depends on require_rate_limit, and wires app.state.redis.
  - async_client: an httpx.AsyncClient wired to test_app via ASGI transport.
  - rate_limited_client: an httpx.AsyncClient wired to rate_limited_test_app.

The db_session fixture (function scope, fresh schema per test) is inherited
from tests/conftest.py.  All fixtures here that depend on db_session are
also function-scoped.
"""

import os
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager

import pytest
import pytest_asyncio
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey
from app.db.repositories.api_keys import ApiKeyRepository
from app.db.repositories.subscriptions import SubscriptionRepository
from app.db.repositories.users import UserRepository
from app.db.session import get_session
from app.middleware.auth import AuthContext, require_api_key
from app.middleware.error_handler import register_exception_handlers
from app.middleware.rate_limit import require_rate_limit
from app.utils.api_key_generation import generate_api_key
from app.utils.security import hash_api_key

# A syntactically valid bcrypt hash (cost 4) used as the user's hashed password.
# Never used to verify a password; it just satisfies the NOT NULL constraint.
_FAKE_PASSWORD_HASH = "$2b$04$TOdKFViOlOlADUBv.itYb.F5uaVnnj4vwUPxrqNBo//yebvzFHosi"

_DEFAULT_REDIS_URL = "redis://localhost:6379/0"


@pytest_asyncio.fixture
async def seeded_api_key(db_session: AsyncSession) -> tuple[str, ApiKey]:
    """Seed a User + active Subscription + ApiKey (tier=hobby).

    Returns (plain_full_key, api_key_row).  The plain key is what a client
    would send in the Authorization header.  The api_key_row gives the test
    access to the database primary key and prefix for assertions.

    The session is committed inside this fixture so that require_api_key (which
    uses the same session via dependency override) sees the committed rows.
    """
    user_repo = UserRepository(db_session)
    user = await user_repo.create(
        email="testuser@borsadata.io",
        hashed_password=_FAKE_PASSWORD_HASH,
    )

    sub_repo = SubscriptionRepository(db_session)
    await sub_repo.create(user_id=user.id, tier="hobby", status="active")

    full_key, prefix = generate_api_key(env="test")
    api_key_repo = ApiKeyRepository(db_session)
    api_key = await api_key_repo.create(
        user_id=user.id,
        key_prefix=prefix,
        key_hash=hash_api_key(full_key),
        name="Integration Test Key",
        tier="hobby",
        expires_at=None,
    )
    await db_session.commit()

    return full_key, api_key


@pytest_asyncio.fixture
async def seeded_free_api_key(db_session: AsyncSession) -> tuple[str, ApiKey]:
    """Seed a User + active Subscription + ApiKey (tier=free, 10/min, 1000/month).

    Used by rate limit integration tests that need to reach the minute limit
    with a small number of requests.
    """
    user_repo = UserRepository(db_session)
    user = await user_repo.create(
        email="freeuser@borsadata.io",
        hashed_password=_FAKE_PASSWORD_HASH,
    )

    sub_repo = SubscriptionRepository(db_session)
    await sub_repo.create(user_id=user.id, tier="free", status="active")

    full_key, prefix = generate_api_key(env="test")
    api_key_repo = ApiKeyRepository(db_session)
    api_key = await api_key_repo.create(
        user_id=user.id,
        key_prefix=prefix,
        key_hash=hash_api_key(full_key),
        name="Free Integration Test Key",
        tier="free",
        expires_at=None,
    )
    await db_session.commit()

    return full_key, api_key


@pytest_asyncio.fixture
async def test_app(db_session: AsyncSession) -> AsyncGenerator[FastAPI, None]:
    """Return a FastAPI app with a single protected endpoint for auth tests.

    The get_session dependency is overridden to inject the same db_session
    used by the test, ensuring that seeded rows are visible to require_api_key
    without a separate DB connection.

    dependency_overrides is cleared in a finally block so that scope promotion
    cannot leak overrides into subsequent tests.

    The error handlers from production code are registered so that
    InvalidAPIKey -> 401 JSON conversion works identically to the real app.
    """
    app = FastAPI()
    register_exception_handlers(app)

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_session] = _override_session

    @app.get("/__test/protected")
    async def protected(ctx: AuthContext = Depends(require_api_key)) -> dict[str, object]:
        return {
            "user_id": ctx.user_id,
            "tier": ctx.tier,
            "key_prefix": ctx.key_prefix,
        }

    try:
        yield app
    finally:
        app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def real_redis() -> AsyncIterator[Redis]:
    """Yield a real Redis client for integration tests.

    Skips the test automatically when Redis is unreachable so that unit tests
    can run without a local Redis instance (CI always has one).

    Rate limit keys (rl:*) are flushed after each test so that auto-increment
    api_key_id collisions across tests do not carry stale window state forward.
    """
    redis_url = os.environ.get("REDIS_URL", _DEFAULT_REDIS_URL)
    client: Redis = Redis.from_url(redis_url, decode_responses=True)
    try:
        await client.ping()
    except Exception as exc:
        await client.aclose()
        pytest.skip(f"Redis unavailable ({exc}); requires a running Redis for integration tests")
        return

    yield client

    # Clean up rate limit keys so subsequent tests start with a clean window.
    # The test DB drops+recreates schema per test, making api_key_id restart at 1;
    # without this flush, window state from one test bleeds into the next.
    # scan_iter is used instead of keys() to avoid blocking Redis on large keyspaces.
    keys_to_delete = [key async for key in client.scan_iter("rl:*")]
    if keys_to_delete:
        await client.delete(*keys_to_delete)

    await client.aclose()


@pytest_asyncio.fixture
async def rate_limited_test_app(
    db_session: AsyncSession,
    real_redis: Redis,
) -> AsyncGenerator[FastAPI, None]:
    """FastAPI app with a /__test/rate_limited endpoint that enforces rate limits.

    app.state.redis is set to the real_redis fixture client so that
    get_redis (which reads request.app.state.redis) resolves correctly.

    The session override and error handlers mirror the test_app fixture.
    dependency_overrides is always cleared on teardown.
    """
    app = FastAPI()
    register_exception_handlers(app)

    # Provide the real Redis client through app.state so get_redis works.
    app.state.redis = real_redis

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_session] = _override_session

    @app.get("/__test/rate_limited")
    async def rate_limited(
        ctx: AuthContext = Depends(require_rate_limit),
    ) -> dict[str, object]:
        return {"user_id": ctx.user_id, "tier": ctx.tier}

    try:
        yield app
    finally:
        app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def async_client(test_app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Yield an httpx.AsyncClient bound to test_app via ASGI transport."""
    async with AsyncClient(
        transport=ASGITransport(app=test_app),
        base_url="http://test",
    ) as client:
        yield client


@pytest_asyncio.fixture
async def rate_limited_client(
    rate_limited_test_app: FastAPI,
) -> AsyncIterator[AsyncClient]:
    """Yield an httpx.AsyncClient bound to rate_limited_test_app via ASGI transport."""
    async with AsyncClient(
        transport=ASGITransport(app=rate_limited_test_app),
        base_url="http://test",
    ) as client:
        yield client


# ---------------------------------------------------------------------------
# Sprint 1 read-endpoint fixtures
# ---------------------------------------------------------------------------

from datetime import UTC, datetime, timedelta  # noqa: E402

from app.db.models import Company, KapNotification  # noqa: E402
from app.db.repositories.companies import CompanyRepository  # noqa: E402
from app.db.repositories.kap import KapEnrichmentRepository, KapNotificationRepository  # noqa: E402

# ---------------------------------------------------------------------------
# Sprint 3 PR-4: multi-source seed
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def seeded_companies(db_session: AsyncSession) -> list[Company]:
    """5 companies across 3 sectors (2 Banking, 1 Transport, 1 Defense, 1 null sector).

    Inserted via upsert so they can be re-created on a fresh schema per test.
    The caller must NOT commit; this fixture commits internally so rows are
    visible to require_api_key / require_rate_limit (same session injected via
    dependency override).
    """
    repo = CompanyRepository(db_session)
    rows = [
        await repo.upsert(ticker="AKBNK", name="Akbank T.A.S.", sector="Banking", market="Main"),
        await repo.upsert(ticker="GARAN", name="Garanti BBVA", sector="Banking", market="Main"),
        await repo.upsert(
            ticker="THYAO", name="Turk Hava Yollari", sector="Transport", market="Main"
        ),
        await repo.upsert(ticker="ASELS", name="Aselsan", sector="Defense", market="Main"),
        await repo.upsert(ticker="KCHOL", name="Koc Holding", sector=None, market="Main"),
    ]
    await db_session.commit()
    return rows


@pytest_asyncio.fixture
async def seeded_notifications(
    db_session: AsyncSession,
    seeded_companies: list[Company],
) -> list[KapNotification]:
    """8 notifications across 3 tickers with varied enrichment statuses.

    Distribution:
      AKBNK: 3 notifications (pending, done, failed)
      GARAN: 3 notifications (pending, processing, done)
      THYAO: 2 notifications (pending, done)

    Timestamps are spread 5 days apart so date-range filter tests have
    unambiguous boundaries.  The first AKBNK notification (status=done) also
    gets a KapEnrichment record so selectinload eager-loading can be tested.
    """
    notif_repo = KapNotificationRepository(db_session)
    enrich_repo = KapEnrichmentRepository(db_session)

    base_time = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)

    rows: list[KapNotification] = []

    # AKBNK: days 0, 1, 2
    n0 = await notif_repo.upsert(
        kap_id="KAP-001",
        ticker="AKBNK",
        subject="Akbank Q1 Results",
        content="Quarterly results published.",
        raw_html="<p>Results</p>",
        pdf_urls=[],
        published_at=base_time,
    )
    await db_session.flush()
    await db_session.execute(
        __import__("sqlalchemy", fromlist=["update"])
        .update(KapNotification)
        .where(KapNotification.id == n0.id)
        .values(enrichment_status="done")
    )
    rows.append(n0)

    n1 = await notif_repo.upsert(
        kap_id="KAP-002",
        ticker="AKBNK",
        subject="Akbank Dividend",
        content="Dividend announcement.",
        raw_html="<p>Div</p>",
        pdf_urls=[],
        published_at=base_time + timedelta(days=1),
    )
    rows.append(n1)  # enrichment_status=pending (default)

    n2 = await notif_repo.upsert(
        kap_id="KAP-003",
        ticker="AKBNK",
        subject="Akbank Board Meeting",
        content="Board meeting minutes.",
        raw_html="<p>Board</p>",
        pdf_urls=[],
        published_at=base_time + timedelta(days=2),
    )
    await db_session.flush()
    await db_session.execute(
        __import__("sqlalchemy", fromlist=["update"])
        .update(KapNotification)
        .where(KapNotification.id == n2.id)
        .values(enrichment_status="failed")
    )
    rows.append(n2)

    # GARAN: days 1, 2, 3
    n3 = await notif_repo.upsert(
        kap_id="KAP-004",
        ticker="GARAN",
        subject="Garanti Stress Test",
        content="Central bank stress test results.",
        raw_html="<p>Stress</p>",
        pdf_urls=[],
        published_at=base_time + timedelta(days=1),
    )
    rows.append(n3)  # pending

    n4 = await notif_repo.upsert(
        kap_id="KAP-005",
        ticker="GARAN",
        subject="Garanti AGM Notice",
        content="AGM notice.",
        raw_html="<p>AGM</p>",
        pdf_urls=[],
        published_at=base_time + timedelta(days=2),
    )
    await db_session.flush()
    await db_session.execute(
        __import__("sqlalchemy", fromlist=["update"])
        .update(KapNotification)
        .where(KapNotification.id == n4.id)
        .values(enrichment_status="processing")
    )
    rows.append(n4)

    n5 = await notif_repo.upsert(
        kap_id="KAP-006",
        ticker="GARAN",
        subject="Garanti Capital Raise",
        content="Capital increase announcement.",
        raw_html="<p>Cap</p>",
        pdf_urls=[],
        published_at=base_time + timedelta(days=3),
    )
    await db_session.flush()
    await db_session.execute(
        __import__("sqlalchemy", fromlist=["update"])
        .update(KapNotification)
        .where(KapNotification.id == n5.id)
        .values(enrichment_status="done")
    )
    rows.append(n5)

    # THYAO: days 3, 4
    n6 = await notif_repo.upsert(
        kap_id="KAP-007",
        ticker="THYAO",
        subject="THY Passenger Stats",
        content="Monthly passenger stats.",
        raw_html="<p>Pax</p>",
        pdf_urls=[],
        published_at=base_time + timedelta(days=3),
    )
    rows.append(n6)  # pending

    n7 = await notif_repo.upsert(
        kap_id="KAP-008",
        ticker="THYAO",
        subject="THY Fleet Expansion",
        content="Fleet expansion plan.",
        raw_html="<p>Fleet</p>",
        pdf_urls=[],
        published_at=base_time + timedelta(days=4),
    )
    await db_session.flush()
    await db_session.execute(
        __import__("sqlalchemy", fromlist=["update"])
        .update(KapNotification)
        .where(KapNotification.id == n7.id)
        .values(enrichment_status="done")
    )
    rows.append(n7)

    # Commit status updates before adding enrichment record
    await db_session.commit()

    # Refresh n0 to get its actual id after the upsert RETURNING clause
    await db_session.refresh(n0)

    # Add enrichment record for n0 (AKBNK Q1, status=done)
    await enrich_repo.create(
        notification_id=n0.id,
        summary_tr="Akbank Q1 ozeti.",
        summary_en="Akbank Q1 summary.",
        sentiment_score=0.75,
        category="financial_report",
        importance="high",
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.001,
        prompt_version="v1",
    )
    await db_session.commit()

    return rows


@pytest_asyncio.fixture
async def real_app_client(
    db_session: AsyncSession,
    real_redis: Redis,
) -> AsyncGenerator[AsyncClient, None]:
    """AsyncClient wired to the real app.main.app with DB + Redis overrides.

    get_session is overridden to inject the test session so that seeded rows
    are visible inside request handlers.  app.state.redis is set to the real
    Redis fixture so require_rate_limit can read/write sliding-window keys.

    dependency_overrides is always cleared on teardown to avoid leaking into
    subsequent tests.
    """
    from app.db.session import get_session as _get_session
    from app.main import app as _app

    async def _override_session() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    @asynccontextmanager
    async def _usage_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    _app.dependency_overrides[_get_session] = _override_session
    _app.state.usage_session_factory = _usage_session
    _app.state.redis = real_redis

    try:
        transport = ASGITransport(app=_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        _app.dependency_overrides.clear()
        del _app.state.usage_session_factory


@pytest_asyncio.fixture
async def multi_source_seed(
    db_session: AsyncSession,
) -> dict[str, list[int]]:
    """Seed 3 KAP + 2 SEC notifications. Returns {source: [id, ...]}.

    KAP rows use the standard kap_id field (external_id == kap_id via upsert).
    SEC rows use explicit external_id and filing_type; kap_id is NULL.
    The ticker FK was dropped in migration 006, so AAPL does not require a
    companies row.

    One KAP row (KAP-S1) is given an enrichment record with
    category='financial_report' so category filter tests have a match.
    """
    base_time = datetime(2026, 5, 10, 10, 0, 0, tzinfo=UTC)
    notif_repo = KapNotificationRepository(db_session)
    enrich_repo = KapEnrichmentRepository(db_session)

    # KAP rows
    kap_rows: list[KapNotification] = []
    for i, (kap_id, ticker, subject) in enumerate(
        [
            ("KAP-S1", "AKBNK", "Akbank Multi-Source Test Q1"),
            ("KAP-S2", "GARAN", "Garanti Multi-Source Dividend"),
            ("KAP-S3", "THYAO", "THY Multi-Source Fleet"),
        ]
    ):
        row = await notif_repo.upsert(
            kap_id=kap_id,
            ticker=ticker,
            subject=subject,
            content=f"Content for {kap_id}",
            raw_html=None,
            pdf_urls=[],
            published_at=base_time + timedelta(days=i),
        )
        kap_rows.append(row)

    await db_session.flush()

    # Enrich KAP-S1 with financial_report category so category-filter tests work.
    await db_session.execute(
        __import__("sqlalchemy", fromlist=["update"])
        .update(KapNotification)
        .where(KapNotification.id == kap_rows[0].id)
        .values(enrichment_status="done")
    )
    await db_session.flush()
    await db_session.refresh(kap_rows[0])
    await enrich_repo.create(
        notification_id=kap_rows[0].id,
        summary_tr="Akbank Q1 ozeti (multi-source).",
        summary_en="Akbank Q1 summary (multi-source).",
        sentiment_score=0.6,
        category="financial_report",
        importance="high",
        ai_model="claude-haiku-4-5",
        ai_cost_usd=0.001,
        prompt_version="v1",
    )

    # SEC EDGAR rows -- no kap_id, filing_type set.
    sec_rows: list[KapNotification] = []
    for i, (ext_id, ticker, filing_type, subject) in enumerate(
        [
            ("0000320193-26-000123", "AAPL", "8-K", "Apple 8-K Current Report"),
            ("0000320193-26-000456", "MSFT", "10-Q", "Microsoft 10-Q Quarterly"),
        ]
    ):
        row = await notif_repo.upsert(
            source="sec_edgar",
            external_id=ext_id,
            kap_id=None,
            ticker=ticker,
            subject=subject,
            content=f"SEC content for {ext_id}",
            raw_html=None,
            pdf_urls=[],
            published_at=base_time + timedelta(days=3 + i),
            filing_type=filing_type,
        )
        sec_rows.append(row)

    await db_session.commit()

    return {
        "kap": [r.id for r in kap_rows],
        "sec_edgar": [r.id for r in sec_rows],
    }
