# SPRINT.md - BorsaData API

> Mevcut sprint'in hedeflerini, görev listesini ve Definition of Done'unu tutar.
> Her oturum başında bu dosyayı oku.

---

## Mevcut Sprint

**Sprint 3 — Data Depth + Real-time + Bilanço**
**Süre:** 2 hafta (2026-06-02 → 2026-06-15)
**Status:** Başlamadı. Demo sonrası başlayacak.
**Versiyon hedefi:** v0.4.0

---

## Sprint 3 Hedefi

Demo'da gösterilen sistem üzerine **derinlik (geçmiş veri) + canlılık (WebSocket) + zenginlik (bilanço)** ekleyerek "ciddi finansal API" konumlanmasına geçmek.

Sprint sonunda hedef:

- Müşteri "AKBNK son 1 yılı" diyince gerçek 12 ay veri geliyor
- Real-time KAP push (WebSocket) ile algo trader'lar 1 saniye gecikmeyle akış alıyor
- Bilanço PDF'leri yapısal veri + AI özet olarak servisleniyor
- Single-call AI production-validated, eski 3 method temizleniyor

---

## Görev Listesi

### A. Cleanup (Sprint 2 borçları)

- [ ] Eski `summarize()`, `sentiment()`, `classify()` method'larını ve 4 prompt dosyasını sil
- [ ] `test_ai_enricher.py` test'lerini `enrich()` ile yeniden yaz
- [ ] `_utcnow()` naive datetime + TIMESTAMPTZ kolonları sweep audit (Sprint 1'den devredilen tech debt)

### B. Data Depth

- [ ] **Production backfill run** BIST 30 son 6 ay (ANTHROPIC_API_KEY geldikten sonra)
- [ ] **Demo QA** 100 enrichment row sanity check
- [ ] **Production-grade backfill mekanizması** API endpoint trigger + queue split + multi-worker
- [ ] **Cursor pagination** `/v1/kap/notifications?cursor=...` (büyük dataset için)
- [ ] **`/v1/kap/notifications/search`** full-text PostgreSQL ts_vector
- [ ] **`/v1/kap/categories`** taxonomy expose endpoint

### C. Real-time

- [ ] **WebSocket stream** `/v1/stream/kap` connection management + heartbeat
- [ ] Redis pub/sub backplane (scraper → broadcaster)
- [ ] Tier-based connection limit (free 0, hobby 1, startup 5, pro 20, enterprise unlimited)
- [ ] **Scraper worker Celery Beat'e bağlanması** (şu an manuel)

### D. Bilanço Analizi

- [ ] **`services/pdf_analyzer.py`** pdfplumber + tablo extraction (revenue, profit, equity, debt)
- [ ] **`prompts/financial_analyze_v1.txt`** AI summary prompt
- [ ] **`POST /v1/financials/analyze`** PDF upload + parse + AI
- [ ] **`GET /v1/companies/{ticker}/financials/latest`** son bilanço
- [ ] KAP'tan otomatik bilanço tespiti (category='financial_report' tetikleyici)

### E. Genel

- [ ] **`/v1/events`** ve `/v1/events/{id}` FinEventa-vibe abstraction
- [ ] CI smoke test scripti (`scripts/smoke_test.py` post-deploy curl seti)
- [ ] Worker scale-out hazırlığı (Beat ayrı process'e bölme, multi-worker config)

---

## Definition of Done (Sprint 3)

- Sprint 2'de DEPRECATED işaretlenen 3 AI method silinmiş, sadece `enrich()` kaldı
- BIST 30 son 6 ay veri DB'de + AI enriched
- Cursor pagination ile 100K+ row sorguları sub-100ms
- WebSocket stream production'da kararlı (1 saatlik bağlantı stable)
- Bilanço PDF'i yapısal JSON + AI özet olarak servisleniyor
- `/v1/events` endpoint canlı
- CI coverage %80+ korundu

---

## Bilinen Riskler

1. **WebSocket connection management** Redis pub/sub backplane lazım, tier-based limit enforce edilmeli. Single-instance worker → multi-instance WebSocket server geçişi karmaşıklık yaratır.
2. **PDF parsing pdfplumber sınırları** Karmaşık tablo layout'larında AI'a daha fazla yük binebilir. Maliyet kontrolü için PDF size limit.
3. **Production backfill AI cost spike** BIST 30 son 1 yıl ~$5, ama ileride "tüm BIST son 5 yıl" gibi senaryolar maliyet patlatabilir. API endpoint trigger ile rate limit gerekli.
4. **Scraper Celery Beat bağlantısı** Şu an manuel `docker-compose exec api python -m app.workers.scraper_worker` ile çalışıyor. Beat task'i olunca scheduler ile çakışma riski (KAP_SCRAPER_INTERVAL_SECONDS).

---

## Sprint Notları

- 2026-06-01: Sprint 2 kapandı (PR #18 squash merge). Detay için bkz. [`docs/sprint-2-closeout.md`](docs/sprint-2-closeout.md).
- Sprint 4 plan: Stripe + signup + Mintlify public docs + landing + ProductHunt launch.

---

## Geçmiş Sprint Özetleri

### Sprint 2 — Hardening + Data Depth + Demo Polish (TAMAM, 2026-05-19 → 2026-06-01)

**Çıktılar:** Orphan recovery (Beat 5dk rescue), admin status endpoint (`/internal/status`), reprocess script, single-call AI enrichment (3→1 cost optimization), category taxonomy (11-value enum), API polish (source_url + 202 retry_after + disclaimer), BIST 30 backfill script (resumable), `/v1/kap/notifications/latest` endpoint, migration 003 (hardening columns) + 004 (category taxonomy), 274 test (+24), coverage %83.21 (gate %80'e yükseltildi).

**Sprint 2 implementation Codex tarafından yapıldı**, Claude Code orchestrator + auditor olarak çalıştı. 3 P2 deviation tespit edilip Claude Code tarafından fix edildi (eski method'lar DEPRECATED, source_url computed_field, backfill resilient). Detaylı retrospective için bkz. [`docs/sprint-2-closeout.md`](docs/sprint-2-closeout.md).

**Sprint 3'e taşınanlar:** Eski AI method cleanup, production backfill run, demo QA, WebSocket, bilanço PDF, cursor pagination, `/v1/events`.

### Sprint 1 — Core API (TAMAM, 2026-05-12 → 2026-05-18)

9 canlı endpoint, API key auth (bcrypt), tier-aware sliding window rate limit (Redis Lua atomic), per-request usage tracking, AI worker (Celery Beat, idempotent), 4-state AI endpoint semantik, settings-driven AI model selection (Haiku 4.5 default, Sonnet 4.6 hazır).

12 PR squash merge edildi. Detay: [`docs/sprint-1-closeout.md`](docs/sprint-1-closeout.md).

### Sprint 0 — Foundation (TAMAM, 2026-05-12 → 2026-05-14)

PR #1 (`c373c1f`) + PR #2 (`4ae6eec`). Repo iskeleti, KAP scraper, AI enrichment POC, 3 model + migration 001, 69 ticker seed, Docker stack çalışır.
