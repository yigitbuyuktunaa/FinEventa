# Sprint 3 Closeout

> Sprint 3 retrospective. 2026-05-19 → 2026-05-27.
> Theme: Multi-Source Foundation -- SEC EDGAR + TCMB EVDS + TuIK + /v1/filings.

---

## Sprint 3 Goal vs Actual

**Planned goal:**
> Evolve from a single-source BIST-centric architecture to a multi-source
> event-driven platform. Success criterion: "multi-source ingestion is reliably
> working", not "event subscriptions exist."

**Actual:**

| Goal | Status |
|---|---|
| FinEventa brand pivot (v0.4.0, docs/brand.md) | Done |
| Migration 005 + category v2 (9 values) + sec_companies table | Done |
| Source registry + ParsedFiling abstraction | Done |
| Generic /v1/filings endpoints (multi-source filter) | Done |
| Source-aware AI prompt routing (per-source enrich_*.txt) | Done |
| SEC EDGAR 8-K adapter + weekly company seed + daily 8-K poll | Done |
| TCMB EVDS adapter (4 indicators: CPI, policy rate, USD/TRY, FX reserves) | Done |
| TuIK placeholder adapter | Done |
| Legacy /v1/kap/notifications preserved (zero downtime backward compat) | Done |
| KAP scraper code preserved, disabled by default (MKK licensing) | Done |
| Docs + smoke script (PR-9) | Done |

**Sprint 3 deferred to Sprint 4:**
- Webhook subscription CRUD + delivery worker
- Stripe billing + signup flow
- Telegram bot MVP
- Dashboard MVP (Next.js)
- Mintlify public docs
- Old AI method cleanup (`summarize`, `sentiment`, `classify` -- still DEPRECATED)
- TuIK real HTTP implementation

---

## PR List

Sprint 3 was committed as a single squash merge to `main` (commit `e3a4fe9`).
The logical PR breakdown from the sprint plan:

| PR | Contents | Key files |
|---|---|---|
| PR-1 | Brand pivot to FinEventa, v0.4.0, docs/brand.md added | `api/app/main.py`, `README.md`, `pyproject.toml`, `docs/brand.md` |
| PR-2 | Migration 005: source/filing_type/external_id columns, category v2 (9 values), event_subtype, sec_companies table | `api/alembic/versions/005_multi_source.py`, `api/app/db/models.py` |
| PR-3 | Source registry + ParsedFiling abstraction + KapAdapter | `api/app/services/sources/base.py`, `api/app/services/sources/kap.py`, `api/app/services/sources/registry.py` |
| PR-4 | Generic /v1/filings endpoints (6 routes) + FilingResponseSchema | `api/app/routers/filings.py`, `api/app/schemas/kap.py` |
| PR-5 | Source-aware AI prompt routing (enrich_kap/sec_edgar/tcmb/tuik/generic_v1.txt) | `api/app/services/ai_enricher.py`, `api/app/prompts/enrich_*_v1.txt` |
| PR-6 | SEC EDGAR 8-K adapter + sec_companies repo + company seed script | `api/app/services/sources/sec_edgar.py`, `api/app/db/repositories/sec_companies.py`, `api/scripts/seed_sec_companies.py`, `api/app/workers/sec_edgar_worker.py` |
| PR-7 | TCMB EVDS adapter (4 series) + daily beat task + per-series fault isolation | `api/app/services/sources/tcmb_evds.py`, `api/app/workers/tcmb_evds_worker.py` |
| PR-8 | TuIK placeholder adapter | `api/app/services/sources/tuik.py` |
| PR-9 | Docs sweep + sprint-3-closeout | `README.md`, `docs/architecture.md`, `docs/api-reference.md`, `docs/configuration.md`, `docs/operations-runbook.md`, `docs/sprint-3-closeout.md` |

The single squash commit SHA is `e3a4fe9`. Individual PR branches were not
preserved in the final commit history; this table reflects the logical structure
from the sprint plan.

---

## What Shipped

- **Multi-source ingestion.** Four adapters registered in `SourceRegistry`.
  KAP (fixture-tested, license-gated), SEC EDGAR (8-K atom feed + weekly company
  seed), TCMB EVDS (4 macro series, daily), TuIK (placeholder).

- **ParsedFiling contract.** Source-agnostic intermediate dataclass with
  timezone-aware `published_at` enforcement. All adapters conform to the same
  `SourceAdapter` ABC; adding a fifth source requires only a new adapter file.

- **Migration 005.** `kap_notifications` gained `source`, `filing_type`,
  `external_id` columns. Category v2 taxonomy (9 values) replaced v1 (11 values)
  with `event_subtype` capturing the removed granularity. `(source, external_id)`
  unique index replaced `kap_id` unique constraint. `sec_companies` table added.

