# Operations Runbook

> Deploy, smoke test, Celery beat tasks, source enable/disable, AI model swap,
> Redis/Postgres incident response, worker monitoring. Production is not yet
> live but the runbook is maintained so we do not write it from scratch at
> launch.

---

## Pre-Deploy Checklist

Before deploying `main` to production:

- [ ] CI green (`gh pr checks` or GitHub Actions page)
- [ ] `main` locally up-to-date (`git pull --ff-only origin main`)
- [ ] New migration? `ls api/alembic/versions/ | sort | tail -5`
- [ ] New env var? `git diff HEAD~1 api/app/config.py` -- look for new `Field(` entries
- [ ] Breaking change? Search conventional commits for `feat!:` or `BREAKING CHANGE:`
- [ ] Coverage not regressed? Check `coverage.xml` in CI artifacts
- [ ] Source flags match intended deployment? Verify `KAP_SCRAPING_ENABLED`,
  `SEC_EDGAR_ENABLED`, `TCMB_EVDS_ENABLED` in Railway Variables

---

## Deploy (Railway)

### Manual Deploy

```bash
railway login
railway link finevent-api               # first time only
railway up                               # api service
railway up --service worker              # worker service
```

### Migration

Run after each deploy that includes a new Alembic revision:

```bash
railway run alembic upgrade head --service api
```

Migration is idempotent: running `upgrade head` twice on the same revision is a
no-op. Rollback: `railway run alembic downgrade -1 --service api`. If a data
migration is included, prefer fix-forward over rollback.

### Rollback

- **Image:** Railway dashboard -> Deployments -> previous deploy -> Redeploy
- **Migration:** `railway run alembic downgrade -1 --service api` (data migrations
  may be lossy; assess before running)

---

## Smoke Test (Post-Deploy)

Run `api/scripts/smoke.sh` after every deploy. The script performs a pre-flight
Docker check and then verifies the following:

1. `/v1/health` returns `{"status": "ok"}`
2. Unauthenticated request returns `401`
3. Authenticated request to `/v1/companies?limit=1` returns data
4. `/v1/filings/latest` returns a list (may be empty on a fresh deploy)
5. `/v1/kap/notifications?limit=1` returns a list (backward compat check)
6. Rate limit headers (`X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`)
   are present on authenticated responses
7. `/v1/usage` returns `{"period": "today_utc"}`

```bash
BASE=https://api.finevent.io KEY=bdt_live_xxx_smoke ./api/scripts/smoke.sh
```

Note: `api/scripts/smoke.sh` is created in Sprint 3 PR-9. If the file does not
exist, use the manual curl set in the section below.

### Manual Smoke Curl Set

```bash
BASE=https://api.finevent.io
KEY=bdt_live_xxx

# Health
curl -s $BASE/v1/health | jq '.status'
# expected: "ok"

# Auth (no key)
curl -s -o /dev/null -w "%{http_code}\n" $BASE/v1/companies
# expected: 401

# Auth (valid key)
curl -s -H "Authorization: Bearer $KEY" "$BASE/v1/companies?limit=1" | jq '.data | length'
# expected: 1

# Multi-source filings
curl -s -H "Authorization: Bearer $KEY" "$BASE/v1/filings/latest?limit=5" | jq '.data | length'
# expected: 0-5

# KAP backward compat
curl -s -H "Authorization: Bearer $KEY" "$BASE/v1/kap/notifications?limit=1" | jq '.data | length'
# expected: 0 or 1 (may be 0 if KAP scraping disabled)

# Rate limit headers
curl -s -I -H "Authorization: Bearer $KEY" "$BASE/v1/companies?limit=1" | grep -i x-ratelimit
# expected: X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Reset

# Usage
curl -s -H "Authorization: Bearer $KEY" "$BASE/v1/usage" | jq '.data.period'
# expected: "today_utc"
```

Any failure: check Sentry, then Railway logs.

---

## Celery Beat Schedule

