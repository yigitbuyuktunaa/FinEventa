# Configuration

> Tüm environment variable'lar, default'ları, prod/dev farkları ve nereden okunduğu.

Konfig kaynak kodu: [`api/app/config.py`](../api/app/config.py) — Pydantic Settings.

---

## Yükleme Sırası

1. `.env` dosyası (development) — repo kökünde değil, `api/.env` veya cwd'de
2. OS environment variables (production override)
3. `get_settings()` cache'ledikten sonra Settings instance'ı global; test'lerde değiştirmek için `get_settings.cache_clear()` çağrılır

Production'da `.env` yok. Tüm secret Railway'in secret manager'ından env olarak iniyor.

---

## Required (set edilmezse boot fail eder)

| Var | Açıklama | Örnek |
|---|---|---|
| `DATABASE_URL` | Async Postgres DSN (asyncpg driver) | `postgresql+asyncpg://borsadata:borsadata@localhost:5432/borsadata` |
| `REDIS_URL` | Redis DSN | `redis://localhost:6379/0` (lokal) / `rediss://upstash...` (prod) |
| `APP_SECRET_KEY` | Token signing key, en az 32 byte | `python -c "import secrets; print(secrets.token_hex(32))"` ile üret |

---

## Optional (default'ları var)

### Database

| Var | Default | Açıklama |
|---|---|---|
| `DATABASE_URL_SYNC` | otomatik türetilir | Alembic için sync psycopg2 DSN. Boş bırakılırsa `env.py` `DATABASE_URL`'deki `asyncpg`'yi `psycopg2`'ye çevirir. |

### Redis

