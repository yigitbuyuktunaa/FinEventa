# FinEventa API

> Developer-first finansal event API. Multi-source ingestion + bilingual AI enrichment.
> Türkiye'den yurtdışı pazarlara yatırım yapan geliştiriciler, küçük fintech şirketleri ve quant trader'lar için.

**Status:** Sprint 3 in progress (2026-05-19 başladı) · multi-source pivot
**Versiyon:** v0.4.0
**Stack:** Python 3.12 · FastAPI · PostgreSQL 16 · Redis 7 · Celery · Claude Haiku 4.5 (Sonnet 4.6 opsiyonel)

> **Not:** Bu repo `BorsaData` adıyla başladı; Sprint 3'te `FinEventa` markasına geçildi. Pivot rasyoneli için bkz. [`docs/brand.md`](docs/brand.md).

---

## Bu Repo Ne Yapar

FinEventa, finansal piyasa olaylarını (filings, disclosures, makro indikatörler) tek bir API yüzeyinden geliştiricilere sunan bir event ingestion + AI enrichment platformudur. Hedef pozisyon: Stripe/Linear/PagerDuty modelinin finans dünyasındaki karşılığı.

Sprint 3 sonu hedef yetenekleri:

1. **KAP bildirimleri (BIST)** — pasif modda, kod korunuyor, `KAP_SCRAPING_ENABLED=false` default. MKK lisansı geldiğinde aktive olur.
2. **SEC EDGAR (US)** — 8-K filings ingestion, ticker/CIK lookup, AI enrichment.
3. **TCMB EVDS (TR makro)** — TÜFE, politika faizi, USD/TRY, brüt döviz rezervleri.
4. **TÜİK (TR istatistik)** — Sprint 3'te placeholder + manuel seed, Sprint 4'te full automation.
5. **Generic `/v1/filings` endpoint** — multi-source filter (`source`, `ticker`, `filing_type`, `category`, `from`, `to`).
6. **AI zenginleştirme** — Source-aware prompt routing, TR/EN özet, sentiment skoru, kategori + önem.

## Hedef Kullanıcı (ICP)

- **Türkiye'den yurtdışı pazarlara yatırım yapan bireysel quant developer** (~500-1000 kişi)
- **Küçük Türk fintech şirketleri** (US pazar takip eden, ~50-100 şirket)
- **Türk PE/VC firmaları** (US public companies izleyen, ~20-50 firma)
- **Yurtdışı çalışan Türk dev'ler** (kişisel kullanım, ~2000-5000)

Rakipler: koyfin, finchat.io, sec-api.io (US odaklı). Boşluk: Türkçe AI özet + bilingual + Türk pazar düşmanı olmayan multi-source.

## Şu An Canlı Olan Endpoint'ler

Sprint 2 sonu itibariyle aşağıdaki endpoint'ler çalışıyor. Sprint 3'te `/v1/filings` generic endpoint eklenecek, legacy `/v1/kap/notifications/*` aynen korunacak (zero downtime).

| Endpoint | Auth | Açıklama |
|---|---|---|
| `GET /v1/health` | Public | Postgres + Redis health probe |
| `GET /internal/status` | Internal token | Pipeline + dependency status snapshot |
| `GET /v1/companies` | API key | BIST şirket listesi (sector + search filter) |
| `GET /v1/companies/{ticker}` | API key | Tek şirket profili |
| `GET /v1/kap/notifications` | API key | KAP bildirim listesi |
| `GET /v1/kap/notifications/latest` | API key | Son KAP bildirimleri |
| `GET /v1/kap/notifications/{id}` | API key | Tek bildirim + enrichment |
| `GET /v1/kap/notifications/{id}/summary` | API key | AI özet (TR + EN) |
| `GET /v1/kap/notifications/{id}/sentiment` | API key | Sentiment skoru |
| `GET /v1/kap/notifications/{id}/classify` | API key | Kategori + önem |
| `GET /v1/usage` | API key | Günlük kullanım özeti (UTC) |

Detaylı sözleşme ve örnek payload'lar için bkz. [`docs/api-reference.md`](docs/api-reference.md).

## Sprint 3 Yol Haritası (özet)

