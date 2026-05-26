# FinEventa API

Real-time financial event API for Turkish and US markets.

**Status:** Sprint 3 complete (2026-05-27) -- multi-source ingestion live
**Version:** v0.4.0
**Stack:** Python 3.12 · FastAPI 0.115 · PostgreSQL 16 · Redis 7 · Celery · Claude Haiku 4.5

---

## What It Does

FinEventa ingests financial disclosures and macro data from multiple sources and
exposes them through a single, consistent REST API. Sources in production today:
KAP for BIST corporate disclosures; SEC EDGAR for US 10-K/8-K filings; TCMB EVDS
for Turkish macro indicators (CPI, policy rate, USD/TRY, FX reserves). Every filing
is AI-enriched with a bilingual summary, sentiment score, category, and event
subtype. AI enrichment uses source-aware prompts so KAP, SEC, and TCMB data each
receive context-appropriate analysis.

---

## Architecture at a Glance

```
  KAP (30s poll)   SEC EDGAR (weekly seed + daily 8-K)   TCMB EVDS (daily 09:00 TZ)   TUIK (placeholder)
        |                         |                                |                          |
        +-------------------------+--------------------------------+--------------------------+
                                  |
                        Source Adapters (SourceAdapter ABC)
                                  |
                           Source Registry
                       (env flags + creds gate)
                                  |
                         Celery Worker + Beat
                                  |
                          PostgreSQL 16
                    (kap_notifications, kap_enrichments,
                      sec_companies, users, api_keys)
                                  |
                         AI Enricher (Anthropic)
                    source-aware prompt routing per source
                                  |
                           FastAPI REST API
                      /v1/filings   /v1/kap/notifications
                                  |
                          HTTP clients (API key auth)
```

Worker and API share the same `app/` package, separated by `Dockerfile.worker`
vs `Dockerfile.api`.

---

## Supported Sources

| Source | Status | Frequency | Use case |
|---|---|---|---|
| KAP | Live | 30s polling | BIST corporate disclosures |
| SEC EDGAR | Live | Weekly company seed (Sunday 04:00 UTC) + daily 8-K atom poll (06:00 UTC) | US 10-K/8-K filings |
| TCMB EVDS | Live | Daily 06:00 UTC (09:00 Istanbul) | Turkish macro: CPI, policy rate, USD/TRY, FX reserves |
| TuIK | Placeholder (Sprint 4) | -- | Turkish statistical data |

KAP scraping requires MKK licensing for commercial use; `KAP_SCRAPING_ENABLED`
defaults to `false`. Enable it with a valid license.

---

## Quickstart

Prerequisites: Docker and Docker Compose.

```bash
git clone <repo-url>
cd finevent-api          # or whatever the cloned directory is named
cp .env.example .env
docker compose up -d
curl http://localhost:8000/v1/filings/latest
```

Full API documentation is available at `http://localhost:8000/docs` when running
locally.

---

## API Surface

| Endpoint | Auth | Description |
|---|---|---|
| `GET /v1/filings` | API key | List filings across all sources with filters |
| `GET /v1/filings/latest` | API key | Most recent 50 filings (non-paginated) |
| `GET /v1/filings/{id}` | API key | Single filing with enrichment record |
| `GET /v1/kap/notifications` | API key | KAP-only filings (backward compat, returns source="kap" rows) |
| `GET /v1/kap/notifications/{id}` | API key | Single KAP notification with enrichment |
| `GET /v1/health` | Public | Postgres + Redis health probe |

The legacy `/v1/kap/notifications/*` namespace is preserved for backward
compatibility (added in Sprint 3 PR-4). It returns only `source="kap"` rows
and will not return SEC EDGAR or TCMB data.

For full endpoint contracts, query parameters, error codes, and example payloads
see [`docs/api-reference.md`](docs/api-reference.md). Interactive OpenAPI
explorer: `http://localhost:8000/docs`.

---

## Configuration

All settings are environment variables. See [`docs/configuration.md`](docs/configuration.md)
for the complete reference.

Minimum required for local development:

```bash
DATABASE_URL=postgresql+asyncpg://finevent:finevent@localhost:5432/finevent
REDIS_URL=redis://localhost:6379/0
ANTHROPIC_API_KEY=sk-ant-...
APP_SECRET_KEY=<openssl rand -hex 32>
```

---

## Tech Stack

FastAPI 0.115, PostgreSQL 16, Redis 7, Celery, structlog, Pydantic v2, httpx,
Anthropic SDK, Alembic, tenacity.

---

## Development

```bash
docker compose up -d          # start Postgres + Redis + API + worker
pytest tests/unit/            # unit tests (no external deps)
pytest tests/integration/     # integration tests (Docker stack required)
ruff check api/               # lint
mypy api/app/                 # type check
```

Smoke test: `api/scripts/smoke.sh` (Docker stack required, pre-flight check
enforced). The script verifies health, auth, rate-limit headers, and a
multi-source filings query end to end.

---

## Documentation Index

| File | Contents |
|---|---|
| [`docs/brand.md`](docs/brand.md) | FinEventa vision, ICP, brand values, pivot rationale |
| [`docs/architecture.md`](docs/architecture.md) | System architecture, multi-source ingest pattern, Celery beat schedule, AI flow, DB schema notes |
| [`docs/api-reference.md`](docs/api-reference.md) | Endpoint contracts, query parameters, error codes, pagination, example payloads |
| [`docs/configuration.md`](docs/configuration.md) | All environment variables, per-source enable flags, production validators |
| [`docs/local-development.md`](docs/local-development.md) | Local setup, migrations, seeds, worker, troubleshooting |
| [`docs/operations-runbook.md`](docs/operations-runbook.md) | Deploy, Celery beat tasks, source enable/disable, AI model swap, incident response |
| [`SPRINT.md`](SPRINT.md) | Current sprint goal and task list |
| [`CLAUDE.md`](CLAUDE.md) | Claude Code project rules and code conventions |

---

## Sprint History

| Sprint | Closeout |
|---|---|
| Sprint 1 -- FastAPI scaffolding, auth, rate limit, AI enrichment | [`docs/sprint-1-closeout.md`](docs/sprint-1-closeout.md) |
| Sprint 2 -- Hardening, orphan recovery, single-call AI, backfill | [`docs/sprint-2-closeout.md`](docs/sprint-2-closeout.md) |
| Sprint 3 -- Multi-source: SEC EDGAR, TCMB EVDS, TuIK, /v1/filings | [`docs/sprint-3-closeout.md`](docs/sprint-3-closeout.md) |

---

## License

This repository is private. All data, AI summaries, sentiment scores, and
analyses produced by the FinEventa API are for informational purposes only and
do not constitute investment advice. KAP data usage is subject to MKK licensing
terms; `KAP_SCRAPING_ENABLED` defaults to `false` in production.

(c) 2026 FinEventa. All rights reserved.
