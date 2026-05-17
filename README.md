# BorsaData API

> BIST için developer-first veri ve AI analitik API'si.
> KAP bildirimleri, AI özet/sentiment/sınıflandırma ve bilanço PDF analizi.

**Status:** Pre-development
**Versiyon:** 0.1.0
**Stack:** Python 3.12 · FastAPI · PostgreSQL · Redis · Claude Haiku

---

## İçindekiler

1. [Proje Özeti](#1-proje-özeti)
2. [Kapsam](#2-kapsam)
3. [Mimari](#3-mimari)
4. [Tech Stack](#4-tech-stack)
4.5. [Yerel Geliştirme](#45-yerel-geliştirme)
5. [Repo Yapısı](#5-repo-yapısı)
6. [Veri Modeli](#6-veri-modeli)
7. [API Sözleşmesi](#7-api-sözleşmesi)
8. [Fazlar ve Sprint Planı](#8-fazlar-ve-sprint-planı)
9. [Geliştirme Kuralları](#9-geliştirme-kuralları)
10. [Test Stratejisi](#10-test-stratejisi)
11. [Deployment](#11-deployment)
12. [Definition of Done](#12-definition-of-done)

---

## 1. Proje Özeti

BorsaData, Borsa İstanbul (BIST) için bir B2B REST + WebSocket API'sidir. Ürün üç temel yetenek sunar:

1. **KAP bildirim akışı** — real-time + tarihsel arşiv
2. **AI zenginleştirme** — özet, sentiment, kategori, önem skoru
3. **Bilanço analiz motoru** — PDF'den yapısal veri çıkarımı + yönetici özeti

### Hedef Kullanıcılar

- Bireysel quant geliştiriciler
- Fintech startup'ları
- Aracı kurumların ürün ekipleri
- Mid-tier hedge fonları ve portföy yönetim şirketleri

### Kapsam Dışı (Faz 1)

- Hisse fiyat verisi (BIST lisans gerektirir)
- VIOP / türev ürün verisi
- Foreks / kripto verisi
- Yatırım tavsiyesi (yasal sınır)

---

## 2. Kapsam

### Faz 1 Endpointleri

| Endpoint | Method | Açıklama |
|----------|--------|----------|
| `/v1/kap/notifications` | GET | KAP bildirim listesi (filter + paginate) |
| `/v1/kap/notifications/{id}` | GET | Tek bildirim detayı |
| `/v1/kap/notifications/{id}/summary` | GET | AI özet (TR + EN) |
| `/v1/kap/notifications/{id}/sentiment` | GET | Sentiment skoru |
| `/v1/kap/notifications/{id}/classify` | GET | Kategori + önem skoru |
| `/v1/companies` | GET | BIST şirket listesi |
| `/v1/companies/{ticker}` | GET | Şirket profili |
| `/v1/companies/{ticker}/notifications` | GET | Şirket bazlı KAP geçmişi |
| `/v1/companies/{ticker}/financials/latest` | GET | Son bilanço (yapısal) |
| `/v1/financials/analyze` | POST | PDF yükle, AI ile analiz et |
| `/v1/stream/kap` | WebSocket | Real-time KAP akışı |
| `/v1/usage` | GET | API key kullanım istatistikleri |
| `/v1/health` | GET | Servis sağlık kontrolü |

### Faz 2 Endpointleri (12+ hafta)

- `POST /v1/alerts` — custom alert kuralları
- `POST /v1/webhooks` — webhook yönetimi
- `GET /v1/kap/search` — full-text search
- `GET /v1/companies/{ticker}/financials/history` — bilanço geçmişi
- Python SDK: `pip install borsadata`
- JavaScript SDK: `npm install borsadata`

---

## 3. Mimari

### Yüksek Seviye Diyagram

```
                    ┌─────────────────────┐
                    │  KAP Source         │
                    │  (kap.org.tr)       │
                    └──────────┬──────────┘
                               │ (poll every 30s)
                    ┌──────────▼──────────┐
                    │  Scraper Worker     │
                    │  (Playwright/HTTPX) │
                    └──────────┬──────────┘
                               ▼
                    ┌─────────────────────┐
                    │  PostgreSQL         │
                    │  (raw layer)        │
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │  AI Worker (Celery) │
                    │  • Summary          │
                    │  • Sentiment        │
                    │  • Classification   │
                    └──────────┬──────────┘
                               ▼
                    ┌─────────────────────┐
                    │  PostgreSQL         │
                    │  (enriched layer)   │
                    └──────────┬──────────┘
                               │
        ┌──────────────────────┼──────────────────────┐
        │                      │                      │
   ┌────▼─────┐         ┌──────▼──────┐        ┌──────▼─────┐
   │ FastAPI  │         │  WebSocket  │        │   Redis    │
   │ REST     │         │   Server    │        │ (cache +   │
   │          │         │             │        │  rate lim) │
   └────┬─────┘         └──────┬──────┘        └────────────┘
        │                      │
        └──────────┬───────────┘
                   ▼
        ┌─────────────────────┐
        │  Cloudflare         │
        │  (CDN + WAF)        │
        └──────────┬──────────┘
                   ▼
        ┌─────────────────────┐
        │  Clients (devs)     │
        └─────────────────────┘

    ┌──────────────────────────┐
    │  Stripe                  │
    │  • Subscriptions         │
    │  • Webhooks → API keys   │
    │  • Customer Portal       │
    └──────────────────────────┘
```

### Bileşenler

**1. Scraper Worker**
- Sürekli çalışan async Python servisi
- KAP'ı 30 saniyede bir polling, yeni bildirimleri raw layer'a yazıyor
- Idempotent: aynı `kap_id` tekrar gelirse skip
- Failure tolerant: retry + dead letter queue

**2. AI Worker**
- Celery task queue ile raw layer'daki işlenmemiş bildirimleri tüketir
- Her bildirim için 3 paralel task: özet, sentiment, classify
- Cost tracking her response'da (token + USD)
- Failover: Claude Haiku → GPT-4o-mini

**3. API Layer (FastAPI)**
- REST + WebSocket aynı app
- Async/await everywhere
- Dependency injection: auth, rate limit, usage tracking
- OpenAPI auto-generated

**4. Cache + Rate Limit (Redis)**
- Hot endpoint cache: TTL 60 saniye
- Rate limit: sliding window per API key
- WebSocket connection tracking

**5. Billing (Stripe)**
- Subscription per tier
- Webhook → API key tier güncellenir
- Customer Portal: self-serve upgrade/cancel/invoice

---

## 4. Tech Stack

### Backend

| Katman | Teknoloji | Versiyon |
|--------|-----------|----------|
| Dil | Python | 3.12 |
| Framework | FastAPI | 0.115+ |
| ORM | SQLAlchemy | 2.0 (async) |
| Migration | Alembic | latest |
| Task Queue | Celery | 5.4+ |
| Broker | Redis | 7+ |
| Validation | Pydantic | 2.x |
| HTTP Client | httpx | latest |
| Scraping | Playwright | latest |
| PDF Parsing | pdfplumber + unstructured | latest |

### Veritabanı

| Servis | Sağlayıcı | Plan |
|--------|-----------|------|
| PostgreSQL 16 | Supabase | Pro ($25/ay) |
| Redis 7 | Upstash | Free tier (başlangıç) |

### AI

| Kullanım | Model | Maliyet |
|----------|-------|---------|
| Özet + sentiment + classify | Claude Haiku 4.5 | ~$0.001/bildirim |
| PDF analiz | Claude Haiku 4.5 | ~$0.01/PDF |
| Failover | GPT-4o-mini | benzer |

### Infrastructure

| Servis | Sağlayıcı | Plan |
|--------|-----------|------|
| API hosting | Railway | $20/ay |
| Frontend (docs + landing) | Vercel | Free |
| CDN + DNS | Cloudflare | Free |
| Uptime monitoring | BetterUptime | Free |
| Error tracking | Sentry | Free |
| API docs | Mintlify | Free |

### Dev Tools

- **VCS:** GitHub (private)
- **CI/CD:** GitHub Actions
- **Linting:** Ruff + mypy (strict)
- **Testing:** pytest + pytest-asyncio + httpx
- **Pre-commit:** ruff format + ruff check + mypy
- **Local dev:** Docker Compose

---

## 4.5. Yerel Geliştirme

### Gereksinimler

- Docker + Docker Compose
- Python 3.12+ (lokal venv isteğe bağlı, container içinden de çalıştırılabilir)
- `make` (opsiyonel, kısayollar için)

### İlk Kurulum

```bash
git clone git@github.com:yigitbuyuktunaa/borsadata.git
cd borsadata
cp .env.example .env   # değerleri doldur, en azından ANTHROPIC_API_KEY (varsa)
docker-compose up -d postgres redis
```

### Python Bağımlılıkları (lokal venv)

```bash
cd api
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pre-commit install
```

### Migration

```bash
# Container içinden (önerilen, alembic path shadow sorununu önler)
docker-compose run --rm api alembic upgrade head

# Veya lokal venv'den
cd api
DATABASE_URL=postgresql+asyncpg://borsadata:borsadata@localhost:5432/borsadata \
DATABASE_URL_SYNC=postgresql+psycopg2://borsadata:borsadata@localhost:5432/borsadata \
alembic upgrade head
```

### Seed (BIST 100)

```bash
docker-compose run --rm api python -m scripts.seed_companies
```

### Worker'ları Çalıştırma

```bash
# Tüm servisleri
docker-compose up

# Sadece scraper worker'ı
docker-compose run --rm api python -m app.workers.scraper_worker

# Celery AI worker
docker-compose up worker
```

### Test

```bash
cd api
pytest tests/unit/ -v                  # hızlı, dış bağımlılık yok
pytest tests/integration/ -v -m integration   # Postgres + Redis gerekli
pytest --cov=app --cov-report=term-missing
```

### Lint, Format, Type-check

```bash
cd api
ruff format .
ruff check . --fix
mypy app/
pre-commit run --all-files
```

### Makefile Kısayolları

```bash
make up      # docker-compose up -d
make down    # docker-compose down
make lint    # ruff + mypy
make test    # pytest unit + integration
make migrate # alembic upgrade head
make seed    # BIST 100 seed
```

### Bilinen Lokal Sorunlar

- **`ANTHROPIC_API_KEY` boş:** AI worker `MissingAPIKeyError` raise edip bildirimleri `failed` olarak işaretler. Bu beklenen davranış, key gelince düzelir.

---

## 5. Repo Yapısı

```
borsadata/
├── README.md                       # Bu dosya
├── CLAUDE.md                       # Claude Code kuralları (root)
├── .github/
│   └── workflows/
│       ├── ci.yml                  # lint + test + type-check
│       └── deploy.yml              # Railway deploy
├── docker-compose.yml              # local dev: postgres + redis
├── docs/                           # Mintlify docs source
│   ├── mint.json
│   ├── introduction.mdx
│   ├── authentication.mdx
│   ├── rate-limits.mdx
│   ├── endpoints/
│   │   ├── kap.mdx
│   │   ├── companies.mdx
│   │   └── financials.mdx
│   └── sdks/
│       ├── python.mdx
│       └── javascript.mdx
├── api/                            # Ana FastAPI uygulaması
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/
│   │   └── versions/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                 # FastAPI app entry
│   │   ├── config.py               # Pydantic Settings
│   │   ├── db/
│   │   │   ├── __init__.py
│   │   │   ├── models.py           # SQLAlchemy models
│   │   │   ├── session.py          # async session factory
│   │   │   └── repositories/
│   │   │       ├── kap.py
│   │   │       ├── companies.py
│   │   │       └── users.py
│   │   ├── schemas/                # Pydantic response/request modelleri
│   │   │   ├── kap.py
│   │   │   ├── companies.py
│   │   │   └── financials.py
│   │   ├── routers/                # FastAPI endpoint handler'ları
│   │   │   ├── kap.py
│   │   │   ├── companies.py
│   │   │   ├── financials.py
│   │   │   ├── auth.py
│   │   │   ├── usage.py
│   │   │   └── health.py
│   │   ├── services/               # Business logic
│   │   │   ├── kap_scraper.py
│   │   │   ├── ai_enricher.py
│   │   │   ├── pdf_analyzer.py
│   │   │   └── billing.py
│   │   ├── middleware/
│   │   │   ├── auth.py             # API key validation
│   │   │   ├── rate_limit.py
│   │   │   ├── usage_tracking.py
│   │   │   └── error_handler.py
│   │   ├── prompts/                # AI promptları (versiyonlu)
│   │   │   ├── summarize_v1.txt
│   │   │   ├── sentiment_v1.txt
│   │   │   ├── classify_v1.txt
│   │   │   └── financial_analyze_v1.txt
│   │   ├── workers/                # Background workers
│   │   │   ├── scraper_worker.py
│   │   │   ├── ai_worker.py
│   │   │   └── stripe_webhook_worker.py
│   │   └── utils/
│   │       ├── logging.py
│   │       └── stripe_client.py
│   └── tests/
│       ├── conftest.py
│       ├── unit/
│       ├── integration/
│       └── fixtures/
├── sdks/
│   ├── python/                     # pip install borsadata
│   │   ├── pyproject.toml
│   │   ├── borsadata/
│   │   │   ├── __init__.py
│   │   │   ├── client.py
│   │   │   ├── models.py
│   │   │   └── streaming.py
│   │   └── tests/
│   └── javascript/                 # npm install borsadata
│       ├── package.json
│       └── src/
├── landing/                        # Next.js landing page
│   ├── package.json
│   ├── app/
│   ├── components/
│   └── public/
├── notebooks/                      # Örnek kullanım notebookları
│   ├── 01_kap_sentiment_dashboard.ipynb
│   ├── 02_balance_sheet_screener.ipynb
│   └── 03_alpha_signal_from_kap.ipynb
└── infra/
    ├── railway.json
    ├── Dockerfile.api
    └── Dockerfile.worker
```

---

## 6. Veri Modeli

```sql
-- ============================================================
-- CORE: Şirketler ve KAP
-- ============================================================

CREATE TABLE companies (
    ticker VARCHAR(10) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    sector VARCHAR(100),
    market VARCHAR(50),
    metadata JSONB DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_companies_sector ON companies(sector);

-- KAP bildirimleri (raw layer)
CREATE TABLE kap_notifications (
    id BIGSERIAL PRIMARY KEY,
    kap_id VARCHAR(50) UNIQUE NOT NULL,
    ticker VARCHAR(10) REFERENCES companies(ticker),
    subject VARCHAR(500),
    content TEXT,
    raw_html TEXT,
    pdf_urls TEXT[],
    published_at TIMESTAMPTZ NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    enrichment_status VARCHAR(20) DEFAULT 'pending'
        CHECK (enrichment_status IN ('pending', 'processing', 'done', 'failed'))
);

CREATE INDEX idx_kap_ticker_date ON kap_notifications(ticker, published_at DESC);
CREATE INDEX idx_kap_published ON kap_notifications(published_at DESC);
CREATE INDEX idx_kap_enrichment ON kap_notifications(enrichment_status)
    WHERE enrichment_status IN ('pending', 'failed');

-- AI zenginleştirme (enriched layer)
CREATE TABLE kap_enrichments (
    notification_id BIGINT PRIMARY KEY REFERENCES kap_notifications(id) ON DELETE CASCADE,
    summary_tr TEXT,
    summary_en TEXT,
    sentiment_score DECIMAL(3,2) CHECK (sentiment_score BETWEEN -1.0 AND 1.0),
    category VARCHAR(50),
    importance VARCHAR(10) CHECK (importance IN ('low', 'medium', 'high')),
    ai_model VARCHAR(50),
    ai_cost_usd DECIMAL(10,6),
    prompt_version VARCHAR(20),
    processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Bilanço analizleri
CREATE TABLE financial_analyses (
    id BIGSERIAL PRIMARY KEY,
    ticker VARCHAR(10) NOT NULL REFERENCES companies(ticker),
    period VARCHAR(20) NOT NULL,     -- 2026Q1, 2025Y, etc.
    revenue DECIMAL(20,2),
    net_profit DECIMAL(20,2),
    equity DECIMAL(20,2),
    total_debt DECIMAL(20,2),
    operating_profit DECIMAL(20,2),
    structured_data JSONB,
    ai_summary TEXT,
    source_pdf_url TEXT,
    source_notification_id BIGINT REFERENCES kap_notifications(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE(ticker, period)
);

CREATE INDEX idx_financials_ticker ON financial_analyses(ticker, period DESC);

-- ============================================================
-- AUTH + BILLING
-- ============================================================

CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email VARCHAR(255) UNIQUE NOT NULL,
    stripe_customer_id VARCHAR(100) UNIQUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_login_at TIMESTAMPTZ
);

CREATE TABLE api_keys (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key_hash VARCHAR(255) UNIQUE NOT NULL,    -- bcrypt hash
    key_prefix VARCHAR(12) NOT NULL,          -- bdt_live_abc...
    name VARCHAR(100),                         -- user-given label
    tier VARCHAR(20) NOT NULL
        CHECK (tier IN ('free', 'hobby', 'startup', 'pro', 'enterprise')),
    monthly_limit INTEGER NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_used_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ
);

CREATE INDEX idx_api_keys_user ON api_keys(user_id) WHERE is_active = TRUE;

CREATE TABLE subscriptions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL REFERENCES users(id),
    stripe_subscription_id VARCHAR(100) UNIQUE NOT NULL,
    tier VARCHAR(20) NOT NULL,
    status VARCHAR(20) NOT NULL,
    current_period_start TIMESTAMPTZ NOT NULL,
    current_period_end TIMESTAMPTZ NOT NULL,
    cancel_at_period_end BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================
-- USAGE TRACKING
-- ============================================================

CREATE TABLE api_usage (
    id BIGSERIAL PRIMARY KEY,
    api_key_id UUID NOT NULL REFERENCES api_keys(id),
    endpoint VARCHAR(200) NOT NULL,
    method VARCHAR(10) NOT NULL,
    status_code INTEGER NOT NULL,
    response_time_ms INTEGER NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_usage_key_time ON api_usage(api_key_id, timestamp DESC);
-- Aylık partitioning ileride (Faz 2)
```

---

## 7. API Sözleşmesi

### Auth

Tüm istekler `Authorization: Bearer bdt_live_xxx` header'ı gerektirir.

### Response Envelope

**Success:**
```json
{
  "data": { ... },
  "pagination": { "total": 100, "limit": 50, "offset": 0, "next": "..." },
  "disclaimer": "Bu API yatırım tavsiyesi değildir."
}
```

**Error:**
```json
{
  "error": {
    "code": "invalid_request",
    "message": "Ticker parameter is required.",
    "details": { ... }
  }
}
```

### Örnek: `GET /v1/kap/notifications?ticker=AKBNK&limit=10`

```json
{
  "data": [
    {
      "id": "kap_736584",
      "ticker": "AKBNK",
      "subject": "Olağan Genel Kurul Toplantısı Sonucu",
      "published_at": "2026-05-10T14:23:00Z",
      "category": "yönetim",
      "importance": "medium",
      "summary_tr": "Akbank'ın olağan genel kurulu 10 Mayıs'ta yapıldı; 2025 yılı için 4.20 TL nakit temettü kararı alındı.",
      "summary_en": "Akbank held its AGM on May 10, deciding on a 4.20 TL cash dividend for FY2025.",
      "sentiment_score": 0.65,
      "url": "https://kap.org.tr/tr/Bildirim/736584",
      "pdf_urls": ["https://kap.org.tr/.../genel_kurul.pdf"]
    }
  ],
  "pagination": {
    "total": 247,
    "limit": 10,
    "offset": 0,
    "next": "/v1/kap/notifications?ticker=AKBNK&limit=10&offset=10"
  },
  "disclaimer": "Bu API yatırım tavsiyesi değildir."
}
```

### Rate Limiting

Header'da rate limit bilgisi:
```
X-RateLimit-Limit: 10000
X-RateLimit-Remaining: 9847
X-RateLimit-Reset: 1714521600
```

Limit aşıldığında `429 Too Many Requests`.

### Usage Reporting

`GET /v1/usage` authenticated kullanıcı için UTC gün başlangıcından itibaren kullanım özetini döndürür. Usage kaydı response tamamlandıktan sonra yazıldığı için `/v1/usage` cevabı kendi request'ini saymaz.

```json
{
  "data": {
    "period": "today_utc",
    "period_start": "2026-05-17T00:00:00Z",
    "period_end": "2026-05-18T00:00:00Z",
    "requests": 42,
    "tokens": 1200,
    "by_endpoint": [
      {
        "endpoint": "/v1/kap/notifications",
        "requests": 30,
        "tokens": 0
      }
    ]
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

### Standart Datetime + Para

- Datetime: ISO 8601, UTC (`2026-05-10T14:23:00Z`)
- Para birimi: explicit suffix (`amount_try`, `amount_usd`)
- Decimal precision: para için 2, sentiment için 2, oran için 4

---

## 8. Fazlar ve Sprint Planı

12 hafta, 2 haftalık 6 sprint.

---

### 🟢 Sprint 0 — Foundation (Hafta 1-2)

**Hedef:** KAP scraper çalışıyor, AI enrichment POC, DB schema kuruldu.

#### Görevler

**Setup**
- [ ] GitHub repo + branch protection
- [ ] `pyproject.toml` + ruff + mypy + pytest config
- [ ] Docker Compose local dev environment
- [ ] Supabase Pro hesap aç, DB connection string
- [ ] Upstash Redis hesap aç
- [ ] Domain al, Cloudflare DNS bağla

**Database**
- [ ] Alembic init
- [ ] Migration: `companies`, `kap_notifications`, `kap_enrichments` tabloları
- [ ] Repository pattern iskeleti
- [ ] Seed data: BIST 100 şirketi

**KAP Scraper**
- [ ] `services/kap_scraper.py` — async HTTP client
- [ ] HTML parse + idempotent upsert
- [ ] Cron job: 30 saniyede bir polling
- [ ] Failure handling + retry
- [ ] 48 saat sürekli çalıştır, dataset oluştur (~600 bildirim)

**AI Enrichment (POC)**
- [ ] `services/ai_enricher.py` — Claude API client
- [ ] Prompt v1: özet (TR + EN)
- [ ] Prompt v1: sentiment
- [ ] Prompt v1: classify
- [ ] 100 bildirim üzerinde kalite testi
- [ ] Cost tracking (token + USD)

**Definition of Done**
- Scraper 24 saat hatasız çalışmış olmalı
- AI worker pending bildirimleri tüketebilmeli
- En az 500 bildirim enriched layer'da olmalı

---

### 🟢 Sprint 1 - Core API (Hafta 3-4)

**Hedef:** Auth, rate limit, usage tracking ve 9 Core API endpoint'i canlı.

#### Görevler

**FastAPI Setup**
- [ ] `app/main.py` + structured logging + Sentry
- [ ] Pydantic Settings (config.py)
- [ ] Async DB session factory
- [ ] Error handler middleware

**Auth + Rate Limit**
- [x] `middleware/auth.py` - API key validation (bcrypt hash compare)
- [x] `middleware/rate_limit.py` - Redis sliding window
- [x] `middleware/usage_tracking.py` - request sonrası per-request insert
- [ ] Usage tracking batch insert optimizasyonu - volume artınca ayrı PR

**Endpoints**
- [x] `GET /v1/health`
- [x] `GET /v1/companies`
- [x] `GET /v1/companies/{ticker}`
- [x] `GET /v1/kap/notifications` (filter + paginate)
- [x] `GET /v1/kap/notifications/{id}`
- [x] `GET /v1/kap/notifications/{id}/summary`
- [x] `GET /v1/kap/notifications/{id}/sentiment`
- [x] `GET /v1/kap/notifications/{id}/classify`
- [x] `GET /v1/usage`

**Stripe Entegrasyonu**
- [ ] Stripe Products + Prices oluştur (4 tier)
- [ ] `services/billing.py` — Stripe client wrapper
- [ ] Webhook handler: `customer.subscription.{created,updated,deleted}`
- [ ] API key generation flow (signup → Stripe checkout → key)

**Definition of Done**
- Tüm endpointler authenticate user ile çalışıyor
- Rate limit her tier için doğru çalışıyor
- Stripe webhook → DB sync test edildi
- OpenAPI docs otomatik üretiliyor

---

### 🟢 Sprint 2 — WebSocket + Bilanço + Docs (Hafta 5-6)

**Hedef:** Real-time stream + bilanço analizi + dokümantasyon canlı.

#### Görevler

**WebSocket**
- [ ] `/v1/stream/kap` endpoint
- [ ] Connection management (per-key tracking)
- [ ] Heartbeat (30s ping/pong)
- [ ] Bildirim broadcast (Redis pub/sub)
- [ ] Tier-based connection limit

**Bilanço Analizi**
- [ ] `services/pdf_analyzer.py` — PDF download + parse (pdfplumber)
- [ ] Tablo extraction (revenue, profit, equity, debt)
- [ ] AI summary prompt v1
- [ ] `POST /v1/financials/analyze` endpoint
- [ ] `GET /v1/companies/{ticker}/financials/latest` endpoint
- [ ] KAP'tan otomatik bilanço tespiti (kategori = bilanço)

**Dokümantasyon**
- [ ] Mintlify docs setup
- [ ] Authentication guide
- [ ] Rate limits guide
- [ ] Her endpoint için ayrı sayfa + örnekler
- [ ] cURL + Python + JS code snippets

**Landing Page**
- [ ] Next.js landing (tek sayfa)
- [ ] Hero + pricing + code snippets + signup CTA
- [ ] Vercel deploy

**Definition of Done**
- WebSocket bağlantı 1 saat hatasız sürebiliyor
- Bilanço PDF → JSON output kalitesi manuel kontrol edildi (10 sample)
- Docs sitesi public erişilebilir
- Landing page production'da

---

### 🟡 Sprint 3 — Beta + Stabilizasyon (Hafta 7-8)

**Hedef:** Closed beta, ilk 5 kullanıcı, bug fix, monitoring.

#### Görevler

**Monitoring**
- [ ] BetterUptime: 6 endpoint check
- [ ] Sentry production hata takibi
- [ ] Custom dashboard: AI cost, signup, MRR (Notion ya da Grafana)
- [ ] Slack alert: 5xx > %1, AI cost > $X/gün

**Performance**
- [ ] DB query optimization (EXPLAIN ANALYZE)
- [ ] Redis cache layer (60s TTL hot endpoints)
- [ ] Load test (k6 ile 1000 req/s)
- [ ] N+1 query audit

**Closed Beta**
- [ ] 5 tanıdık quant geliştiriciye davetiye
- [ ] Onboarding flow (signup → first API call ≤ 5 dk)
- [ ] Haftalık feedback formu
- [ ] Bug fix sprint'i

**Definition of Done**
- 5 beta user 7 gün boyunca aktif kullandı
- En az 50.000 API call yapıldı, %99+ başarı
- p95 response time < 200ms (cached) / < 500ms (uncached)

---

### 🟡 Sprint 4 — Public Launch (Hafta 9-10)

**Hedef:** Public launch + ilk ödeyen müşteriler.

#### Görevler

**Launch Hazırlığı**
- [ ] Pricing page final
- [ ] Stripe Customer Portal entegrasyonu
- [ ] Email templates (Resend): welcome, receipt, limit warning
- [ ] Status page public
- [ ] Refund policy + ToS + Privacy Policy

**Launch**
- [ ] ProductHunt launch
- [ ] IndieHackers post
- [ ] Twitter/X thread (12 tweet)
- [ ] LinkedIn post (TR + EN)
- [ ] HackerNews Show HN (opsiyonel)

**Polish**
- [ ] Error message iyileştirme (Türkçe + İngilizce)
- [ ] Docs örnek genişletme
- [ ] FAQ sayfası
- [ ] Postman collection public

**Definition of Done**
- Public signup açık
- En az 3 ödeyen müşteri
- Stripe → API key flow %100 otomatik

---

### 🔵 Sprint 5 — SDKs + Telegram + Otomasyon (Hafta 11-12)

**Hedef:** Developer experience tamamlandı, sales tamamen pasif.

#### Görevler

**Python SDK**
- [ ] `borsadata` paketi iskeleti
- [ ] `Client` class + tüm endpoint wrapper'ları
- [ ] WebSocket streaming client
- [ ] Async + sync API
- [ ] PyPI'a publish
- [ ] README + örnekler

**JavaScript SDK**
- [ ] `borsadata` paketi (TypeScript)
- [ ] Tüm endpoint'ler
- [ ] Browser + Node desteği
- [ ] npm'e publish

**Notebooks**
- [ ] `01_kap_sentiment_dashboard.ipynb` — sentiment tracking
- [ ] `02_balance_sheet_screener.ipynb` — bilanço screening
- [ ] `03_alpha_signal_from_kap.ipynb` — basit alpha signal

**Telegram Bot (Lite)**
- [ ] python-telegram-bot setup
- [ ] `/start` + hisse takip
- [ ] Bildirim push (Redis pub/sub)
- [ ] Sadece ücretsiz (B2C funnel)

**Sales Automation**
- [ ] Onboarding email sequence (5 mail)
- [ ] Upgrade prompt: limit %80'e geldiğinde mail
- [ ] Cancel feedback survey otomatik

**Definition of Done**
- pip install + npm install çalışıyor
- 3 notebook public GitHub'da
- Telegram bot live
- Email automation tetikleniyor

---

## 9. Geliştirme Kuralları

### Code Style

- **Python 3.12+**, type hints zorunlu
- **Async/await everywhere** — sync DB call yasak
- **Ruff** format + lint (config: `ruff.toml`)
- **mypy strict mode** — `Any` kullanımı justification ile
- **Naming:** snake_case (Python), camelCase (JSON keys English)
- **Docstring:** sadece public function + class

### Architecture Rules

- **Router → Service → Repository** katmanlı yapı
- Router'da business logic **yasak**
- Service stateless, repository DB access
- Pydantic schemas request/response ayrı (`*RequestSchema`, `*ResponseSchema`)

### AI Prompts

- Tüm prompt'lar `app/prompts/*.txt` altında, versiyonlu (`summarize_v1.txt`, `summarize_v2.txt`)
- AI çağrısı her zaman: `timeout=10s`, `max_retries=3`, exponential backoff
- Her response için cost tracking zorunlu (token + USD DB'ye yazılır)
- Prompt değişikliği = yeni versiyon (eskisi silinmez, archive)

### API Conventions

- Response envelope: `{ data, pagination?, disclaimer? }` veya `{ error }`
- Datetime: ISO 8601 UTC
- Para: explicit suffix (`amount_try`)
- Pagination: cursor veya offset (endpoint başına belirt, dokümante et)
- Versioning: URL path (`/v1/`, `/v2/`)
- HTTP status code semantik kullanım (200, 201, 400, 401, 403, 404, 429, 500)

### Security

- API key DB'de **bcrypt hash** (cost factor 12)
- Stripe webhook **signature verification** zorunlu
- CORS: sadece allowed origins
- SQL injection: SQLAlchemy ORM, raw query yasak (gerekirse `text()` + bound parameters)
- Secrets: env vars, hiç hardcode yok
- Rate limit: tier başına, hem requests/min hem requests/month

### Git Workflow

- `main` → production (protected, PR + 1 review zorunlu)
- `develop` → staging
- Feature branch: `feat/sprint-N-feature-name`
- Bugfix: `fix/issue-description`
- Commit: Conventional Commits (`feat:`, `fix:`, `chore:`, `docs:`)
- PR template: değişiklik özeti, test yapıldı mı, breaking change mi

### Claude Code Workflow

Her büyük modülün kökünde `CLAUDE.md` dosyası bulunacak. Bu dosya o modülün kuralları + mimari notları içerir.

**Önerilen Claude Code Komutu Akışı:**

1. **Spec açıklama:** Yapılacak feature'ı `CLAUDE.md` veya issue'da yaz
2. **Mimari karar:** Claude Code'a sor, dosya yapısı + endpoint signature al
3. **Implementation:** Claude Code ile yaz, küçük commitler
4. **Test:** Aynı session'da test yazılır
5. **Review:** Manuel okuma + Claude Code self-review
6. **Refactor:** Gerekirse Claude Code'a refactor önerisi sor

### Codex CLI Workflow

Codex CLI tekrarlayan boilerplate için:
- SDK kütüphane skeleton'ı
- DevOps script'leri
- Migration boilerplate
- Notebook hücreleri

---

## 10. Test Stratejisi

### Test Tipleri

**Unit Test** (`tests/unit/`)
- Pure function'lar (parser, formatter, validator)
- Repository (mock DB)
- Service layer (mock dependencies)
- Hedef coverage: %85

**Integration Test** (`tests/integration/`)
- API endpoint (httpx AsyncClient)
- DB ile gerçek query (test DB)
- Stripe webhook simulation
- Hedef coverage: %70

**Smoke Test** (production sonrası)
- Her deploy sonrası 5 endpoint test
- Failure → Sentry alert + Slack

### Test Tools

- `pytest`
- `pytest-asyncio` (async test)
- `httpx` AsyncClient (FastAPI test)
- `pytest-cov` (coverage)
- `faker` (test data)
- `freezegun` (time mocking)

### AI Mocking

AI çağrıları unit/integration testlerde mocklanır. Gerçek API call sadece dedicated `tests/integration/test_ai_real.py` dosyasında, sadece CI'da haftada bir çalışır.

### CI Pipeline

```yaml
# .github/workflows/ci.yml
on: [push, pull_request]
jobs:
  lint:
    - ruff check
    - ruff format --check
    - mypy app/
  test:
    - pytest tests/unit/ --cov=app --cov-report=xml
    - pytest tests/integration/ --cov-append
  security:
    - pip-audit
    - bandit -r app/
```

---

## 11. Deployment

### Environments

| Env | Branch | URL | DB | Purpose |
|-----|--------|-----|----|---------| 
| Local | feature/* | `localhost:8000` | Docker postgres | Dev |
| Staging | `develop` | `staging.borsadata.io` | Supabase staging | QA |
| Production | `main` | `api.borsadata.io` | Supabase prod | Live |

### Deploy Flow

```
push to develop → CI passes → auto-deploy to staging → manual approve → deploy to prod
```

GitHub Actions kullanılarak Railway'e deploy. Database migration `alembic upgrade head` deploy sırasında çalışır.

### Rollback

- Railway'in built-in revert (önceki image'a dön)
- Migration rollback: `alembic downgrade -1`
- Tüm prod deploy'ları Git tag'lı (`v0.1.0`, `v0.1.1`)

### Environment Variables

Production env vars:

```bash
# Database
DATABASE_URL=postgresql+asyncpg://...
REDIS_URL=redis://...

# AI
ANTHROPIC_API_KEY=sk-ant-...
OPENAI_API_KEY=sk-...

# Stripe
STRIPE_SECRET_KEY=sk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...

# Email
RESEND_API_KEY=re_...

# Monitoring
SENTRY_DSN=https://...

# App
APP_ENV=production
APP_SECRET_KEY=...
CORS_ALLOWED_ORIGINS=https://borsadata.io,https://www.borsadata.io
```

---

## 12. Definition of Done

Bir feature production'a çıkmadan önce:

- [ ] Kod review tamamlandı (PR approve)
- [ ] Unit + integration test yazıldı, coverage hedefte
- [ ] OpenAPI dokümantasyonu güncel
- [ ] Mintlify docs sitesi güncellendi
- [ ] Postman collection güncellendi
- [ ] Alembic migration yazıldı (varsa)
- [ ] CHANGELOG.md güncellendi
- [ ] Staging'de smoke test geçti
- [ ] Production'a deploy edildi
- [ ] BetterUptime monitoring güncellendi (yeni endpoint varsa)
- [ ] Sentry'de release tag oluşturuldu

---

## Ekler

### A. Disclaimer Metni

Her API response'unda ve dokümantasyonda yer alacak standart metin:

> "BorsaData API tarafından sunulan tüm veriler, AI özetleri, sentiment skorları ve analizler bilgilendirme amaçlıdır. Yatırım tavsiyesi niteliği taşımaz. Yatırım danışmanlığı hizmeti yalnızca SPK tarafından yetkilendirilmiş kurumlar tarafından, yazılı sözleşme çerçevesinde sunulabilir."

### B. Versiyonlama

Semantic versioning (SemVer):
- `MAJOR.MINOR.PATCH` (örn. `1.2.3`)
- API URL path'inde sadece MAJOR (`/v1/`, `/v2/`)
- Breaking change → MAJOR bump + yeni URL path
- Deprecation süreci: minimum 6 ay paralel destek

### C. Yararlı Linkler

- [KAP Public Disclosure Platform](https://www.kap.org.tr)
- [Takasbank TEFAS](https://www.tefas.gov.tr)
- [SPK](https://spk.gov.tr)
- [FastAPI Docs](https://fastapi.tiangolo.com)
- [SQLAlchemy 2.0 Docs](https://docs.sqlalchemy.org)
- [Stripe API](https://stripe.com/docs/api)
- [Anthropic API Docs](https://docs.claude.com)

---

*Bu doküman canlı bir spec'tir. Geliştirme süresince güncellenecektir.*
*Son güncelleme: Mayıs 2026*
