# Architecture

> Updated Sprint 3. Covers multi-source ingest pattern, adapter inventory,
> Celery beat schedule, AI enrichment flow, and DB schema notes.

---

## High Level

Three data planes, one API surface:

```
  External sources
  ┌─────────────┐  ┌──────────────────┐  ┌─────────────────┐
  │  kap.org.tr │  │  SEC EDGAR       │  │  TCMB EVDS      │
  │  HTML poll  │  │  Atom feed + API │  │  REST API       │
  └──────┬──────┘  └────────┬─────────┘  └────────┬────────┘
         │                  │                      │
         +------------------+----------------------+
                            |
                   Source Adapters (SourceAdapter ABC)
                      app/services/sources/
                            |
                   Source Registry (env-driven)
                   get_registry() -- per-worker-iteration
                            |
                   Celery Worker + Beat
                   (asyncio per-adapter, at-least-once delivery)
                            |
                      PostgreSQL 16
                    kap_notifications (all sources)
                    kap_enrichments
                    sec_companies
                    users / api_keys / api_usage
                            |
               AI Enricher (Anthropic Claude Haiku 4.5)
               source-aware prompt routing
               enrich_<source>_v1.txt per source
                            |
                      FastAPI (uvicorn)
                   /v1/filings   /v1/kap/notifications
                            |
                        HTTP clients
                   (API key auth + rate limit)

  Redis 7
  - Rate limit sliding ZSET
  - Celery broker + result backend

  Anthropic API
  - Single-call structured enrichment
  - GPT-4o-mini failover (if OPENAI_API_KEY set)
```

Worker and API are separate processes sharing the same `app/` package.
Separation is by `Dockerfile.api` vs `Dockerfile.worker` CMD.

---

## Process Inventory

| Process | Image | CMD | Count |
|---|---|---|---|
| API | `Dockerfile.api` | `uvicorn app.main:app --host 0.0.0.0 --port 8000` | 1 |
| Worker | `Dockerfile.worker` | `celery -A app.workers.celery_app worker -B -l info` | 1 |

Worker runs Beat in the same process (`-B`). For multi-worker scale-out, Beat
must be moved to a dedicated process to avoid duplicate scheduled task fires.

`worker_prefetch_multiplier=1` is deliberate -- AI tasks hold provider connections
for 5-10s; hoarding queued tasks starves other workers.

---

## Multi-Source Ingest Pattern

### SourceAdapter ABC

Every source implements `SourceAdapter` (defined in
`api/app/services/sources/base.py`):

```python
class SourceAdapter(ABC):
    name: ClassVar[str]          # registry key: 'kap', 'sec_edgar', etc.

    @abstractmethod
    async def fetch_latest(self, limit: int = 50) -> list[ParsedFiling]: ...

    async def persist_batch(
        self,
        filings: list[ParsedFiling],
        repo: KapNotificationRepository,
    ) -> SourcePersistResult: ...  # concrete; all adapters share this path
```

`fetch_latest()` returns `ParsedFiling` objects. It must not persist. The base
class `persist_batch()` handles upsert via `(source, external_id)` dedup.

### ParsedFiling Dataclass

```python
@dataclass(frozen=True)
class ParsedFiling:
    source: str          # 'kap' | 'sec_edgar' | 'tcmb_evds' | 'tuik'
    external_id: str     # unique within source; upsert dedup key
    ticker: str | None
    subject: str | None
    content: str | None
    raw_html: str | None
    published_at: datetime   # must be timezone-aware (enforced in __post_init__)
    filing_type: str | None  # source-specific: '8-K', 'macro_indicator', etc.
    pdf_urls: list[str]
```

`published_at` rejects naive datetimes at construction time, eliminating the
Sprint 1/Sprint 2 TIMESTAMPTZ timezone drift class of bugs.

### Source Registry

`get_registry()` in `api/app/services/sources/registry.py` builds a fresh
`SourceRegistry` from `Settings` on each worker iteration. It is not cached
because tests change env config and a global cache would leak state.

Adapter enable logic (in priority order):

1. `KAP_SCRAPING_ENABLED=true` enables KapAdapter.
2. `KAP_FIXTURE_MODE=true` auto-enables KapAdapter even if `KAP_SCRAPING_ENABLED=false`
   (test/CI backward compat), with a visible warning log.
3. `SEC_EDGAR_ENABLED=true` requires `SEC_USER_AGENT` to be non-empty. If missing,
   the adapter is skipped with an error log (not a crash).
