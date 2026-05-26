# Configuration

> All environment variables, defaults, per-source enable flags, and production
> validators. Config source: [`api/app/config.py`](../api/app/config.py) --
> Pydantic Settings.

---

## Loading Order

1. `.env` file (development) -- expected at `api/.env` or cwd
2. OS environment variables (override `.env`)
3. `get_settings()` caches the `Settings` instance with `lru_cache(maxsize=1)`.
   Tests override settings by calling `get_settings.cache_clear()` after
   patching the environment.

Production has no `.env` file. All secrets come from Railway's secret manager.

---

## Required (boot fails if unset)

| Var | Description | Example |
|---|---|---|
| `DATABASE_URL` | Async PostgreSQL DSN (asyncpg driver) | `postgresql+asyncpg://finevent:finevent@localhost:5432/finevent` |
| `REDIS_URL` | Redis DSN | `redis://localhost:6379/0` (local) / `rediss://...upstash.io:6379` (prod) |
| `APP_SECRET_KEY` | Token signing key; minimum 32 bytes | `python -c "import secrets; print(secrets.token_hex(32))"` |

---

## Optional

### Database

| Var | Default | Description |
|---|---|---|
| `DATABASE_URL_SYNC` | auto-derived | Sync psycopg2 DSN for Alembic. When absent, `env.py` rewrites `asyncpg` to `psycopg2` in `DATABASE_URL`. |

### Redis

| Var | Default | Description |
|---|---|---|
| `REDIS_MAX_CONNECTIONS` | `20` | Redis pool size. Increase only if Upstash plan supports it. |

### AI

| Var | Default | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | `None` | Claude API key. When absent, enrichment worker marks rows `failed` and logs `missing_api_key`. Worker stays alive. |
| `OPENAI_API_KEY` | `None` | OpenAI failover key. When Anthropic exhausts retries, falls back to GPT-4o-mini. When absent, Anthropic failure raises `AIUpstreamError`. |
| `AI_PRIMARY_MODEL` | `claude-haiku-4-5-20251001` | Anthropic model identifier. Must be registered in `app/utils/costs.py MODEL_PRICING_PER_MTOK`; boot fails otherwise. |

Registered models:
- `claude-haiku-4-5-20251001` -- $0.80 / $4.00 per MTok input/output
- `claude-sonnet-4-6` -- $3.00 / $15.00 per MTok input/output
- `gpt-4o-mini` (failover) -- $0.15 / $0.60 per MTok

To add a model: edit [`api/app/utils/costs.py`](../api/app/utils/costs.py).

### Billing

| Var | Default | Description |
|---|---|---|
| `STRIPE_SECRET_KEY` | `None` | Stripe secret key (`sk_live_` or `sk_test_`). Not yet used; signup flow ships in Sprint 4. |
| `STRIPE_WEBHOOK_SECRET` | `None` | Webhook endpoint signing secret (`whsec_`). Required when webhook handler is added. |

### Email

| Var | Default | Description |
|---|---|---|
| `RESEND_API_KEY` | `None` | Resend transactional email key. Not yet used; signup flow ships in Sprint 4. |

### App

| Var | Default | Description |
|---|---|---|
| `APP_ENV` | `development` | `development` / `staging` / `production`. Controls `/docs` visibility, TLS enforcement, log format. |
| `DEBUG` | `false` | Debug mode. Must be `false` in production. |
| `INTERNAL_ADMIN_TOKEN` | `None` | Bearer token for `/internal/*` endpoints. When unset, those endpoints return `404`. Production requires length >= 32 chars (validator enforced). |

### CORS

| Var | Default | Description |
|---|---|---|
| `CORS_ALLOWED_ORIGINS` | `["http://localhost:3000", "http://localhost:5173"]` | Comma-separated or JSON array string. Wildcard `*` is prohibited in production (policy; no automated validator). |

Examples:

```bash
# Comma-separated
CORS_ALLOWED_ORIGINS=https://finevent.io,https://www.finevent.io

# JSON array
CORS_ALLOWED_ORIGINS=["https://finevent.io","https://www.finevent.io"]
```

### Monitoring

| Var | Default | Description |
|---|---|---|
| `SENTRY_DSN` | `None` | When set, Sentry is initialized with `traces_sample_rate=0.1`. Without it there is no error tracking. |

---

## KAP Scraper

| Var | Default | Description |
|---|---|---|
| `KAP_FIXTURE_MODE` | `false` | When `true` (or `1`), scraper reads from `tests/fixtures/` and does not contact KAP. Required in CI. Also auto-enables `KAP_SCRAPING_ENABLED` with a warning log. |
| `KAP_SCRAPING_ENABLED` | `false` | Master enable flag for the KAP source adapter. MKK licensing required for commercial use. `KAP_FIXTURE_MODE=true` overrides this for test/CI. |
| `KAP_SCRAPER_INTERVAL_SECONDS` | `30` | KAP polling interval. Do not lower in production; KAP may rate-limit. |

---

## Source Adapters (Sprint 3)

### SEC EDGAR

| Var | Default | Description |
|---|---|---|
| `SEC_EDGAR_ENABLED` | `false` | Enables the SEC EDGAR 8-K adapter. |
| `SEC_USER_AGENT` | `None` | Required by SEC EDGAR policy. Format: `'AppName contact@email.com'`. Without a valid User-Agent, SEC will rate-limit or ban requests. Required when `SEC_EDGAR_ENABLED=true` and `APP_ENV=production` (boot validator enforced). |

When `SEC_EDGAR_ENABLED=true` but `SEC_USER_AGENT` is empty in production, boot
raises:

```
ValueError: SEC_USER_AGENT is required when SEC_EDGAR_ENABLED=true in production.
```