| Var | Default | Açıklama |
|---|---|---|
| `REDIS_MAX_CONNECTIONS` | `20` | Redis pool max connection. Trafik artarsa yükselt (ama Upstash plan limit'ine dikkat). |

### AI

| Var | Default | Açıklama |
|---|---|---|
| `ANTHROPIC_API_KEY` | `None` | Claude API key. Boşsa AI worker `MissingAPIKeyError` ile satırı `failed` işaretler, normal çalışmaya devam eder. |
| `OPENAI_API_KEY` | `None` | OpenAI failover key. Anthropic timeout/5xx'lerinde GPT-4o-mini'ye düşülmesi için gerekli. Boşsa Anthropic exhausted → `AIUpstreamError`. |
| `AI_PRIMARY_MODEL` | `claude-haiku-4-5-20251001` | Anthropic primary model. `MODEL_PRICING_PER_MTOK` keys'inden biri olmalı, yoksa boot fail. Sonnet 4.6'ya geçmek için: `claude-sonnet-4-6`. |

Şu an pricing tablosunda kayıtlı model'ler:

- `claude-haiku-4-5-20251001` — $0.80 / $4.00 per MTok input/output
- `claude-sonnet-4-6` — $3.00 / $15.00 per MTok input/output
- `gpt-4o-mini` (failover) — $0.15 / $0.60 per MTok

Yeni model eklemek için bkz. [`api/app/utils/costs.py`](../api/app/utils/costs.py).

### Billing

| Var | Default | Açıklama |
|---|---|---|
| `STRIPE_SECRET_KEY` | `None` | Stripe sk_live_/sk_test_. Sprint 3 öncesi kullanılmıyor. |
| `STRIPE_WEBHOOK_SECRET` | `None` | Webhook signature secret (whsec_). Webhook handler yazılırken zorunlu olacak. |

### Email

| Var | Default | Açıklama |
|---|---|---|
| `RESEND_API_KEY` | `None` | Resend transactional email key. Henüz kullanılmıyor (signup flow gelince). |

### App

| Var | Default | Açıklama |
|---|---|---|
| `APP_ENV` | `development` | `development` / `staging` / `production`. `production` ise Redis TLS zorunlu, `/docs` + `/redoc` kapatılır. |
| `DEBUG` | `false` | Boolean. `true` ise log level DEBUG, JSON logs off. **Production'da `false` olmalı.** |
| `INTERNAL_ADMIN_TOKEN` | `None` | `/internal/status` Bearer token. Boşsa internal endpoint 404 döner. Production'da Railway secret olarak set edilmeli. |

### CORS

| Var | Default | Açıklama |
|---|---|---|
| `CORS_ALLOWED_ORIGINS` | `["http://localhost:3000", "http://localhost:5173"]` | Comma-separated veya JSON array string. Production'da `*` yasak (validator yok ama policy var, CLAUDE.md §6.5). |

Format örnekleri:

```bash
# Comma-separated
CORS_ALLOWED_ORIGINS=https://borsadata.io,https://www.borsadata.io

# JSON array
CORS_ALLOWED_ORIGINS=["https://borsadata.io","https://www.borsadata.io"]
```

### Monitoring

| Var | Default | Açıklama |
|---|---|---|
| `SENTRY_DSN` | `None` | Set edilince Sentry init, `traces_sample_rate=0.1`. Boşsa hata tracking yok (lokal dev için ok). |

### Scraper

| Var | Default | Açıklama |
|---|---|---|
| `KAP_FIXTURE_MODE` | `false` | `true` (veya `1`) → scraper KAP'a gitmez, `tests/fixtures/` HTML'lerini okur. CI ve unit testler için zorunlu. |
| `KAP_SCRAPER_INTERVAL_SECONDS` | `30` | Scraper polling aralığı. Production'da düşürme; KAP rate limit yapabilir. |

---

## Validator'lar

`Settings` Pydantic model'inde iki post-init validator var:

### `_validate_redis_tls_in_production`

```python
if APP_ENV == "production" and not REDIS_URL.startswith("rediss://"):
    raise ValueError("REDIS_URL must use TLS in production (rediss:// scheme required)")
```

Upstash production endpoint'leri `rediss://` zorunlu kılar. Lokal `redis://localhost` development'ta sorun değil.

### `_validate_ai_primary_model_registered`

```python
if AI_PRIMARY_MODEL not in MODEL_PRICING_PER_MTOK:
    raise ValueError(f"AI_PRIMARY_MODEL '{...}' is not registered in MODEL_PRICING_PER_MTOK.")
```

Boot'ta yanlış model ismini yakalar — çalışma zamanında cost hesabı patlamaz, app hiç ayağa kalkmaz.

---

## Production vs Development Farkları

| Davranış | Development | Production |
|---|---|---|
| `/docs` (Swagger) | Açık | **Kapalı** |
| `/redoc` | Açık | **Kapalı** |
| Redis scheme | `redis://` | `rediss://` (zorunlu, validator) |
| Logs | Pretty | JSON (structured) |
| `DEBUG` | İzinli | `false` olmalı (manuel discipline) |
| CORS origin | localhost | borsadata.* domain'leri |
| Sentry | Opsiyonel | Zorunlu (DSN set edilmeli) |
| Stripe keys | `sk_test_` | `sk_live_` |

---

## Production Env Set Etme (Railway)

Railway dashboard → service → Variables sekmesi.

Minimum production set:

```bash
DATABASE_URL=postgresql+asyncpg://...supabase.co:5432/postgres
DATABASE_URL_SYNC=postgresql+psycopg2://...supabase.co:5432/postgres
REDIS_URL=rediss://default:xxx@xxx.upstash.io:6379
APP_ENV=production
APP_SECRET_KEY=<openssl rand -hex 32>
DEBUG=false
CORS_ALLOWED_ORIGINS=https://borsadata.io,https://www.borsadata.io,https://docs.borsadata.io
SENTRY_DSN=https://xxx@sentry.io/project-id

# AI
ANTHROPIC_API_KEY=sk-ant-...
OPENAI_API_KEY=sk-...                    # failover, optional ama önerilen
AI_PRIMARY_MODEL=claude-haiku-4-5-20251001  # veya claude-sonnet-4-6
INTERNAL_ADMIN_TOKEN=<secrets.token_urlsafe(32)>

# Billing (Sprint 3 sonrası)
STRIPE_SECRET_KEY=sk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...
RESEND_API_KEY=re_...
```

Worker service'i aynı env set'ini paylaşır (Railway service-per-deploy değil, env shared).

---

## Env Var Audit Komutu

Çalışan container'ın gerçekten hangi env'leri gördüğünü doğrulamak için:

```bash
docker-compose exec api python -c "
from app.config import get_settings
s = get_settings()
for f in s.model_fields:
    v = getattr(s, f)
    if 'KEY' in f or 'SECRET' in f or 'URL' in f:
        v = '***' if v else None
    print(f'{f:30} = {v}')
"
```

Secret'lar masked döner; key set'li mi değil mi gör.