4. `TCMB_EVDS_ENABLED=true` requires `TCMB_EVDS_API_KEY`. Same skip-with-log behavior.
5. `TUIK_ENABLED=true` registers TuikAdapter. It always returns an empty list
   (Sprint 4 placeholder).

---

## Adapter Inventory

### KAP

- **File:** `api/app/services/sources/kap.py`
- **HTTP pattern:** httpx GET to `kap.org.tr`, BeautifulSoup HTML parse
- **Rate limit strategy:** 30s polling interval (`KAP_SCRAPER_INTERVAL_SECONDS`)
- **Fixture mode:** `KAP_FIXTURE_MODE=true` reads from `tests/fixtures/`
- **external_id shape:** KAP bildirim ID, e.g. `"1234567"`
- **Notes:** `KAP_SCRAPING_ENABLED` defaults to `false`. MKK commercial licensing
  required for production use.

### SEC EDGAR

- **File:** `api/app/services/sources/sec_edgar.py`
- **HTTP pattern:** two endpoints -- `company_tickers.json` (weekly seed) and
  the current 8-K atom feed (`/cgi-bin/browse-edgar?action=getcurrent&type=8-K&output=atom`)
- **Rate limit strategy:** 10 req/s real-time pacer (asyncio Lock + min_interval).
  A semaphore alone is a concurrency limit, not a rate limit.
- **Fixture mode:** `fixture_dir/sec_edgar/` with saved atom feed + index JSON
- **external_id shape:** SEC accession number in canonical format
  `{10-digit-CIK}-{2-digit-year}-{6-digit-seq}`, e.g. `"0000320193-26-000123"`
- **source_url:** computed from accession number to EDGAR archive index page

### TCMB EVDS

- **File:** `api/app/services/sources/tcmb_evds.py`
- **HTTP pattern:** REST API at `evds2.tcmb.gov.tr/service/evds` with per-series
  requests. Four series fetched:

  | Series code | Frequency | event_subtype |
  |---|---|---|
  | `TP.FG.J0` | Monthly | `inflation_release` |
  | `TP.PY.P01.W` | Weekly | `policy_rate_decision` |
  | `TP.DK.USD.S.YTL` | Daily | `usd_try_rate` |
  | `TP.AB.A1` | Weekly | `fx_reserves` |

- **Rate limit strategy:** tenacity retry with exponential backoff (3 attempts);
  unofficial limit assumed ~1 req/s
- **Date format:** TCMB API requires `dd-mm-yyyy` (not ISO). Adapter handles
  conversion internally.
- **Fixture mode:** `fixture_dir/tcmb_evds/` with saved API response JSON
- **external_id shape:** `{series_code}_{date}`, e.g. `"TP.FG.J0_2026-04-30"`
- **Revision behavior:** upsert on `(source, external_id)` -- TCMB revises
  prior data points; re-fetching a lookback window overwrites stale values.
- **Lookback window:** `TCMB_EVDS_LOOKBACK_DAYS` (default 7). Extended lookback
  catches revisions for monthly/weekly series.

### TuIK

- **File:** `api/app/services/sources/tuik.py`
- **HTTP pattern:** none (Sprint 3 placeholder)
- **external_id shape:** not yet defined
- **Behavior:** `fetch_latest()` returns `[]` and logs a warning. Registered in
  the registry when `TUIK_ENABLED=true` but produces no data.
- **Sprint 4:** real TuIK open-data API integration.

---

## Celery Beat Schedule

All timestamps are UTC. The worker clock is `timezone="UTC"` with `enable_utc=True`.
Where human-readable local times matter, the Istanbul offset (UTC+3, no DST since
2016) is noted as an inline comment in `app/workers/celery_app.py`.

| Task | Schedule | Cadence | Purpose |
|---|---|---|---|
| `enqueue_pending_enrichments` | every 60s | Continuous | Claims up to 50 pending rows, dispatches `enrich_notification` tasks |
| `rescue_orphan_processing` | every 300s | Every 5 min | Returns stale `processing` rows (>10 min) to `pending` |
| `refresh_sec_companies` | Sunday 04:00 UTC | Weekly | Refreshes SEC ticker/CIK mapping from `company_tickers.json` |
| `poll_tcmb_evds` | 06:00 UTC | Daily | Fetches TCMB EVDS series (09:00 Istanbul = 06:00 UTC) |

Beat runs in the same Celery worker process via the `-B` flag. For production
deployments with multiple workers, separate Beat into a dedicated process.

---

## Request Lifecycle (API)