In non-production environments the adapter is skipped at runtime with an error log
rather than crashing. This allows local development without the agent string set.

### TCMB EVDS

| Var | Default | Description |
|---|---|---|
| `TCMB_EVDS_ENABLED` | `false` | Enables the TCMB EVDS macro indicator adapter. |
| `TCMB_EVDS_API_KEY` | `None` | TCMB EVDS API key. Register at `https://evds2.tcmb.gov.tr`. Required when `TCMB_EVDS_ENABLED=true` and `APP_ENV=production` (boot validator enforced). Never logged. |
| `TCMB_EVDS_LOOKBACK_DAYS` | `7` | Days of history to re-fetch per beat run. Range 1-365. Default 7 gives revision-catch overlap for weekly/monthly series. |

When `TCMB_EVDS_ENABLED=true` but `TCMB_EVDS_API_KEY` is empty in production,
boot raises:

```
ValueError: TCMB_EVDS_API_KEY is required when TCMB_EVDS_ENABLED=true in production.
```

### TuIK

| Var | Default | Description |
|---|---|---|
| `TUIK_ENABLED` | `false` | Enables the TuIK adapter. Sprint 3 placeholder only; `fetch_latest()` always returns `[]`. Real implementation ships in Sprint 4. |

---

## Boot Validators

`Settings` has four post-init validators that raise `ValueError` if constraints
are violated. The app process fails to start if any validator fires.

| Validator | Condition |
|---|---|
| `_validate_redis_tls_in_production` | `APP_ENV=production` and `REDIS_URL` does not start with `rediss://` |
| `_validate_ai_primary_model_registered` | `AI_PRIMARY_MODEL` not in `MODEL_PRICING_PER_MTOK` |
| `_validate_internal_admin_token_entropy` | `APP_ENV=production` and `INTERNAL_ADMIN_TOKEN` set but shorter than 32 chars |
| `_validate_sec_user_agent_in_production` | `APP_ENV=production` and `SEC_EDGAR_ENABLED=true` but `SEC_USER_AGENT` empty |
| `_validate_tcmb_evds_api_key_in_production` | `APP_ENV=production` and `TCMB_EVDS_ENABLED=true` but `TCMB_EVDS_API_KEY` empty |

---

## Production vs Development

| Behavior | Development | Production |
|---|---|---|
| `/docs` (Swagger) | Open | Closed |
| `/redoc` | Open | Closed |
| Redis scheme | `redis://` | `rediss://` (TLS enforced by validator) |
| Logs | Pretty | JSON structured |
| `DEBUG` | Allowed | Must be `false` |
| CORS | localhost origins | Production domain list |
| Sentry | Optional | Required |
| Stripe keys | `sk_test_` | `sk_live_` |

---

## Production Env Set (Railway)

Minimum production variable set:

```bash
DATABASE_URL=postgresql+asyncpg://...supabase.co:5432/postgres
DATABASE_URL_SYNC=postgresql+psycopg2://...supabase.co:5432/postgres
REDIS_URL=rediss://default:xxx@xxx.upstash.io:6379
APP_ENV=production
APP_SECRET_KEY=<openssl rand -hex 32>
DEBUG=false
CORS_ALLOWED_ORIGINS=https://finevent.io,https://www.finevent.io

ANTHROPIC_API_KEY=sk-ant-...
AI_PRIMARY_MODEL=claude-haiku-4-5-20251001
OPENAI_API_KEY=sk-...

SENTRY_DSN=https://xxx@sentry.io/project-id
INTERNAL_ADMIN_TOKEN=<secrets.token_urlsafe(32)>

# KAP (requires MKK license)
KAP_SCRAPING_ENABLED=false

# SEC EDGAR
SEC_EDGAR_ENABLED=true
SEC_USER_AGENT=FinEventa contact@finevent.io

# TCMB EVDS
TCMB_EVDS_ENABLED=true
TCMB_EVDS_API_KEY=<key from evds2.tcmb.gov.tr>
TCMB_EVDS_LOOKBACK_DAYS=7

# TuIK (placeholder -- enable only if Sprint 4 is deployed)
TUIK_ENABLED=false

# Billing (Sprint 4 -- leave unset for now)
# STRIPE_SECRET_KEY=sk_live_...
# STRIPE_WEBHOOK_SECRET=whsec_...
# RESEND_API_KEY=re_...
```

Worker service shares the same environment (Railway env is per-service by default;
link them or duplicate the vars).

---

## Env Audit Command

Verify what env vars the running container actually sees:

```bash
docker compose exec api python -c "
from app.config import get_settings
s = get_settings()
for f in s.model_fields:
    v = getattr(s, f)
    if 'KEY' in f or 'SECRET' in f or 'URL' in f or 'TOKEN' in f:
        v = '***' if v else None
    print(f'{f:40} = {v}')
"
```

Secret fields are masked; you can confirm whether a key is set without exposing its value.

---

## Known Config Traps

1. `APP_ENV=production` with `REDIS_URL=redis://` -- boot fail (TLS validator).
2. Typo in `AI_PRIMARY_MODEL` -- boot fail (pricing table validator).
3. `DATABASE_URL` without `+asyncpg` -- SQLAlchemy tries sync driver, asyncio loop error.
4. `CORS_ALLOWED_ORIGINS=*` in production -- all origins allowed; no automated guard.
5. `DEBUG=true` in production -- log volume spike, performance trace overhead.
6. `SEC_EDGAR_ENABLED=true` in production without `SEC_USER_AGENT` -- boot fail.
7. `TCMB_EVDS_ENABLED=true` in production without `TCMB_EVDS_API_KEY` -- boot fail.
