# Architecture

> Sprint 1 sonu mimari snapshot'ı. Sistem değişince bu dosya da güncellenecek.

---

## Yüksek Seviye

İki Python süreci, iki state-ful servis, üç dış bağımlılık:

```
┌─────────────────┐     ┌──────────────────┐
│  kap.org.tr     │     │  Anthropic API   │
│  (HTML poll)    │     │  Claude Haiku /  │
└────────┬────────┘     │  Sonnet 4.6      │
         │              └────────▲─────────┘
         │ (interval=30s)        │
         │                       │ (AI calls)
         ▼                       │
┌─────────────────┐     ┌────────┴─────────┐
│ Scraper Worker  │     │  AI Worker       │
│ (asyncio loop)  │     │  (Celery + Beat) │
└────────┬────────┘     └────────┬─────────┘
         │ upsert                │ enrich
         ▼                       ▼
    ┌────────────────────────────────┐
    │  PostgreSQL 16                 │
    │  - companies                   │
    │  - kap_notifications           │
    │  - kap_enrichments             │
    │  - users / api_keys            │
    │  - subscriptions               │
    │  - api_usage                   │
    └────────────────┬───────────────┘
                     │
                     ▼
              ┌──────────────┐         ┌─────────────────┐
              │   FastAPI    │ <─────> │  Redis 7        │
              │   (uvicorn)  │         │  - rate limit   │
              └──────┬───────┘         │    sliding ZSET │
                     │                  │  - app cache    │
                     │                  │    (Sprint 3+)  │
                     │                  └─────────────────┘
                     ▼
              ┌──────────────┐
              │  HTTP client │
              │  (kullanıcı) │
              └──────────────┘

         ┌────────────────────────┐
         │  Sentry (errors)       │  ← her uncaught + fail-open warn
         │  Railway logs (stdout) │
         └────────────────────────┘
```

İki process aynı `app/` paketini içerir; ayrım `Dockerfile.api` vs `Dockerfile.worker` ile CMD üzerinden yapılır.

---

## Process Envanteri

| Process | Image | CMD | Sayı |
|---|---|---|---|
| API | `Dockerfile.api` | `uvicorn app.main:app --host 0.0.0.0 --port 8000` | 1 (Railway service `api`) |
| Worker | `Dockerfile.worker` | `celery -A app.workers.celery_app worker -B -l info` | 1 (Railway service `worker`) |

Worker tek instance, `worker_prefetch_multiplier=1`. Bu deliberately — paralel AI çağrılarının token bütçesini yememesi ve queue starvation'ı önlemek için. Volume artarsa worker'ı scale etmek yerine önce queue'lar bölünmeli (özetleme ayrı queue, sentiment ayrı queue vb.).

`-B` flag'i Celery Beat'i aynı process'te tutar. Tek instance için sorun değil; çoklu worker'a geçilirse Beat'i ayrı process'e taşımak gerekecek (yoksa scheduled task duplicate çıkar).

---

## Request Lifecycle (API tarafı)

```
HTTP request
  │
  ▼
┌─────────────────────┐
│ CORSMiddleware      │  ── origin allow-list (development hariç wildcard yasak)
└─────────┬───────────┘
          │
┌─────────▼───────────┐
│ UsageTrackingMW     │  ── start clock
│ (dispatch entry)    │     auth henüz çalışmadı, ctx == None
└─────────┬───────────┘
          │ call_next
          ▼
┌─────────────────────┐
│ Route resolution    │  ── FastAPI router match
└─────────┬───────────┘
          │
┌─────────▼───────────┐
│ Depends chain:      │
│   require_api_key   │  ── Bearer header parse → key_prefix lookup → bcrypt compare
│   ↓                 │     ApiKey.last_used_at sync, AuthContext bind to request.state
│   require_rate_     │
│   limit             │  ── Redis Lua: per-minute + per-month sliding ZSET atomic check
│                     │     X-RateLimit-* headers + (denied ise) Retry-After eklenir
└─────────┬───────────┘
          │
┌─────────▼───────────┐
│ Route handler       │  ── repository çağrısı, response build
└─────────┬───────────┘
          │ response
          ▼
┌─────────────────────┐
│ UsageTrackingMW     │  ── stop clock, ctx varsa ApiUsage.record() (fail-open)
│ (dispatch exit)     │     Sentry capture on exception, request akışı bloklanmaz
└─────────┬───────────┘
          │
          ▼
        Client
```

Önemli davranışlar:

- **Auth fail** → `InvalidAPIKey` → global handler → 401 envelope. UsageTrackingMiddleware `ctx is None` görür, kayıt atmaz (sadece authenticated istekler sayılır).
- **Rate limit denied** → `RateLimitExceeded` → handler 429 envelope + `Retry-After` header + `X-RateLimit-*` header'lar.
- **Redis down** → rate limit fail-open (allow + log + Sentry capture). Auth devre dışı kalmaz, sadece rate enforcement geçici olarak yumuşar.
- **Usage write fail** → swallow + warn + Sentry. Kullanıcının request'i etkilenmez.

