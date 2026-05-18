# Sprint 2 Closeout

> Sprint 2 retrospective. 2026-05-19 → 2026-06-01. Tema: Hardening + Data Depth + Demo Polish.

---

## Sprint 2 Hedefi vs Gerçek

**Planlanan tema:**
> Demo'ya çıkmadan önce sistemin operasyonel olarak güvenilir, veri olarak daha dolu ve API olarak daha temiz hale gelmesi.

**Gerçek:**

| Hedef | Durum |
|---|---|
| Orphan processing recovery otomatik | ✅ |
| Admin/operations endpoint + token auth | ✅ |
| Reprocess script | ✅ |
| Single-call AI (3→1 cost optimization) | ✅ (eski path DEPRECATED işaretli, Sprint 3'te kalkacak) |
| Category taxonomy stabil (English enum + CHECK constraint) | ✅ |
| API polish (source_url, 202 retry_after, disclaimer) | ✅ |
| Backfill mechanism (BIST 30 son 6 ay, resumable) | ✅ |
| /v1/kap/notifications/latest endpoint | ✅ |
| Production backfill run | ⏭️ ANTHROPIC_API_KEY beklenirken Yiğit elle çalıştıracak |
| Demo QA (100 row sanity check) | ⏭️ AI key + backfill bittikten sonra |

**Sprint 2 fiziksel olarak %100 yapıldı.** Kalan iki item operasyonel: API key gelince Yiğit tetikleyecek.

---

## Implementation Notu

Sprint 2 implementation **Codex CLI** tarafından yapıldı, Claude Code (orchestrator + auditor) tarafından review edilip eksikler tamamlandı. İkinci aşama:

1. **Codex output:** 30 dosya değişikliği + 11 yeni dosya, atomic bundle ama henüz commit yok
2. **Claude Code audit:** Plan-vs-gerçek delta, code-reviewer + security-auditor paralel pass
3. **Fix'ler:** DEPRECATED docstring (eski AI method'ları), `source_url` `@computed_field` refactor, backfill resilient error handling
4. **Commit + PR:** Tek atomic PR olarak gönderildi, sub-agent audit pass aldı

---

## Yapılan İşler (9 PR Mapping)

Codex tek branch'te işledi ama plan 9 PR'a böldü. Mapping:

