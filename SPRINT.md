# SPRINT.md - FinEventa API

> Mevcut sprint'in hedeflerini, görev listesini ve Definition of Done'unu tutar.
> Her oturum başında bu dosyayı oku.

---

## Mevcut Sprint

**Sprint 5 -- Evaluation, Recipes, Typed Facts + Launch Polish**
**Status:** FEATURE PR'LERİ TAMAMLANDI. Public GitHub polish devam ediyor (2026-06-09).
**Repo:** Açık kaynak, self-hosted, bring-your-own-keys (pivot kararı 2026-06-05).

Sprint 4, planlanan SaaS yol haritasından (Stripe billing, webhook abonelik,
dashboard) **tamamen ayrıldı**. Yeni hedef: CV/portföy değeri, açık kaynak katkı
ve "AI agent'lar ve quant trader'lar entegre edebilsin". Her kullanıcı repoyu
klonlar, kendi API anahtarlarını (Anthropic/SEC/TCMB) `.env`'e koyar, kendi
makinesinde çalıştırır.

Sprint 4'te tamamlanan temel platform:
- **4A** -- Open-source pivot: Subscription/Stripe modeli kaldırıldı, API key bootstrap CLI (`python -m app.cli create-key`), SEC/TCMB poll cadence sıkılaştırıldı.
- **4B** -- MCP server (`fineventa-mcp`): standalone paket, 6 tool + sources resource, Claude Desktop / Cursor entegrasyonu.
- **4C/4D** -- Python SDK (`fineventa-sdk`): sync + async typed client, tam README.
- **4E** -- WebSocket streaming (`WS /v1/stream/filings`): Redis pub/sub fan-out, real-time filing event'leri.

Sprint 5'te tamamlanan ürün/cila katmanı:
- SDK streaming consumer (`client.stream()`).
- Self-hosted Telegram bot, Discord webhook, RAG ingest/ask ve offline analysis notebook recipe'leri.
- AI eval + event-study pipeline, dokümante edilmiş "sentiment forecast değildir" sonucu.
- Filing extraction endpoint'i: typed facts + evidence snippets.
- Historical-context endpoint'i: benzer SEC filing'leri için geçmiş reaksiyon dağılımı.
- AI failover Anthropic-internal modele sadeleştirildi.
- Uygulanmayan TÜİK source kaldırıldı.

Launch polish için kalanlar:
- README/docs/.env.example tutarlılık sweep'i.
- CONTRIBUTING.md, SECURITY.md, issue/PR template, CI badge ve repo topics.
- Public diagram/screenshot asset'i.
- Full-suite son koşu ve `git diff --check`.

NOT: Aşağıdaki Sprint 3 plan detayı (PR-1..PR-9) **tarihsel kayıt** olarak korunur.
Güncel mimari için README.md ve docs/ referans alınmalıdır.

---

## Sprint 3 Hedefi

Mevcut tek-kaynak BIST-merkezli mimariden multi-source event-driven platform'a evrilim. Sprint sonu başarı kriteri: **"event subscription var"** değil, **"multi-source ingestion gerçekten güvenilir çalışıyor."**

Sprint 3 sonunda:
- FinEventa marka identity uygulanmış (title, README, docs, version)
- SEC EDGAR 8-K filings ingestion + AI enrichment canlı
- TCMB EVDS 4 makro indicator ingestion + AI yorum canlı
- TÜİK placeholder adapter + manuel seed (Sprint 4'te full automation)
- KAP scraper kodu **silinmedi**, pasif tutuldu (MKK lisansı gelirse aktive olur)
- Generic `/v1/filings` endpoint multi-source filter ile çalışıyor
- Legacy `/v1/kap/notifications` aynen çalışıyor (backward compat zero downtime)
- Category taxonomy v2 (`category` + `filing_type` + `event_subtype` 3-field model)

Sprint 3'te **YOK** (Sprint 4'e bırakıldı):
- Webhook subscription CRUD + delivery worker
- Stripe billing + signup flow
- Telegram bot
- Dashboard MVP
- Mintlify public docs
- Eski AI method (`summarize`, `sentiment`, `classify`) cleanup

---

## ICP + Pozisyonlama

**FinEventa = Developer-first finansal event API.** Stripe/Linear/PagerDuty modeli (event-driven API).