```
HTTP request
  |
CORSMiddleware        -- origin allow-list
  |
UsageTrackingMW       -- start clock (auth not yet resolved)
  |
Route resolution      -- FastAPI router match
  |
require_api_key       -- Bearer header parse, bcrypt compare, AuthContext bind
  |
require_rate_limit    -- Redis Lua atomic sliding ZSET (per-minute + per-month)
  |
Route handler         -- repository call, response build
  |
UsageTrackingMW       -- stop clock, write ApiUsage (fail-open)
  |
Client
```

Key behaviors:
- Auth fail: `401 invalid_api_key`. Usage not recorded (only authenticated requests count).
- Rate limit denied: `429 rate_limit_exceeded` + `Retry-After` + `X-RateLimit-*` headers.
- Redis down: rate limit fail-open (allow + log + Sentry capture). Auth unaffected.
- Usage write fail: swallowed + Sentry warn. Request unaffected.

---

## Worker Lifecycle

```
Celery Beat
  |
  +-- enqueue_pending_enrichments(limit=50)
  |     |
  |     +-- claim 50 pending rows -> status='processing'
  |     +-- for each: enrich_notification.delay(id)
  |
  +-- enrich_notification(id)
  |     1. idempotency check (skip if already done)
  |     2. fetch notification from DB
  |     3. single AI enrich call (source-aware prompt)
  |     4. on success: write KapEnrichment, mark 'done'
  |     5. on retry-exhausted: mark 'failed'
  |
  +-- rescue_orphan_processing
        - finds processing rows older than 10 min
        - resets to 'pending', last_error='orphan_recovered'
```

Enrichment status state machine:

```
   pending --[worker claim]--> processing --[ok]--> done
       |                            |
       |                            +--[max retry]--> failed
       |                            +--[orphan timeout]--> pending
       |
       +--[scraper re-scrape]--> pending  (ON CONFLICT does not touch enrichment_status)
```

---

## AI Enrichment Flow

### Source-Aware Prompt Routing

The `AIEnricher` selects a prompt based on the filing's `source` field:

| Source | Prompt file |
|---|---|
| `kap` | `api/app/prompts/enrich_kap_v1.txt` |
| `sec_edgar` | `api/app/prompts/enrich_sec_edgar_v1.txt` |
| `tcmb_evds` | `api/app/prompts/enrich_tcmb_v1.txt` |
| `tuik` | `api/app/prompts/enrich_tuik_v1.txt` |
| (unknown/fallback) | `api/app/prompts/enrich_generic_v1.txt` |

The prompt receives `source`, `filing_type`, and `content`. The AI returns a
structured JSON object validated by `AIEnrichmentOutput` (Pydantic, `extra="forbid"`).

### KapCategory Taxonomy (9 values)

```
announcement       generic corporate disclosure
dividend           cash/stock dividend
corporate_action   AGM, EGM, buyback, capital increase, management change
financial_report   quarterly/annual results, financial statements
material_event     unexpected material event (bankruptcy included)
regulatory         SPK/SEC penalty, regulatory action, regulation_fd
merger_acquisition M&A announcement, tender offer, acquisition
macro_data         country-level economic data (TCMB, TuIK)
other              uncategorizable
```

Defined in `api/app/schemas/ai.py` as `KapCategory` Literal.

### EventSubtype Taxonomy (18 values)

Fine-grain classification nested under category. `null` when not applicable.

Corporate action subtypes: `agm_egm`, `share_buyback`, `capital_increase`,
`management_change`, `related_party_transaction`, `executive_departure`.

Material/regulatory subtypes: `bankruptcy`, `litigation`, `regulation_fd`,
`spk_penalty`.

M&A subtypes: `merger_announcement`, `tender_offer`.

Macro subtypes: `inflation_release`, `policy_rate_decision`, `fx_reserves`,
`usd_try_rate`, `employment_report`, `production_index`.

Defined in `api/app/schemas/ai.py` as `EventSubtype` Literal. AI responses with
values outside this set raise `AIParseError`, which triggers a worker retry
rather than silently persisting bad data.

### 4-State Enrichment Semantics

`/v1/filings/{id}/summary`, `/sentiment`, `/classify` (and their KAP namespace
equivalents) reflect the enrichment state machine as HTTP:

| DB status | HTTP | Response |
|---|---|---|
| `done` | 200 | Enrichment payload |
| `pending` or `processing` | 202 | `EnrichmentPendingResponseSchema` + `Retry-After: 30` |
| `failed` | 502 | `error.code = "upstream_error"` |
| (id not found) | 404 | `error.code = "not_found"` |

---

## DB Schema Notes

### Migration History