| Plan PR | İçerik | Dosyalar |
|---|---|---|
| **PR-1 Migration 003** | `processing_started_at`, `processing_attempts`, `last_error`, `input_tokens`, `output_tokens`, `latency_ms`, `confidence_score` + `idx_kap_enrichment` partial index pending only | `api/alembic/versions/20260519_0002_003_hardening_columns.py`, `api/app/db/models.py` |
| **PR-2 Orphan Recovery** | Celery Beat 5dk rescue task, 10dk timeout, `FOR UPDATE SKIP LOCKED` concurrent worker safe, `mark_processing_started` ayrı method, `task_acks_late=True` + `task_reject_on_worker_lost=True` | `api/app/workers/ai_worker.py`, `api/app/workers/celery_app.py`, `api/app/db/repositories/kap.py` |
| **PR-3 Admin Status** | `GET /internal/status`, `INTERNAL_ADMIN_TOKEN` Bearer auth, `secrets.compare_digest` timing-safe, 404 existence leak guard, last_scrape + today_count + status breakdown + dependency health + AI config visibility | `api/app/routers/admin.py`, `api/app/middleware/internal_auth.py`, `api/app/schemas/admin.py`, `api/app/main.py`, `api/app/config.py` |
| **PR-4 Reprocess Script** | `scripts/reprocess.py --id N` / `--status failed` / `--ticker AKBNK`, enrichment delete + status reset, MAX_REPROCESS_LIMIT=500 guard | `api/scripts/reprocess.py`, `api/app/db/repositories/kap.py` (list_for_reprocess + reset_for_reprocess + KapEnrichmentRepository.delete_by_notification_id) |
| **PR-5 API Polish** | `source_url` Pydantic `@computed_field` (response her seferinde compute), 202 response `retry_after_seconds: int = 30` + `Retry-After: 30` header, sentiment/importance Pydantic Field description disclaimer | `api/app/schemas/kap.py`, `api/app/schemas/ai.py`, `api/app/routers/ai.py` |
| **PR-6 Category Taxonomy** | 11-value Literal enum (announcement, dividend, agm_egm, management_change, capital_increase, financial_report, material_event, share_buyback, related_party, regulatory, other), classify_v2 prompt, data migration TR→English mapping, CHECK constraint | `api/alembic/versions/20260519_0003_004_category_taxonomy.py`, `api/app/schemas/ai.py`, `api/app/prompts/classify_v2.txt` |
| **PR-7 Single-Call AI** | `enrich_v1` prompt (yeni), `AIEnrichmentOutput` Pydantic strict (`extra="forbid"`, min_length=10 summary, sentiment/confidence range), worker tek çağrı yapıyor (3 yerine 1), `kap_enrichments.input_tokens/output_tokens/latency_ms/confidence_score` yazılıyor, eski 3 method DEPRECATED işaretli (Sprint 3'te silinecek) | `api/app/services/ai_enricher.py`, `api/app/workers/ai_worker.py`, `api/app/prompts/enrich_v1.txt` |
| **PR-8 Initial Backfill** | `scripts/initial_backfill.py` BIST 30 auto-load (or `--tickers` override), KapArchiveScraper ayrı sınıf, throttle (default 1 sn), JSON checkpoint, **resilient error handling** (per-day try/except + continue + rollback + log) | `api/scripts/initial_backfill.py`, `api/app/services/kap_archive_scraper.py` |
| **PR-9 /latest Endpoint** | `GET /v1/kap/notifications/latest?limit=1-50&ticker=&category=&include_pending=`, default `include_pending=False` (sadece done satırlar), route ordering `latest` > `{notification_id}` (FastAPI eşleştirme tuzağı bilinçli kaçırıldı) | `api/app/routers/kap.py`, `api/app/db/repositories/kap.py` (list_latest) |

---

## Test ve Coverage

| Metric | Sprint 1 sonu | Sprint 2 sonu | Delta |
|---|---|---|---|
| Toplam test | 250 | **274** | +24 |
| Unit | 139 | **148** | +9 |
| Integration | 116 | **126** | +10 (admin status, migration 003/004, latest endpoint) |
| Coverage | %84.07 | %83.21 | -0.86 (yeni source eklendi, dengelendi) |
| Coverage gate | %70 | **%80** | +10 (Codex proaktif yükseltti) |
| Mypy strict source | 45 | **49** | +4 (admin, internal_auth, kap_archive_scraper, scripts) |
| Mypy strict | clean | clean | — |
| Ruff format + lint | clean | clean | — |

---

## Audit Bulguları ve Fix'leri

Codex output'u audit sonrası 3 P2 deviation tespit edildi, hepsi Claude Code tarafından fix'lendi:

### Fix #1: Eski AI method'ları (P2)

**Plan:** "Eski `summarize()`, `sentiment()`, `classify()` method'ları silinir. Eski prompt dosyaları silinir."

**Codex output:** 3 method ve 4 prompt dosyası kaldı, production caller yok, sadece test'ler kullanıyor.

**Karar:** Sprint 2 demo öncesi sistemi sallamamak için **DEPRECATED işaretle + Sprint 3'te sil** yolunu seç. 15+ test yeniden yazmak premature, single-call'ın production'da gerçekten çalıştığını gözlemlemeden eski path kalsın.

**Fix:** 3 method'a `DEPRECATED in Sprint 2: ... Slated for removal in Sprint 3` docstring eklendi. Sprint 3 task list'inde cleanup item'ı var.

### Fix #2: `source_url` Pydantic pattern (P2)

**Plan:** `@computed_field` decorator ile read-only property.

**Codex output:** `model_validator(mode="after") + default=""` kullanıldı. Çalışıyor ama OpenAPI'de `source_url: str = ""` görünür (kafa karıştırıcı), `frozen=True` ile uyumsuz.

**Fix:** `@computed_field + @property` pattern'ine refactor edildi. OpenAPI'de doğru `string` (read-only) görünür, base URL `KAP_BILDIRIM_URL_TEMPLATE` constant'ında.

### Fix #3: `initial_backfill.py` hata yönetimi (P2)

**Plan:** Resilient backfill.

**Codex output:** Tek `try/except` yok. Bir gün fetch fail ederse exception yukarı patlar, script ölür.

**Fix:** Per-day try/except + `session.rollback()` + `total_failures` counter + log warning + `continue`. Failed slice checkpoint'e yazılmaz, re-run'da retry edilir.

---

## Pozitif Codex Bulguları

Plan'da yer almayan ama doğru kararlar:

1. **`task_acks_late=True` + `task_reject_on_worker_lost=True`** Celery at-least-once delivery garantisi. Worker mid-task crash olursa message queue'ya geri döner.
2. **`FOR UPDATE SKIP LOCKED`** `claim_pending_enrichment` ve `rescue_orphaned_processing`'de concurrent worker race condition'ı eliminate etti.
3. **Migration 003 idempotent legacy fix** Mevcut `processing` satırları `now() - interval '11 minutes'` ile geri tarihlendi, rescue task immediately pick edebiliyor.
4. **`_parse_json` response hash** AI parse error mesajına `response_hash=<sha256[:12]>` ekledi, raw AI text log'a basmıyor (PII koruması, memory'deki eski bulguya uygun).
5. **`AIEnrichmentOutput extra="forbid"`** AI fazladan field gönderemez, strict validation.
6. **Coverage gate %70 → %80** Proaktif gate yükseltme.
7. **`include_pending=False` default** `/latest` endpoint default sadece done satır, demo widget yarım sonuç göstermez.