**Hedef ICP:**
- Türkiye'den yurtdışı pazarlara yatırım yapan bireysel quant developer (~500-1000 kişi)
- Küçük Türk fintech şirketleri (US pazar takip eden, ~50-100 şirket)
- Türk PE/VC firmaları (US public companies izleyen, ~20-50 firma)
- Yurtdışı çalışan Türk dev (kişisel kullanım, ~2000-5000)

**Rakipler:** koyfin, finchat.io, sec-api.io (US odaklı). **Boşluk:** Türkçe AI özet + bilingual + Türk pazar düşmanı olmayan multi-source.

---

## Category Taxonomy v2 (3-Field Model)

| Field | Tip | Niçin |
|---|---|---|
| `category` | VARCHAR(50) + CHECK | Public, stabil, source-agnostic. 9 değer enum. |
| `filing_type` | VARCHAR(50) free, source-specific | `8-K`, `10-K`, `macro_indicator`, `statistical_bulletin`, vb. |
| `event_subtype` | VARCHAR(50) nullable | AI ince semantik: `bankruptcy`, `regulation_fd`, `agm_egm`, vb. |

**Final category v2 enum (9 değer):**

```
announcement       — generic kurumsal bildirim
dividend           — kar payı
corporate_action   — AGM, EGM, sermaye artırımı, buyback, yönetim değişikliği
financial_report   — bilanço, çeyrek sonuçlar
material_event     — beklenmedik önemli olay (bankruptcy dahil)
regulatory         — SPK/SEC ihtarı, ceza, regulation_fd
merger_acquisition — M&A, ihale, satın alma
macro_data         — TÜFE, faiz, döviz, GSYH (Yiğit kararı: ayrı kategori)
other              — kategorize edilemeyen
```

**Sprint 2 v1 → Sprint 3 v2 mapping (data migration):**

| v1 category | v2 category | v2 event_subtype |
|---|---|---|
| `agm_egm` | `corporate_action` | `agm_egm` |
| `share_buyback` | `corporate_action` | `share_buyback` |
| `capital_increase` | `corporate_action` | `capital_increase` |
| `management_change` | `corporate_action` | `management_change` |
| `related_party` | `corporate_action` | `related_party_transaction` |
| Diğer 6 | aynen kalır | null |

---

## Görev Listesi (9 PR Sıralı)

PR sıralaması bilinçli: generic endpoint SEC'ten önce açılır ki adapter geldiğinde oturacağı API yüzeyi hazır olur.

### PR-1 — Brand pivot + version (1 gün)

- `api/app/main.py` → `title="FinEventa API"`, description revize
- `README.md` → "BorsaData" → "FinEventa", ICP paragrafı, pozisyon
- `pyproject.toml` → `name = "finevent-api"`, `version = "0.4.0"`
- `docs/brand.md` (yeni) → vizyon, ICP, marka değerleri
- `api/app/routers/health.py` + `tests/integration/test_health_endpoint.py` → version `"0.4.0"`

### PR-2 — Migration 005 + category v2 + sec_companies (2 gün)