---

## Worker Lifecycle

### Scraper Worker

```
while True:
    notifications = await scrape_recent()        # httpx + BeautifulSoup
    for n in notifications:
        await upsert(n)                          # ON CONFLICT DO NOTHING for enrichment_status
    await asyncio.sleep(KAP_SCRAPER_INTERVAL_SECONDS)  # default 30
```

- Idempotent: `kap_id` UNIQUE; aynı bildirim ikinci kez yazılırsa enrichment_status korunur (AI progress sıfırlanmaz)
- Fixture mode: `KAP_FIXTURE_MODE=1` env var ile `tests/fixtures/` dizininden okur, KAP'a hiç gitmez (CI ve unit testler için)

### AI Worker

Üç task var:

1. **`enqueue_pending_enrichments`** — Celery Beat tarafından periyodik tetiklenir, `pending` satırları `processing` claim eder, her biri için `enrich_notification.delay()` dispatch eder. `failed` satırlar terminaldir ve yalnızca reprocess script'i ile tekrar `pending` yapılır.
2. **`enrich_notification`** — Tek bildirim için `enrich_v1` structured JSON çağrısı yapar; idempotent guard önce `KapEnrichment.get_by_notification_id` çeker, varsa skip
3. **`rescue_orphan_processing`** — 5 dakikada bir stale `processing` satırları `pending` durumuna döndürür

```
                    Beat (cron)
                       │
                       ▼
        enqueue_pending_enrichments(limit=50)
          │ claim 50 pending row → status='processing'
          │ processing_started_at=now()
          │ processing_attempts += 1
          │ for each: enrich_notification.delay(id)
          ▼
         ────────────────────────────────────
        │   enrich_notification(id)          │
        │   1. idempotency check             │
        │   2. fetch notification            │
        │   3. mark 'processing'             │
        │   4. single AI enrich_v1 call      │
        │      with retry + failover         │
        │   5. on success: write enrichment, │
        │      mark 'done'                   │
        │   6. on retry-exhausted: 'failed'  │
         ────────────────────────────────────
```

Hata senaryoları:

- `MissingAPIKeyError` (ANTHROPIC_API_KEY boş) → status `failed` + no retry. Worker hayatta kalır.
- Anthropic timeout veya 5xx → retry up to 3, exponential backoff. Tüm retry tükenirse `failed`.
- Empty content/subject → status `failed`. Para harcamayız.
- Idempotency: aynı `enrich_notification.delay(id)` ikinci kez tetiklenirse adım 1 skip eder.
- Worker crash: satır `processing` kalırsa `rescue_orphan_processing` 10 dakika sonra `pending` yapar, `last_error='orphan_recovered'` yazar.

`enrichment_status` durum diyagramı:

```
   pending ──[worker claim]──> processing ──[ok]──> done
       │                            │
       │                            ├──[max retry]──> failed
       │                            └──[orphan timeout]──> pending
       │
       └──[scraper re-scrape]──> pending   (status korunur; "processing"u sıfırlamaz çünkü
                                            ON CONFLICT update set'inde enrichment_status yok)
```

`/v1/kap/notifications/{id}/{summary,sentiment,classify}` endpoint'leri bu durum makinasını **4-state** olarak HTTP'ye yansıtır:

| DB durumu | enrichment? | HTTP |
|---|---|---|
| `done` | var | 200 + enrichment payload |
| `pending` veya `processing` | yok | 202 + `EnrichmentPendingResponseSchema` |
| `failed` | yok | 502 + `UpstreamError` |
| (id yok) | — | 404 + `NotFoundError` |

---

## Data Flow: KAP → User

```
1. Scraper: KAP HTML → KapNotification (raw_html + content + subject, status='pending')
2. Worker:  single AI call → KapEnrichment (summary_tr, summary_en, sentiment, category, importance, confidence, tokens, cost)
            + KapNotification.enrichment_status='done'
3. API:     GET /v1/kap/notifications        → list response (without raw_html)
            GET /v1/kap/notifications/{id}   → notification + enrichment join
            GET /v1/kap/.../summary          → enrichment.summary_tr + summary_en
```

**`raw_html` API'de hiçbir zaman expose edilmez** — sadece DB'de saklanır (re-parse için). Bu bilinçli bir karar: kullanıcıya HTML değil, parsed text + AI çıktı sunuyoruz.

### Category taxonomy

Sprint 2 itibariyle enrichment category serbest string değil, DB CHECK constraint ile korunan İngilizce enum'dur:

`announcement`, `dividend`, `agm_egm`, `management_change`, `capital_increase`, `financial_report`, `material_event`, `share_buyback`, `related_party`, `regulatory`, `other`.

Legacy TR/serbest değerler migration ile bu enum'a map edilir; bilinmeyenler `other` olur. AI response Pydantic `AIEnrichmentOutput` ile validate edilir, enum dışı değer `AIParseError` üretir.

---

## Auth + Rate Limit Detayı

### Auth

