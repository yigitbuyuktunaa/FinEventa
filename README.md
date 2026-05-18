# BorsaData API

> BIST için developer-first veri ve AI analitik API'si.
> KAP bildirim akışı, AI özet/sentiment/sınıflandırma, kullanım raporu.

**Status:** Sprint 2 complete (2026-06-01) · demo-ready · `main` deployable
**Versiyon:** v0.3.0
**Stack:** Python 3.12 · FastAPI · PostgreSQL 16 · Redis 7 · Celery · Claude Haiku 4.5 (Sonnet 4.6 opsiyonel)

---

## Bu Repo Ne Yapar

BorsaData, Borsa İstanbul (BIST) için bir B2B REST API'sidir. Üç temel yetenek planlanıyor:

1. **KAP bildirim akışı** — KAP'tan çekilen disclosure'ların DB'de saklanması, filtre + paginate ile sunulması
2. **AI zenginleştirme** — Her bildirim için TR/EN özet, sentiment skoru, kategori + önem seviyesi
3. **Bilanço analiz motoru** *(Sprint 3+)* — PDF'den yapısal veri çıkarımı + yönetici özeti

Şu an Sprint 2 sonu itibariyle birinci ve ikinci yetenek çalışıyor; operasyonel recovery, backfill ve demo polish katmanı tamam.

## Şu An Canlı Olan Endpoint'ler

| Endpoint | Auth | Açıklama |
|---|---|---|
| `GET /v1/health` | Public | Postgres + Redis health probe |
| `GET /internal/status` | Internal token | Pipeline + dependency status snapshot |
| `GET /v1/companies` | API key | BIST şirket listesi (sector + search filter) |
| `GET /v1/companies/{ticker}` | API key | Tek şirket profili |
| `GET /v1/kap/notifications` | API key | KAP bildirim listesi (ticker + date range + status filter) |
| `GET /v1/kap/notifications/latest` | API key | Son KAP bildirimleri, demo/dashboard widget |
| `GET /v1/kap/notifications/{id}` | API key | Tek bildirim + enrichment |
| `GET /v1/kap/notifications/{id}/summary` | API key | AI özet (TR + EN, 4-state semantik) |
| `GET /v1/kap/notifications/{id}/sentiment` | API key | Sentiment skoru |
| `GET /v1/kap/notifications/{id}/classify` | API key | Kategori + önem |
| `GET /v1/usage` | API key | Günlük kullanım özeti (UTC) |

Detaylı sözleşme ve örnek payload'lar için bkz. [`docs/api-reference.md`](docs/api-reference.md).

## Planlanan, Henüz Yok Olan Şeyler

Bu satırların yazıldığı an itibariyle aşağıdakiler **yoktur** (önceki README hatalı listelediği için flagliyoruz):

- WebSocket stream (`/v1/stream/kap`) — Sprint 3 hedefi
- Bilanço endpoint'leri (`/v1/companies/{ticker}/financials/*`, `/v1/financials/analyze`) — Sprint 3 hedefi
- Stripe billing + self-serve signup flow — Sprint 4 hedefi (public launch ile birlikte)
- Python SDK (`pip install borsadata`) — Sprint 4+
- JavaScript SDK — Sprint 4+
- Landing page, public docs site (Mintlify) — Sprint 3+

## Hızlı Başlangıç (Lokal)

Önkoşullar: Docker + Docker Compose.

```bash
git clone git@github.com:yigitbuyuktunaa/borsadata.git
cd borsadata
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

Sprint 2 hedefi: %80+ coverage gate korunur.

## Dokümantasyon Haritası

| Dosya | İçerik |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | Sistem mimarisi, request/worker lifecycle, AI flow |
| [`docs/api-reference.md`](docs/api-reference.md) | Public/internal endpoint sözleşmeleri, error/envelope/pagination |
| [`docs/local-development.md`](docs/local-development.md) | Lokal kurulum, migration, seed, worker, test, sık sorunlar |
| [`docs/configuration.md`](docs/configuration.md) | Tüm env var'lar, prod/dev farkları |
| [`docs/operations-runbook.md`](docs/operations-runbook.md) | Deploy, smoke test, AI model swap, Redis down davranışı |
| [`docs/sprint-1-closeout.md`](docs/sprint-1-closeout.md) | Sprint 1 retrospektifi, PR listesi, taşınanlar |
| [`docs/sprint-2-closeout.md`](docs/sprint-2-closeout.md) | Sprint 2 retrospektifi, 9 PR mapping, Codex audit bulguları |
| [`SPRINT.md`](SPRINT.md) | Aktif sprint hedefi + görev listesi |
| [`CLAUDE.md`](CLAUDE.md) | Claude Code için proje kuralları (kod stil, mimari, AI, güvenlik) |

## Lisans ve Sorumluluk

Bu repo private. BorsaData API tarafından üretilen tüm veriler, AI özetleri, sentiment skorları ve analizler bilgilendirme amaçlıdır. Yatırım tavsiyesi niteliği taşımaz.