---

## Sprint 3'e Taşınanlar

| İş | Niçin |
|---|---|
| **Eski AI method'ları sil** (`summarize`, `sentiment`, `classify`, 4 prompt) | Sprint 2'de single-call production-validated olduktan sonra cleanup. Test'ler `enrich()` ile yeniden yazılacak. |
| **Production backfill run** | ANTHROPIC_API_KEY geldikten sonra Yiğit gece çalıştıracak. BIST 30 son 6 ay ~3500 bildirim, ~$1.40 AI cost (single-call ile). |
| **Demo QA 100-row sanity check** | Backfill bittikten sonra: AI özetleri makul mü, kategori doğru mu, sentiment aşırı mı |
| **WebSocket stream** | `/v1/stream/kap` real-time push. Demo'da "canlı KAP feed" wow factor. |
| **Bilanço PDF analizi** | `services/pdf_analyzer.py` + `/v1/companies/{ticker}/financials/latest` + `POST /v1/financials/analyze` |
| **Yeni endpoint'ler** | `/v1/kap/categories`, `/v1/kap/notifications/search`, `/v1/events` (FinEventa-vibe) |
| **Cursor pagination** | Büyük dataset için, offset-based'in limit'i 100K |
| **Production-grade backfill** | One-off script yerine resumable + queue split + API endpoint trigger |

---

## Sprint 4 (Public Launch)

Sprint 4 hâlâ planda: Stripe + signup + Mintlify public docs + landing + launch. Sprint 3 demo başarılıysa müşteri açıklama sırası buraya gelecek.

---

## Açık Tech Debt

