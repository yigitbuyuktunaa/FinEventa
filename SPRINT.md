# SPRINT.md — BorsaData API

> Mevcut sprint'in hedeflerini, görev listesini ve Definition of Done'unu tutar.
> Her oturum başında bu dosyayı oku.

---

## Mevcut Sprint

**Sprint 0 — Foundation**
**Süre:** Hafta 1-2 (2026-05-12 → 2026-05-25)
**Status:** Başlıyor
**Versiyon hedefi:** v0.1.0-alpha (foundation only)

---

## Sprint Hedefi

KAP scraper canlı çalışıyor, AI enrichment POC çalışıyor, DB schema kuruldu, local dev environment ayakta. Bu sprint sonunda elimizde 500+ enriched KAP bildirimi olacak. Henüz public endpoint yok, henüz auth yok.

---

## Görev Listesi

### A. Setup ve Infrastructure

- [ ] GitHub repo oluştur (private), branch protection ayarla
- [ ] `pyproject.toml` + ruff + mypy strict + pytest config
- [ ] `.gitignore`, `.env.example`, `pre-commit-config.yaml`
- [ ] `docker-compose.yml`: PostgreSQL 16 + Redis 7
- [ ] `Dockerfile.api` ve `Dockerfile.worker`
- [ ] Supabase Pro hesap aç, prod connection string al (manuel, Yiğit yapacak)
- [ ] Upstash Redis hesap aç (manuel, Yiğit yapacak)
- [ ] Domain `borsadata.io` al, Cloudflare DNS bağla (manuel, Yiğit yapacak)
- [ ] GitHub Actions: lint + type-check + test workflow

### B. Veritabanı

- [ ] `app/db/session.py` async session factory
- [ ] `app/db/models.py` SQLAlchemy 2.0 async modeller (`Company`, `KapNotification`, `KapEnrichment`)
- [ ] Alembic init + ilk migration (3 tablo + indexler)
- [ ] Repository pattern iskeleti (`repositories/companies.py`, `repositories/kap.py`)
- [ ] Seed script: BIST 100 şirket listesi (CSV'den) (`scripts/seed_companies.py`)

### C. KAP Scraper

- [ ] `app/services/kap_scraper.py` async HTTPX client + HTML parser
- [ ] Idempotent upsert (kap_id unique constraint ile)
- [ ] Cron loop: 30 saniyede bir polling
- [ ] Retry + exponential backoff + dead letter logu
- [ ] `app/workers/scraper_worker.py` standalone runnable worker
- [ ] Local'de 24 saat hatasız çalışma testi
- [ ] Hedef: ~600 bildirim raw layer'da

### D. AI Enrichment POC

- [ ] `app/prompts/summarize_v1.txt` (TR + EN, JSON output)
- [ ] `app/prompts/sentiment_v1.txt` (-1.0 ile 1.0 arası skor)
- [ ] `app/prompts/classify_v1.txt` (kategori + önem)
- [ ] `app/services/ai_enricher.py` Claude Haiku client wrapper (timeout, retry, cost tracking)
- [ ] OpenAI failover hook (henüz çağırılmıyor, yapı hazır)
- [ ] `app/workers/ai_worker.py` Celery worker (pending bildirimleri tüketir)
- [ ] 100 bildirim üzerinde manuel kalite testi (Yiğit + Claude)
- [ ] Cost dashboard CSV çıktısı (token + USD per bildirim)

### E. Test Foundation

- [ ] `tests/conftest.py` (test DB fixture, async client fixture, mock AI fixture)
- [ ] `tests/unit/test_kap_scraper.py` HTML parse unit testleri
- [ ] `tests/unit/test_ai_enricher.py` (mock Anthropic response)
- [ ] `tests/integration/test_db_models.py` migration round-trip
- [ ] CI'da `pytest` + coverage raporu

---

## Definition of Done (Sprint 0)

- Scraper local'de 24 saat hatasız çalışmış olmalı
- AI worker pending bildirimleri tüketebilmeli
- En az 500 bildirim enriched layer'da olmalı
- Migration `up` + `down` ikisi de çalışıyor
- `ruff check .`, `mypy app/`, `pytest` üçü de yeşil
- README'de "How to run locally" bölümü var
- Cost tracking dashboard'unda 100 bildirim için ortalama maliyet biliniyor

---

## Bilinen Riskler

1. **KAP HTML yapısı değişebilir.** Scraper'a snapshot test ekle (sample HTML fixture'ları), parse selector'ları regression olduğunda erken yakalansın.
2. **AI cost POC'ta beklenenden yüksek çıkabilir.** Eğer ortalama bildirim başına maliyet $0.003'ü aşarsa, prompt küçültme veya batch processing'e bak.
3. **Supabase + Upstash hesap açılışı geç kalırsa**, local Docker postgres + redis ile devam et, prod bağlantısı Sprint 1'e taşı.
4. **Manuel görevler (domain, hesap açılışı) Yiğit'te.** Bu görevler scraper/AI çalışmasını bloklamıyor, paralel ilerleyebilir.

---

## Sprint Notları

Burada sprint boyunca öğrenilen şeyler, mimari kararlar, tartışılan trade-off'lar tutulur. Sprint kapanışında özetlenir.

- 2026-05-12: Sprint 0 başladı. SPRINT.md ve subagent dağılımı oluşturuluyor.
- 2026-05-13: Sprint 0 implementation tamamlandı. `feat/sprint-0-foundation` branch'inde 28 commit. Tüm A, B, C, D, E grupları kod seviyesinde tamam. Code-reviewer onayı: ship-able, 0 critical, 7 high (öncelikli teknik borç), 6 medium nit. Manuel doğrulama (24h scraper run, 100 bildirim AI kalite testi) Anthropic API key gelince yapılacak.
- 2026-05-14: README'ye "Yerel Geliştirme" bölümü eklendi (DoD maddesi karşılandı).

### Sprint 1'e Devreden Teknik Borç (code-reviewer raporundan)
1. `utils/costs.py` OpenAI failover için yanlış pricing kullanıyor (Haiku sabitleri hardcoded), model parametresi ekle
2. `config.py:get_settings()` `lru_cache` ile singleton yap (her DI çağrısında Settings parse etmesin)
3. `alembic/` rename to `migrations/` (path shadow bug, lokal alembic CLI'yi çalıştırılabilir kıl)
4. `ai_worker.py` MissingAPIKeyError handle ederken DB exception'larını yutuyor, inner try ekle
5. `kap_scraper.py` per-row catch'te `exc_info=True` ekle
6. `scripts/seed_companies.py` `print()` yerine structlog
7. `prompts/financial_analyze_v1.txt` Sprint 2'de yazılacak (Sprint 0 scope'unda değildi)

---

## Sonraki Sprint (Sprint 1) — Önizleme

Hafta 3-4: FastAPI app, auth middleware, rate limit, ilk 9 endpoint, Stripe entegrasyonu. Sprint 0 DoD tamamlanmadan Sprint 1'e geçilmez.