| Task | Cadence | UTC schedule | Purpose |
|---|---|---|---|
| `enqueue_pending_enrichments` | Every 60s | Continuous | Claims up to 50 `pending` rows, dispatches `enrich_notification` tasks |
| `rescue_orphan_processing` | Every 300s | Every 5 min | Resets `processing` rows older than 10 min to `pending`; `last_error='orphan_recovered'` |
| `refresh_sec_companies` | Weekly | Sunday 04:00 UTC | Refreshes `sec_companies` from SEC `company_tickers.json` |
| `poll_sec_filings` | Every 60s | Continuous | Polls the SEC current 8-K atom feed (single request) and upserts new filings |
| `poll_tcmb_evds` | Hourly | Top of every hour | Fetches TCMB EVDS series for `TCMB_EVDS_LOOKBACK_DAYS` days back |

`poll_sec_filings` runs every minute: the 8-K atom feed is a single request, so
1 req/min stays far inside SEC's 10 req/s fair-access policy and keeps the feed
fresh during US market hours. `poll_tcmb_evds` runs hourly: TCMB data is mostly
daily or slower, so the UPSERT overwrites unchanged values harmlessly and catches
same-day USD/TRY revisions instead of waiting for the next morning.

Beat runs in the same process as the Celery worker via `-B`. To scale workers
horizontally, move Beat to a separate process:

```bash
# In one container
celery -A app.workers.celery_app beat -l info

# In worker containers
celery -A app.workers.celery_app worker -l info
```

---

## Enabling or Disabling a Source

All source adapters are controlled by environment flags. No code change required.

### Enable a source

```bash
# Example: enable TCMB EVDS
railway variables set TCMB_EVDS_ENABLED=true --service worker
railway variables set TCMB_EVDS_API_KEY=<your-key> --service worker
railway restart --service worker
```

Then confirm the adapter is registered:

```bash
railway logs --service worker -n 100 | grep -i "tcmb"
# Look for: no "tcmb_evds_api_key_missing" error
# Look for: "poll_tcmb_evds" task scheduling log on next beat tick
```

### Disable a source

```bash
# Example: disable SEC EDGAR
railway variables set SEC_EDGAR_ENABLED=false --service worker
railway restart --service worker
```

Existing rows from that source remain in the DB; they continue to be visible
via `/v1/filings?source=sec_edgar`. Disabling only stops new ingestion.

---

## Source-Specific Failure Modes

### KAP -- scraper rate-limited

Symptom: `kap_scraper_http_error` log events with status 429 or connection errors.

Mitigation:
- Increase `KAP_SCRAPER_INTERVAL_SECONDS` (default 30; try 60-120)
- Check if `KAP_FIXTURE_MODE=true` is accidentally set in production (it would
  suppress live fetches silently)
- If rate-limited for extended period: set `KAP_SCRAPING_ENABLED=false` until
  resolved; existing data remains accessible

### SEC EDGAR -- 429 throttling

The adapter enforces 10 req/s internally (asyncio Lock with time enforcement).
If SEC still returns 429:
- Check worker logs for `sec_edgar_rate_limit` events
- The adapter uses tenacity retry with exponential backoff; transient 429s
  resolve automatically
- If persistent: reduce fetch frequency by increasing `refresh_sec_companies`
  schedule interval (requires code change in `celery_app.py`)

### TCMB EVDS -- revisions overwriting prior data

TCMB revises historical data points after publication. The adapter uses
`(source, external_id)` upsert, so re-fetching a lookback window silently
overwrites prior values. This is correct behavior.

If you need to compare pre-revision vs post-revision values, query the
enrichment history via `kap_enrichments` (creation timestamp preserved).

`TCMB_EVDS_LOOKBACK_DAYS` controls how far back each daily poll reaches. Default
is 7 days, sufficient to catch monthly/weekly revisions. Increase for longer
revision windows:

```bash
railway variables set TCMB_EVDS_LOOKBACK_DAYS=30 --service worker
```

### TuIK -- placeholder no-op

TuIK adapter always returns an empty list and logs `tuik_adapter_placeholder`
on each beat tick. This is expected Sprint 3 behavior. If `TUIK_ENABLED=true`,
the warning will appear in logs every poll cycle; this is noise, not an error.

Disable if the log noise is disruptive:

```bash
railway variables set TUIK_ENABLED=false --service worker
railway restart --service worker
```

---

## Inspecting AI Enrichment Failures

### Find failed rows

```bash
docker compose exec postgres psql -U finevent -d finevent -c "
SELECT id, ticker, source, last_error, processing_attempts
FROM kap_notifications
WHERE enrichment_status = 'failed'
ORDER BY fetched_at DESC
LIMIT 20;
"
```