| Revision | Contents |
|---|---|
| `001_initial_schema` | Company, KapNotification, KapEnrichment |
| `002_auth_foundation` | User, ApiKey, Subscription, ApiUsage |
| `003_hardening_columns` | processing_started_at, processing_attempts, last_error, token/latency/confidence columns |
| `004_category_taxonomy` | Category v1 English enum + CHECK constraint |
| `005_multi_source` | source, filing_type, external_id columns; category v2 (9 values); event_subtype; sec_companies table |

### Multi-Source Columns (Migration 005)

`kap_notifications` gained three columns in migration 005:

- `source VARCHAR(20) NOT NULL DEFAULT 'kap'` -- CHECK constraint enforces
  `('kap', 'sec_edgar', 'tcmb_evds', 'tuik')`
- `filing_type VARCHAR(50)` -- source-specific free text (`'8-K'`,
  `'macro_indicator'`, etc.)
- `external_id VARCHAR(100) NOT NULL` -- unique within source; replaces
  `kap_id` as the dedup key for non-KAP rows

`kap_id` is preserved and remains nullable. Existing KAP rows retain their
`kap_id` value; `external_id` is back-filled from `COALESCE(kap_id, id::text)`.

### Unique Index

```sql
CREATE UNIQUE INDEX uq_filings_source_external ON kap_notifications(source, external_id);
```

All upserts use this index. A single ticker+source can have many filings; the
old `kap_notifications_kap_id_key` unique constraint was dropped.

### sec_companies Table

Seeded weekly from SEC `company_tickers.json`. Columns: `cik`, `ticker`, `name`,
`exchange` (nullable), `sic_code` (nullable), `last_synced_at`.
`SecEdgarAdapter` joins this table to resolve CIK -> ticker at parse time.

---

## Auth and Rate Limit

### Auth

`Authorization: Bearer bdt_live_<rest>` required on all endpoints except
`GET /v1/health`.

Lookup: key prefix (first 16 chars) -> DB row -> bcrypt compare. Plaintext key
never stored. `AuthContext` (frozen dataclass) bound to `request.state.auth`.

### Rate Limit

Tier-aware sliding window via Redis ZSET. A single monolithic Lua script checks
both per-minute and per-month windows atomically.

| Tier | Per minute | Per month (rolling 30d) |
|---|---|---|
| `free` | 10 | 1,000 |
| `hobby` | 60 | 10,000 |
| `startup` | 300 | 100,000 |
| `pro` | 1,000 | 1,000,000 |
| `enterprise` | unlimited | unlimited |

Redis down: fail-open (allow + Sentry capture + warn log). Rate limit is a
cost protection mechanism, not a revenue-critical gate.

---

## Observability

| Signal | Destination | Use |
|---|---|---|
| Structured JSON logs (structlog) | stdout -> Railway logs | Grep, filtering |
| Sentry | Hosted | Uncaught exceptions + fail-open path captures |
| `GET /v1/health` | HTTP probe | Railway healthcheck + uptime monitor |
| `GET /internal/status` | Internal token | Pipeline status snapshot |
| `ai_worker_cost_recorded` log event | stdout | Per-enrichment token + USD cost |

---

## Known Architectural Constraints

1. **Worker single instance.** Beat in same process means no horizontal scale.
   Separate Beat first, then scale workers.
2. **No application cache.** Hot endpoints hit DB on every request. 60s Redis
   TTL planned for Sprint 4.
3. **No WebSocket.** Real-time stream deferred to Sprint 4.
4. **`/openapi.json` closed in production.** Conditional on `APP_ENV`. Public
   docs will use Mintlify + OpenAPI export in Sprint 4.
5. **Offset-only pagination.** Cursor pagination deferred to Sprint 4 for large
   historical queries.

---

## Sprint 4 Roadmap (Planned)

Sprint 4 will add the TuIK real HTTP implementation, a developer dashboard
(webhook subscriptions, usage graphs), and a webhook delivery worker. The
`/v1/filings` schema and source registry contract are stable; TuIK simply
plugs in as a fifth adapter. No breaking API changes planned.

---

## References

- [`api/app/main.py`](../api/app/main.py) -- app factory
- [`api/app/db/models.py`](../api/app/db/models.py) -- SQLAlchemy models
- [`api/app/services/sources/`](../api/app/services/sources/) -- adapter implementations
- [`api/app/workers/celery_app.py`](../api/app/workers/celery_app.py) -- beat schedule
- [`api/app/workers/ai_worker.py`](../api/app/workers/ai_worker.py) -- enrichment task
- [`api/app/schemas/ai.py`](../api/app/schemas/ai.py) -- KapCategory + EventSubtype Literals
- [`CLAUDE.md`](../CLAUDE.md) -- code style and architecture rules