Detay: [`SPRINT.md`](SPRINT.md).

1. PR-1 Brand pivot + version (BorsaData → FinEventa, v0.4.0)
2. PR-2 Migration 005 + category taxonomy v2 (3-field model) + `sec_companies` tablo
3. PR-3 Source registry + `ParsedFiling` abstraction
4. PR-4 Generic `/v1/filings` endpoint
5. PR-5 Source-aware AI prompt routing
6. PR-6 SEC EDGAR 8-K adapter
7. PR-7 TCMB EVDS adapter (4 indicator)
8. PR-8 TÜİK placeholder
9. PR-9 Docs + smoke script

Sprint 3'te **YOK** (Sprint 4'e bırakıldı): webhook subscription CRUD, Stripe billing, Telegram bot, dashboard, Mintlify docs.

## Hızlı Başlangıç (Lokal)

Önkoşullar: Docker + Docker Compose.

```bash
git clone <repo-url>
cd FinEventa  # ya da mevcut klasör adı
cp .env.example .env          # değerleri doldur, lokal default'lar yeterli
make up                       # postgres + redis + api + worker
make migrate                  # alembic upgrade head
make seed                     # BIST 100 ticker
curl http://localhost:8000/v1/health
```

API `http://localhost:8000` üzerinde, dev'de Swagger UI `http://localhost:8000/docs`, ReDoc `http://localhost:8000/redoc`.

Detay (lokal venv, manuel test, sık sorunlar) için bkz. [`docs/local-development.md`](docs/local-development.md).

## Geliştirme Komutları

```bash
make lint        # ruff check
make format      # ruff format + auto-fix
make typecheck   # mypy strict
make test        # unit + integration (Docker stack açık olmalı)
make test-unit   # sadece unit (hızlı, dış bağımlılık yok)
make coverage    # HTML coverage raporu
make migrate     # alembic upgrade head
make migrate-down # alembic downgrade -1
make seed        # BIST 100 seed
make shell       # api container'da bash
make logs        # tüm servislerin log'u
```

## CI

GitHub Actions (`.github/workflows/ci.yml`) `push` ve `pull_request` üzerinde iki job çalıştırır:

- **Lint and type-check** — `ruff format --check`, `ruff check`, `mypy app/`
- **Tests** — Postgres + Redis service container'larıyla `pytest tests/unit/` + `pytest tests/integration/`, coverage XML upload

%80+ coverage gate korunur.

## Dokümantasyon Haritası

| Dosya | İçerik |
|---|---|
| [`docs/brand.md`](docs/brand.md) | FinEventa vizyonu, ICP, marka değerleri, BorsaData → FinEventa pivot |
| [`docs/architecture.md`](docs/architecture.md) | Sistem mimarisi, request/worker lifecycle, AI flow |
| [`docs/api-reference.md`](docs/api-reference.md) | Public/internal endpoint sözleşmeleri, error/envelope/pagination |
| [`docs/local-development.md`](docs/local-development.md) | Lokal kurulum, migration, seed, worker, test, sık sorunlar |
| [`docs/configuration.md`](docs/configuration.md) | Tüm env var'lar, prod/dev farkları |
| [`docs/operations-runbook.md`](docs/operations-runbook.md) | Deploy, smoke test, AI model swap, Redis down davranışı |
| [`docs/sprint-1-closeout.md`](docs/sprint-1-closeout.md) | Sprint 1 retrospektifi |
| [`docs/sprint-2-closeout.md`](docs/sprint-2-closeout.md) | Sprint 2 retrospektifi |
| [`SPRINT.md`](SPRINT.md) | Aktif sprint hedefi + görev listesi |
| [`CLAUDE.md`](CLAUDE.md) | Claude Code için proje kuralları |

## Lisans ve Sorumluluk

Bu repo private. FinEventa API tarafından üretilen tüm veriler, AI özetleri, sentiment skorları ve analizler bilgilendirme amaçlıdır. Yatırım tavsiyesi niteliği taşımaz. KAP veri kullanımı MKK kullanım izni şartlarına tabidir; production'da `KAP_SCRAPING_ENABLED=false` default'tur.