Or via internal status endpoint:

```bash
curl -H "Authorization: Bearer $INTERNAL_ADMIN_TOKEN" \
  https://api.finevent.io/internal/status | jq '.data.enrichment_status_counts'
```

### Manual reprocess

```bash
# Reprocess a single filing
docker compose exec api python scripts/reprocess.py --id 12345

# Reprocess all failed rows up to 100
docker compose exec api python scripts/reprocess.py --status failed --limit 100

# Reprocess failed rows for a specific ticker
docker compose exec api python scripts/reprocess.py --ticker AKBNK --status failed
```

The script deletes the enrichment row, resets `enrichment_status` to `pending`,
and clears `processing_attempts` and `last_error`. The next Beat tick will pick
it up. `--limit` is capped at 500; run multiple times for larger batches.

### Common failure causes

| `last_error` value | Cause | Fix |
|---|---|---|
| `orphan_recovered` | Worker crashed mid-task | No action; auto-recovered |
| `missing_api_key` | `ANTHROPIC_API_KEY` not set | Set the key, restart worker, reprocess |
| `ai_parse_error: ...` | AI returned non-conforming JSON | Usually transient; reprocess after backoff |
| `empty_content` | Filing had no text content | Permanent; investigate scraper |
| `anthropic_timeout` | Provider timeout exceeded 3 retries | Transient; reprocess |

---

## Worker Health

Worker has no HTTP health endpoint. Check by:

```bash
# 1. Process alive?
railway status --service worker
# Expected: RUNNING

# 2. Recent enrichments?
docker compose exec postgres psql -U finevent -d finevent -c "
SELECT enrichment_status, COUNT(*), MAX(fetched_at)
FROM kap_notifications
GROUP BY enrichment_status;
"

# 3. Pending backlog building up? (worker stuck)
docker compose exec postgres psql -U finevent -d finevent -c "
SELECT COUNT(*) FROM kap_notifications
WHERE enrichment_status = 'pending'
AND fetched_at < NOW() - INTERVAL '10 minutes';
"
# > 0 with no decrease over time = alarm
```

Use the internal status endpoint for a richer snapshot:

```bash
curl -H "Authorization: Bearer $INTERNAL_ADMIN_TOKEN" \
  https://api.finevent.io/internal/status
```

---

## AI Model Swap

```bash
# Switch to Sonnet 4.6 (3.75x more expensive)
railway variables set AI_PRIMARY_MODEL=claude-sonnet-4-6 --service worker
railway restart --service worker

# Revert to Haiku
railway variables set AI_PRIMARY_MODEL=claude-haiku-4-5-20251001 --service worker
railway restart --service worker
```

Boot validator rejects unknown model identifiers -- a typo will cause the worker
to fail to start rather than silently using the wrong pricing. Check
`MODEL_PRICING_PER_MTOK` in `api/app/utils/costs.py` before setting a new model.

---

## Kill Switch -- Stop All AI Enrichment

Remove or blank both AI keys and restart the worker:

```bash
railway variables set ANTHROPIC_API_KEY="" --service worker
railway variables set OPENAI_API_KEY="" --service worker
railway restart --service worker
```

Pending rows will be marked `failed`. API endpoints continue to serve stored
results. Cost stops immediately.

To resume, restore the keys, restart, then reprocess failed rows:

```bash
docker compose exec api python scripts/reprocess.py --status failed --limit 500
```

---

## Redis Down Incident

**Behavior:** Rate limiting is affected. Auth (Postgres) and usage tracking
(Postgres) continue unaffected.

- Rate limit: fail-open -- swallowed + Sentry capture + warn log + request passes.
  Temporary unlimited access; accepted tradeoff (cost protection, not revenue gate).
- Auth: unaffected (ApiKey lookup is Postgres).
- Usage tracking: unaffected (ApiUsage insert is Postgres).

**Steps:**
1. Check Upstash dashboard for uptime and connection count.
2. Connection limit hit? Reduce `REDIS_MAX_CONNECTIONS` or upgrade plan.
3. TLS issue? `REDIS_URL` must start with `rediss://` in production.
4. Transient: wait and monitor; rate limiting self-recovers when Redis comes back.
5. Extended outage (>30 min): post status page update.