`Authorization: Bearer bdt_live_<rest>` header zorunlu (public health endpoint hariç).

```
Header parse → key_prefix (ilk 16 char) → ApiKey.get_by_prefix
  → bcrypt.checkpw(plain, hash)
  → AuthContext(api_key_id, user_id, tier) bind to request.state.auth
  → ApiKey.last_used_at = now (best-effort, fail swallowed)
```

Plaintext key DB'de **asla** saklanmaz. Sadece bcrypt hash + 16-char prefix (fast lookup için).

### Rate Limit

Tier başına iki sliding window, Redis ZSET üzerinden:

| Tier | Per minute | Per month (rolling 30d) |
|---|---|---|
| `free` | 10 | 1,000 |
| `hobby` | 60 | 10,000 |
| `startup` | 300 | 100,000 |
| `pro` | 1,000 | 1,000,000 |
| `enterprise` | unlimited | unlimited |

Her request için tek monolitik Lua script atomic olarak hem dakika hem ay window'unu kontrol eder. Bu eliminates "minute pass ama month fail" yarış durumunu — eskiden ZADD yapıp sonra rollback gerekirdi, şimdi commit yalnızca her iki window geçtiğinde olur.

Tier `RATE_LIMITS` dict'inde olmayan key (eski/bozuk tier değeri) → free'ye fallback, silent bypass yok.

**Redis down:** `RedisError` swallow + Sentry capture + log warning + allow request. Fail-open kararının nedeni: rate limit ürünün satılabilirliği değil maliyet koruması. Redis 30 saniye düşerse müşteri ekstra bedava istek yapar, ama API hizmet veremez olmaz. (Auth ve usage tracking de fail-open.)

---

## Cache (Sprint 3+)

Redis'te `rl:*` key'leri haricinde **henüz application cache yok**. KAP notification listesi sık çağrılırsa 60s TTL cache eklenecek, ama Sprint 1'de erken optimizasyon yapılmadı.

---

## Migration Stratejisi

| Revision | Tarih | İçerik |
|---|---|---|
| `001_initial_schema` | 2026-05-12 | Company, KapNotification, KapEnrichment |
| `002_auth_foundation` | 2026-05-14 | User, ApiKey, Subscription, ApiUsage |

Alembic sync DSN üzerinden çalışır (psycopg2). `env.py` `DATABASE_URL_SYNC` yoksa `DATABASE_URL`'deki asyncpg prefix'ini psycopg2'ye otomatik çevirir.

Migration'lar production deploy sırasında `alembic upgrade head` ile uygulanır. Rollback `alembic downgrade -1`; ancak data migration'lar geri alınamayabileceği için pratikte yeni bir fix-forward migration tercih ediliyor.

---

## Observability

| Sinyal | Nereye | Kullanım |
|---|---|---|
| Structured log (JSON) | stdout → Railway logs | grep, basit analytics |
| Sentry | hosted | uncaught exception + manuel `capture_exception` (rate limit/usage fail-open path'larda) |
| `/v1/health` | HTTP probe | Railway healthcheck + dış uptime monitor |
| `/v1/usage` | kullanıcı | per-key günlük kullanım + endpoint breakdown |
| `ai_worker_cost_recorded` log event | stdout | her enrichment'in token + USD maliyeti |

Cost dashboard (Grafana/Notion) henüz yok, log üzerinden ad-hoc çıkarılıyor. Sprint 3'te otomatize edilecek.

---

## Bilinen Mimari Kısıtlar

1. **Worker tek instance.** Beat ile çalıştığı için scale-out yapamayız (beat duplicate olur). 100K bildirim/gün üstüne çıkarsa Beat'i ayır + worker'ları çoğalt.
2. **Application cache yok.** Hot endpoint'ler (companies list, KAP recent) DB'ye her seferinde gidiyor. Sprint 3'te 60s TTL Redis cache eklenecek.
3. **WebSocket yok.** Real-time stream Sprint 3 hedefi. Şu an kullanıcı `since` query param ile poll etmek zorunda.
4. **`/openapi.json` prod'da kapalı.** `docs_url`/`redoc_url` koşullu — public docs Mintlify üzerinden gelecek, OpenAPI'yi prod'da export etmek için ayrı bir route veya CI step gerek.
5. **Cursor pagination yok.** Backfill sonrası büyük historical query'lerde offset yeterli kalmayabilir. Sprint 3'te cursor endpoint'ler değerlendirilecek.

---

## Referanslar

- [`api/app/main.py`](../api/app/main.py) — app factory
- [`api/app/db/models.py`](../api/app/db/models.py) — SQLAlchemy modeller
- [`api/app/middleware/`](../api/app/middleware/) — auth, rate_limit, usage_tracking, error_handler
- [`api/app/workers/ai_worker.py`](../api/app/workers/ai_worker.py) — AI enrichment task
- [`api/app/services/kap_scraper.py`](../api/app/services/kap_scraper.py) — KAP fetch
- [`CLAUDE.md`](../CLAUDE.md) — kod stil ve mimari kurallar