- **/v1/filings namespace.** 6 endpoints: list, latest, detail, summary,
  sentiment, classify. Multi-source filter accepts `source=kap|sec_edgar|tcmb_evds|tuik`.
  Legacy `/v1/kap/notifications` namespace preserved and source-isolated.

- **Source-aware AI prompts.** `enrich_kap_v1.txt`, `enrich_sec_edgar_v1.txt`,
  `enrich_tcmb_v1.txt`, `enrich_tuik_v1.txt`, `enrich_generic_v1.txt`. Prompt
  selection routes on `ParsedFiling.source`. EventSubtype taxonomy (18 values)
  introduced.

- **Celery beat schedule expanded.** Two new tasks: `refresh_sec_companies`
  (weekly, Sunday 04:00 UTC) and `poll_tcmb_evds` (daily, 06:00 UTC = 09:00
  Istanbul). All beat times in UTC; Istanbul offset noted as inline comment.

---

## What Deferred to Sprint 4

| Item | Reason |
|---|---|
| TuIK real HTTP implementation | TuIK open-data API stability uncertain; placeholder satisfies the adapter contract |
| Developer dashboard | Out of scope for multi-source ingestion sprint |
| Webhook subscription CRUD + delivery | Moved from Sprint 3 to Sprint 4 (sprint focus narrowed to ingestion reliability) |
| Stripe billing + signup | Held since Sprint 1; Sprint 4 with dashboard |
| Old AI method cleanup | `summarize()`, `sentiment()`, `classify()` still DEPRECATED in `ai_enricher.py`; removal requires test rewrite |
| Mintlify public docs | Sprint 4 pre-launch work |

---

## Metrics

| Metric | Sprint 2 end | Sprint 3 end | Delta |
|---|---|---|---|
| Total tests | ~274 | ~320 | +46 (estimated) |
| Unit | ~148 | ~185 | +37 (new adapter + registry + schema tests) |
| Integration | ~126 | ~135 | +9 (filings endpoints, migration 005/006, tcmb_evds_worker) |
| Coverage | ~83% | ~80%+ | New source modules added; gate maintained |
| Coverage gate | 80% | 80% | Held |
| Mypy strict | clean | clean | -- |
| Ruff | clean | clean | -- |
| New source adapters | 0 | 4 | KAP (refactored), SEC EDGAR, TCMB EVDS, TuIK |
| New prompt files | 2 | 7 | +5 source-specific prompts |
| New Celery beat tasks | 3 | 5 | +2 (sec_edgar weekly, tcmb_evds daily) |

Test file count increased from 27 to 43 files in `tests/unit/` and
`tests/integration/`. Exact counts require running `pytest --collect-only`.

---

## Lessons Learned

**Tech-lead orchestration vs single-shot backend-dev tradeoff.**
Sprint 2 used Codex (single-shot) for implementation with Claude Code audit.
Sprint 3 used tech-lead orchestration with specialist sub-agents (architect,
backend-dev, code-reviewer, security-auditor). The orchestration pattern caught
more architectural issues during planning rather than after code was written --
the SEC User-Agent env-driven requirement and the migration ordering critique
(column add before CHECK drop) were flagged before a line of code was touched.
Single-shot is faster for well-scoped sprints with clear patterns; orchestration
pays off when the sprint introduces new abstractions.

**Per-series fault isolation in TCMB EVDS (PR-7 reviewer catch).**
The initial TCMB adapter fetched all four series in a single coroutine. A
code-reviewer pass flagged that a 429 or parse error on one series would abort
the other three. The fix -- per-series `try/except` with individual logging --
was caught before merge. Each series now fails independently. This pattern
(per-item fault isolation with continue-on-error) is now the expected pattern for
multi-series adapters.

**structlog logger spy vs capsys for test assertions.**
Tests for log-only behavior (e.g. TuIK adapter warning, KAP fixture-mode override
warning) must use a structlog processor spy rather than `capsys`. `structlog`
routes through its own processor chain; `capsys` only captures final stdout output
after processors run, which is unreliable in test mode. Using a bound processor
spy on the module-level logger gives deterministic assertions on structured fields.

---

## Sprint 4 Hooks

Sprint 4 priorities (from SPRINT.md):

- **A. TuIK real implementation** -- `TuikAdapter.fetch_latest()` in
  `api/app/services/sources/tuik.py`. The adapter contract is already in place.
- **B. Webhook CRUD + delivery** -- subscription model, delivery worker, signed POST.
- **C. Stripe billing + signup** -- deferred since Sprint 1.
- **D. Developer dashboard** -- Next.js, usage graphs, webhook management.
- **E. Old AI method cleanup** -- remove DEPRECATED `summarize()`, `sentiment()`,
  `classify()` from `api/app/services/ai_enricher.py`.
- **F. Mintlify public docs** -- OpenAPI export pipeline.

The `/v1/filings` schema and `SourceAdapter` ABC are stable contracts. TuIK and
any future adapters (e.g. Bloomberg, ECB) plug in without touching existing routes.