**Kritik düzeltme (Yiğit critique #2):** Migration sırası önemli. Yanlış sıra → CHECK constraint ihlali.

**Doğru sıra:**

```sql
-- 1. Yeni column'lar (constraint'ler henüz yok)
ALTER TABLE kap_notifications ADD COLUMN source VARCHAR(20) NOT NULL DEFAULT 'kap';
ALTER TABLE kap_notifications ADD COLUMN filing_type VARCHAR(50);
ALTER TABLE kap_notifications ADD COLUMN external_id VARCHAR(100);
ALTER TABLE kap_enrichments ADD COLUMN event_subtype VARCHAR(50);

-- 2. Backfill external_id (Yiğit critique #5: kap_id null edge case fallback)
UPDATE kap_notifications SET external_id = COALESCE(kap_id, id::text)
  WHERE external_id IS NULL;
ALTER TABLE kap_notifications ALTER COLUMN external_id SET NOT NULL;

-- 3. UPDATE eski category v2 mapping BEFORE dropping/adding CHECK
UPDATE kap_enrichments
SET
  event_subtype = CASE category
    WHEN 'agm_egm' THEN 'agm_egm'
    WHEN 'share_buyback' THEN 'share_buyback'
    WHEN 'capital_increase' THEN 'capital_increase'
    WHEN 'management_change' THEN 'management_change'
    WHEN 'related_party' THEN 'related_party_transaction'
    ELSE event_subtype
  END,
  category = CASE category
    WHEN 'agm_egm' THEN 'corporate_action'
    WHEN 'share_buyback' THEN 'corporate_action'
    WHEN 'capital_increase' THEN 'corporate_action'
    WHEN 'management_change' THEN 'corporate_action'
    WHEN 'related_party' THEN 'corporate_action'
    ELSE category
  END;

-- 4. Eski CHECK drop, v2 CHECK ekle
ALTER TABLE kap_enrichments DROP CONSTRAINT ck_kap_enrichments_category;
ALTER TABLE kap_enrichments ADD CONSTRAINT ck_kap_enrichments_category_v2
  CHECK (category IS NULL OR category IN (
    'announcement', 'dividend', 'corporate_action', 'financial_report',
    'material_event', 'regulatory', 'merger_acquisition', 'macro_data', 'other'
  ));

-- 5. Source CHECK + indexes
ALTER TABLE kap_notifications ADD CONSTRAINT ck_filings_source
  CHECK (source IN ('kap', 'sec_edgar', 'tcmb_evds', 'tuik'));
ALTER TABLE kap_notifications DROP CONSTRAINT IF EXISTS kap_notifications_kap_id_key;
CREATE UNIQUE INDEX uq_filings_source_external ON kap_notifications(source, external_id);
CREATE INDEX idx_filings_source_ticker_date ON kap_notifications(source, ticker, published_at DESC);
CREATE INDEX idx_filings_source_type_date ON kap_notifications(source, filing_type, published_at DESC);

-- 6. SEC companies (exchange + sic_code nullable, Yiğit critique #4)
CREATE TABLE sec_companies (
    id BIGSERIAL PRIMARY KEY,
    cik VARCHAR(10) UNIQUE NOT NULL,
    ticker VARCHAR(10),
    name VARCHAR(255) NOT NULL,
    exchange VARCHAR(50),       -- NULL kabul (company_tickers.json vermez)
    sic_code VARCHAR(10),       -- NULL kabul (submissions detail'inden gelir)
    last_synced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_sec_companies_ticker ON sec_companies(ticker) WHERE ticker IS NOT NULL;
CREATE INDEX idx_sec_companies_synced ON sec_companies(last_synced_at);
```

**Downgrade (Yiğit critique #3): kayıplı kabul.** `corporate_action` → eski 5 kategoriye `event_subtype` varsa map edilebilir, yoksa best-effort. Test "çalışıyor mu" kontrolü, "birebir restore" beklenmez.

### PR-3 — Source registry + ParsedFiling (2 gün)

- `api/app/services/sources/` paketi açılır
- `base.py` — `SourceAdapter` abstract, `ParsedFiling` dataclass
- `kap.py` — mevcut `KapScraper` kodu buraya taşınır, `KapAdapter` wrapper
- `KapNotification` model class aynen kalır, `__tablename__='kap_notifications'`, sadece kolonlar genişler
- Source registry: env-driven enable/disable per source (`KAP_SCRAPING_ENABLED=false` default)
- Tests: registry resolution, adapter contract conformance

### PR-4 — Generic `/v1/filings` endpoint (1 gün)

SEC adapter'dan ÖNCE açılır ki API yüzeyi hazır olsun.

- `GET /v1/filings?source=&ticker=&filing_type=&category=&from=&to=&limit=&offset=`
- `GET /v1/filings/latest?source=&limit=`
- `GET /v1/filings/{id}` + `/summary`, `/sentiment`, `/classify`
- Legacy `/v1/kap/notifications/*` aynen kalır
- Tests: source filter, multi-source aggregation, legacy behavior preservation

### PR-5 — Source-aware AI prompt routing (1 gün)

- `prompts/enrich_v1.txt` → generic fallback
- `prompts/enrich_kap_v1.txt` → KAP context (Türkçe)
- `prompts/enrich_sec_edgar_v1.txt` → SEC context (US)
- `prompts/enrich_tcmb_v1.txt` → makro veri yorumu
- `prompts/enrich_tuik_v1.txt` → istatistiksel bülten
- `AIEnricher.enrich(content, source)` source bazlı prompt seçer
- Tests: her source için doğru prompt seçildi mi

**PR-3.5 audit notu (2026-05-20):** `AIEnrichmentResult.event_subtype` field hazır ama `ai_worker.py` create çağrısında geçmiyor. Yeni prompt'larda `event_subtype` JSON field'ı talep edilmeli ve worker tarafında `KapEnrichmentRepository.create(event_subtype=enrichment.event_subtype)` ile yazılmalı. PR-5 closeout'unda doğrula.

### PR-6 — SEC EDGAR 8-K adapter (7 gün)

**Kritik (Yiğit critique #6):** SEC User-Agent kodda hardcode değil, env-driven.

- `services/sources/sec_edgar.py` (~300 satır)
- Endpoints:
  - `https://www.sec.gov/files/company_tickers.json` ticker/CIK mapping
  - `https://data.sec.gov/submissions/CIK##########.json` şirket submissions
  - `https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&output=atom` son 8-K'lar
- Auth: `User-Agent: {SEC_USER_AGENT}` env'den
- Settings: `SEC_USER_AGENT: str | None`, validator `APP_ENV=production` ise non-empty zorunlu
- `.env.example`: `SEC_USER_AGENT="FinEventa contact@example.com"` placeholder
- Rate limit: 10 req/sn (SEC policy), httpx semaphore
- `scripts/seed_sec_companies.py` company_tickers.json indir, sec_companies seed
- Beat task: `refresh_sec_companies` haftalık, stale refresh
- AI prompt: `enrich_sec_edgar_v1.txt`
- Fixtures: `tests/fixtures/sec_edgar/` 8-K HTML + index.json + atom feed örnekleri
- Tests: 15-20 (parsing, rate limit, CIK lookup, AI integration)

### PR-7 — TCMB EVDS adapter (4 gün)

**Kritik (Yiğit critique):** tarih formatı `dd-mm-yyyy`, ISO değil.

- `services/sources/tcmb_evds.py` (~200 satır)
- Settings: `TCMB_EVDS_API_KEY: str | None`
- 4 indicator:
  - `TP.FG.J0` TÜFE (aylık)
  - `TP.APIFON1` TCMB politika faizi (karar günü)
  - `TP.DK.USD.A` USD/TRY (günlük)
  - `TP.AB.A2.K` Brüt döviz rezervleri (haftalık)
- `_format_date(d: date) -> str` → `d.strftime("%d-%m-%Y")`
- Endpoint: `evds2.tcmb.gov.tr/service/evds/series={code}&startDate=&endDate=&type=json&key=`
- AI prompt: `enrich_tcmb_v1.txt`
- `/v1/macro-indicators` specialized endpoint
- Fixtures + tests: 10-15

### PR-8 — TÜİK placeholder (2 gün)

- `services/sources/tuik.py` interface uyumlu iskelet
- `scripts/seed_tuik_samples.py` 5-10 manuel bülten JSON → DB seed
- AI prompt: `enrich_tuik_v1.txt`
- `docs/sources/tuik.md` — Sprint 4 full automation notu
- Tests: 5-8

### PR-9 — Docs + smoke script (2 gün)

- `docs/architecture.md` UPDATE — multi-source mimari
- `docs/api-reference.md` UPDATE — `/v1/filings` + `/v1/macro-indicators` + `/v1/sec-companies`
- `docs/brand.md` (yeni) — FinEventa vizyonu
- `docs/sources/` klasörü — `kap.md`, `sec_edgar.md`, `tcmb_evds.md`, `tuik.md`
- `docs/configuration.md` UPDATE — `SEC_USER_AGENT`, `TCMB_EVDS_API_KEY`
- `docs/operations-runbook.md` UPDATE
- `scripts/multi_source_smoke.py` — end-to-end smoke
- `docs/sprint-3-closeout.md` (sprint sonunda)

**PR-3.5 audit notları (2026-05-20):**
- `.env.example` başlığı hâlâ "BorsaData API", CORS örnekleri `borsadata.io` domain'leri kullanıyor. FinEventa pivot temizliği için bu sweep'te güncellenmeli.
- `app/services/sources/base.py` `persist_batch` log'unda `error=str(exc)[:200]` field var. Public leak değil ama DB exception mesajları SQL fragment taşıyabilir. Daha kontrollü sanitize (sadece `error_type` + `source` + `external_id`) düşünülmeli.

---

## Yiğit Critique Notları (Plan İçi Korunuyor)

1. **macro_data ayrı category** — şirket olayı değil, müşteri filter mantıklı
2. **Migration UPDATE eski category v2'ye map etmeli** — sıra: column ekle → UPDATE → CHECK drop → CHECK add
3. **Downgrade kayıplı kabul** — `corporate_action` → eski 5 kategoriye deterministik dönmez
4. **sec_companies exchange + sic_code nullable** — company_tickers.json vermez
5. **external_id COALESCE(kap_id, id::text) fallback** — null edge case
6. **SEC User-Agent env-driven** — hardcode yok, production validator
7. **Webhook Sprint 4'e** — sprint odağı multi-source ingestion güvenilirliği

---

## Definition of Done (Sprint 3)

- Migration 005 round-trip (upgrade + downgrade) test edilmiş
- KAP scraper kodu silinmedi, Beat schedule'da disabled
- Legacy `/v1/kap/notifications/*` aynen çalışıyor (zero downtime)
- Generic `/v1/filings` multi-source filter destekliyor
- SEC EDGAR 8-K fixture'da çalışıyor, gerçek API'ya `SEC_USER_AGENT` set ile bağlanabiliyor
- TCMB EVDS 4 indicator fixture'da çalışıyor
- TÜİK placeholder seed çalışıyor
- Source-aware AI prompts doğru routing yapıyor
- CI: ruff + mypy strict + pytest yeşil
- Coverage %80+ korundu

---

## Bilinen Riskler

1. **SEC company_tickers.json doğruluk garantisi yok** (SEC resmi notu). Mitigasyon: cache + haftalık refresh.
2. **TCMB EVDS rate limit dokümante değil**. Mitigasyon: 1 req/sn semaphore + 429 backoff.
3. **TÜİK API beta + stabil değil**. Mitigasyon: Sprint 3'te placeholder.
4. **Migration 005 data corruption riski**. Mitigasyon: test'te eski Sprint 2 enum seed + migration sonrası v2 assert + round-trip.
5. **SEC User-Agent ihlali → IP ban**. Mitigasyon: production validator + .env.example placeholder.
6. **KAP scraper config gate atlanırsa lisans riski**. Mitigasyon: `KAP_SCRAPING_ENABLED=false` default, production'da runbook uyarı.

---

## Sprint Notları

- 2026-05-19: Sprint 2 kapandı (PR #18 squash merge, `8d48f4a`). Mini AI test başarılı (~$0.00138/bildirim, ~2.5s latency, 10/10 kategori doğruluğu).
- 2026-05-19: KAP scraper testi başarısız. KAP web sitesi Next.js App Router'a geçmiş, JS rendering şart. DB bomboş — Sprint 0'dan beri hiç gerçek bildirim çekilmemiş.
- 2026-05-19: MKK kullanım izni metni incelendi. KAP'ı API olarak satmak doğrudan ihlal (7/8 madde).
- 2026-05-19: Sprint 3 plan değişikliği — multi-source pivot. KAP pasif, SEC EDGAR + TCMB + TÜİK aktif. Marka adı FinEventa.
- 2026-05-19: Yiğit'in 7-point review uygulandı.

---

## Sprint 4 Önizleme (TARİHSEL -- bu plan terk edildi)

Sprint 3 kapanışında planlanan Sprint 4 scope SaaS odaklıydı (webhook, Stripe,
Telegram bot, dashboard, Mintlify). 2026-06-05'teki open-source pivot ile bu
plan **iptal edildi**. Gerçekleşen Sprint 4 için yukarıdaki "Mevcut Sprint"
bölümüne bakın. Terk edilen kalemler (kayıt için): webhook subscription CRUD +
delivery worker, Stripe billing + signup, Telegram bot, dashboard MVP, Mintlify
public docs. Bunlar gelir modeline bağlıydı ve self-hosted BYOK ile gereksiz.

---

## Geçmiş Sprint Özetleri

### Sprint 2 — Hardening + Data Depth + Demo Polish (TAMAM, 2026-05-19)

PR #18 (`8d48f4a`). 9-item: orphan recovery, admin status endpoint, reprocess script, single-call AI (3→1), category taxonomy v1 (11-value), API polish, BIST 30 backfill script (KAP JS render nedeniyle veri gelmedi), /latest endpoint. 279 test, %83.10 coverage. Codex implementation + Claude Code audit pattern. Detay: [`docs/sprint-2-closeout.md`](docs/sprint-2-closeout.md).

### Sprint 1 — Core API (TAMAM, 2026-05-12 → 2026-05-18)

9 canlı endpoint, API key auth (bcrypt), tier-aware sliding window rate limit, per-request usage tracking, AI worker (Celery Beat, idempotent), 4-state AI endpoint semantik, settings-driven AI model selection. 12 PR. Detay: [`docs/sprint-1-closeout.md`](docs/sprint-1-closeout.md).

### Sprint 3 -- Multi-Source Foundation (TAMAM, 2026-05-27)

`e3a4fe9`. SEC EDGAR 8-K adapter, TCMB EVDS 4 indicator adapter, TuIK placeholder, migration 005 (source/filing_type/external_id/event_subtype), category v2 (9 values), /v1/filings generic endpoints, source-aware AI prompt routing, FinEventa brand pivot. ~320 test, %80+ coverage. Detay: [`docs/sprint-3-closeout.md`](docs/sprint-3-closeout.md).

### Sprint 2 — Hardening + Data Depth + Demo Polish (TAMAM, 2026-05-19)

PR #18 (`8d48f4a`). 9-item: orphan recovery, admin status endpoint, reprocess script, single-call AI (3→1), category taxonomy v1 (11-value), API polish, BIST 30 backfill script (KAP JS render nedeniyle veri gelmedi), /latest endpoint. 279 test, %83.10 coverage. Codex implementation + Claude Code audit pattern. Detay: [`docs/sprint-2-closeout.md`](docs/sprint-2-closeout.md).

### Sprint 1 — Core API (TAMAM, 2026-05-12 → 2026-05-18)

9 canlı endpoint, API key auth (bcrypt), tier-aware sliding window rate limit, per-request usage tracking, AI worker (Celery Beat, idempotent), 4-state AI endpoint semantik, settings-driven AI model selection. 12 PR. Detay: [`docs/sprint-1-closeout.md`](docs/sprint-1-closeout.md).

### Sprint 0 — Foundation (TAMAM, 2026-05-12 → 2026-05-14)

PR #1 (`c373c1f`) + PR #2 (`4ae6eec`). Repo iskeleti, KAP scraper (live mode artık çalışmıyor — fixture mode OK), AI enrichment POC, 3 model + migration 001, 69 ticker seed, Docker stack.

### Sprint 4 -- Open-Source Pivot + Agent/Developer Integration (TAMAM, 2026-06-06)

SaaS modelinden tamamen çekilme. KAP gerçek endpoint fix (POST disclosure/list/main),
API key bootstrap CLI, SEC/TCMB poll cadence sıkılaştırma, MCP server (`fineventa-mcp`,
6 tool), Python SDK (`fineventa-sdk`, sync + async), WebSocket streaming
(`WS /v1/stream/filings`, Redis pub/sub fan-out). Monorepo 3 izole paket (api/mcp-server/sdk),
her biri ayrı CI job. PR #38..#44.

---

## Sprint 5 Backlog (Planlaniyor)

Open-source self-hosted hedefe uygun, gelir-bağımsız kalemler:

- **TÜİK real HTTP implementation** -- şu an auth-locked (SDMX 401, press API 403); çözüm bulunursa adapter tamamlanır
- **SDK streaming** -- `client.stream()` async iterator (WebSocket consumer)
- **SEC 10-K / 10-Q full text** -- 8-K ötesi filing tipleri
- **Cursor pagination** -- büyük tarihsel dataset query'leri için
- **Launch hazırlığı** -- GitHub polish (CI badge, CONTRIBUTING, topics, public yap), "Show HN" / LinkedIn

Sprint 6+: Bloomberg/ECB adapter, bilanço PDF analizi, historical backfill scriptleri.