---

## Postgres Down Incident

**Behavior:** API returns `500` on all endpoints. Worker stops. `/v1/health`
returns `{"status": "degraded"}` with `postgres: "down"`.

**Steps:**
1. Check Supabase dashboard for uptime and connection count.
2. `pg_stat_activity` count -- connection pool exhaustion?
3. Disk full? Check Supabase usage tab.
4. Transient: wait.
5. Extended outage (>1h): post status page update, prepare RCA.

---

## AI Provider Down

**Anthropic down:**
- `enrich_notification` retries 3x then marks row `failed`. Worker stays alive.
- If `OPENAI_API_KEY` is set, falls back to GPT-4o-mini.
- API endpoints return stored results -- not affected for already-enriched rows.
- Sentry: `ai_anthropic_failed_falling_over_to_openai` warning count increases.

**Cost spike:**

```bash
railway logs --service worker -n 10000 | \
  jq -c 'select(.event == "ai_worker_cost_recorded") | .total_cost_usd' | \
  awk '{sum+=$1} END {print sum}'
```

If spike is unexpected:
- Check `AI_PRIMARY_MODEL` -- was it changed to a pricier model?
- Check scraper volume -- abnormally high KAP/SEC intake?
- Worst case: blank `ANTHROPIC_API_KEY` (kill switch above).

---

## Sentry

`SENTRY_DSN` must be set in production. Every uncaught exception goes automatically.
Manual captures at fail-open paths (rate limit, usage tracking Redis failure).

Dashboard: filter by `tags.environment: production`. `traces_sample_rate=0.1`
means performance traces are 10% sampled.

---

## Railway Logs

```bash
railway logs                              # live tail
railway logs --service api -n 200         # api last 200 lines
railway logs --service worker -n 200      # worker last 200 lines
```

Filter with `jq`:

```bash
# API errors only
railway logs --service api -n 1000 | jq -c 'select(.level == "error")'

# Worker enrichment cost per run
railway logs --service worker -n 1000 \
  | jq -c 'select(.event == "ai_worker_cost_recorded") | {id: .notification_id, cost: .total_cost_usd}'

# TCMB poll results
railway logs --service worker -n 500 | jq -c 'select(.event | startswith("tcmb"))'
```

---

## New Migration Deploy

```bash
# 1. Test locally
cd api
DATABASE_URL_SYNC=postgresql+psycopg2://finevent:finevent@localhost:5432/finevent alembic upgrade head
DATABASE_URL_SYNC=... alembic downgrade -1
DATABASE_URL_SYNC=... alembic upgrade head

# 2. Push, CI green

# 3. Production
railway run alembic upgrade head --service api
```

Long-running migrations (large table alters) should be scheduled during low-traffic
windows. Read-only mode is not yet implemented (Sprint 4).

---

## Initial Backfill

BIST 30 last 6 months:

```bash
docker compose exec api python scripts/initial_backfill.py \
  --from 2025-11-27 \
  --to 2026-05-27
```

With explicit tickers:

```bash
docker compose exec api python scripts/initial_backfill.py \
  --tickers AKBNK,GARAN,THYAO \
  --from 2026-05-01 \
  --to 2026-05-15
```

Features: `BIST 30` market filter from companies table, `.kap_backfill_checkpoint.json`
resume support, 1 req/s default throttle, per-day `try/except` with rollback so a
single bad slice does not abort the whole run.

Run after single-call AI is confirmed working in production (avoids paying for
3-call enrichment on historical data).

---

## Database Backup and Restore

Supabase runs daily automated backups (Pro plan). Manual restore:

1. Supabase dashboard -> Database -> Backups
2. Select restore point
3. Restore to a branch DB (does not overwrite production)
4. Test on branch, then promote

Manual `pg_dump`:

```bash
pg_dump -U postgres -h <supabase-host> -d postgres -F c -f backup.dump
```

---

## SEC Company Seed (First Deploy)

Before the weekly Beat task runs for the first time, seed the `sec_companies`
table manually:

```bash
docker compose exec api python scripts/seed_sec_companies.py
```

This downloads `company_tickers.json` from SEC and populates the table. The
weekly `refresh_sec_companies` Beat task keeps it current thereafter.