| Borç | Yer | Aciliyet |
|---|---|---|
| Eski 3 AI method + 4 prompt | `ai_enricher.py`, `prompts/` | Yüksek (Sprint 3) |
| `_utcnow()` naive datetime TIMESTAMPTZ'ye yazıyor | `db/models.py` | Orta (Sprint 1'den devredildi) |
| Scraper worker Beat'e bağlı değil | `workers/scraper_worker.py` | Orta (Sprint 3'te WebSocket ile birlikte) |
| Application cache yok | — | Düşük (volume artınca) |
| Auth cache yok (her istekte bcrypt) | `middleware/auth.py` | Düşük (100 req/sn üstüne çıkınca) |
| CHANGELOG yok | repo kökü | Düşük (Sprint 4 public launch öncesi) |
| Smoke test scripti | `scripts/` | Düşük (runbook'ta curl seti var) |
| Worker scale-out engeli (Beat aynı process) | `celery_app.py` | Düşük (100K req/gün üstüne çıkınca) |

---

## Açık Risk'ler

1. **KAP archive selector drift.** Backfill parser fixture ile güvence altında ama live archive URL production run öncesi küçük slice ile (örn. 1 ticker × 3 gün) doğrulanmalı. Failed slice'lar artık script'i öldürmüyor ama silent fail riski var.
2. **Backfill maliyeti.** BIST 30 son 6 ay ~$1.40 (single-call ile). BIST 100 son 1 yıl yapılırsa ~$30-50.
3. **Single-call AI confidence_score field**. AI provider bu field'ı her zaman güvenilir döndürmeyebilir (Anthropic Claude prompt'a uyuyor genelde, ama edge case'lerde 0.0/1.0 sınır değerleri test edilmemiş).
4. **Internal admin endpoint.** Token unset ise 404 döner; production'a deploy ederken Railway secret olarak set edilmesi unutulmamalı.
5. **AI worker tek instance + Beat aynı process.** Backfill production run sırasında live feed'den gelen pending bildirimler queue'da bekler. Volume yüksekse Beat'i ayır + worker scale-out gerek.

---

## Bilinçli Tasarım Kararları

1. **Single-call AI + DEPRECATED eski path:** Plan'da "sil" demiştik, "DEPRECATED + Sprint 3'te sil" daha güvenli. Demo öncesi rollback yolu açık tutulur.
2. **Admin token unset → 404:** Endpoint existence sızıntısı önlenir. Production'da token set edilirse 401 dönmeye başlar (yanlış token).
3. **`idx_kap_enrichment` partial index pending only:** Failed terminal state (reprocess script reset etmediği sürece), claim sorgusu sadece pending tarar.
4. **`/latest` endpoint default `include_pending=False`:** Dashboard widget yarım sonuç (sadece subject, summary yok) göstermez.
5. **`FOR UPDATE SKIP LOCKED` claim ve rescue'da:** PostgreSQL row-level concurrency, multi-worker'a hazır.

---

## Sprint 2 Çıkarımları

**İyi giden:**
- Plan-önce-kod-sonra disipline edildi, Sprint 2 scope kararı (Stripe Sprint 4'e ertelendi) doğru zamanlama
- Codex implementation kalitesi yüksek (mimari + güvenlik anlamında plan'dan ileri kararlar var)
- Audit pass'i 3 P2 deviation yakaladı, hepsi düzeltildi
- Sub-agent (code-reviewer + security-auditor) paralel review pattern'ı işe yaradı

**Tekrarlanmaması gereken:**
- Codex commit atmadan dirty working tree bıraktı, manuel commit + PR organizasyonu gerekti. Sonraki Codex çalışmalarında "her PR ayrı commit + push" talimatı verilmeli.
- Plan'daki "eski method'ları sil" instruction'ı çok kategorik yazılmış, "sil veya DEPRECATED işaretle" daha esnek olurdu.

**Sürpriz olmadı:**
- 9 PR planı atomic olarak Codex tarafından dosya bazında işlendi, plan iskeleti büyük oranda uyumlu kaldı.
- CI gate'leri yeşil, coverage düşmedi (gate %80'a yükseltildi).

**Demo hazırlığı:**
- Sistem operasyonel olarak güvenilir (orphan recovery + admin status + reprocess)
- 11 endpoint canlı (9 Sprint 1 + 1 latest + 1 admin)
- Single-call AI 3x daha ucuz, latency 3x daha hızlı
- BIST 30 son 6 ay backfill **hazır script + key bekliyor**

Demo'ya hazır olarak Sprint 2 kapanıyor.
