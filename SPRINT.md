# SPRINT.md - BorsaData API

> Mevcut sprint'in hedeflerini, görev listesini ve Definition of Done'unu tutar.
> Her oturum başında bu dosyayı oku.

---

## Mevcut Sprint

**Sprint 2 — Billing + External Docs**
**Süre:** Hafta 5-6 (2026-05-19 → 2026-06-15)
**Status:** Başlamadı. Önce PR #9 (Stripe), sonra Mintlify docs sprint.
**Versiyon hedefi:** v0.3.0-alpha (self-serve signup + ödeyen kullanıcı + public docs)

---

## Sprint 2 Hedefi

İlk ödeyen kullanıcının teknik olarak ödeyip, otomatik API key alıp, public docs üzerinden onboard olabilmesi. Sonunda end-to-end flow şu olmalı:

```
landing page → Stripe Checkout → webhook → API key oluştur → email gönder → docs.borsadata.* üzerinden "first call in 5 minutes"
```

---

## Görev Listesi

### A. Stripe + Signup (PR #9 ve alt-PR'lar)

PR #9 tek parça olmayacak; aşağıdaki dilimleme planlanıyor:

- [ ] **PR #9.1 — services/billing.py** Stripe client wrapper, idempotent webhook handlers
- [ ] **PR #9.2 — webhook handler** `customer.subscription.{created,updated,deleted}` + signature verification + retry semantik
- [ ] **PR #9.3 — signup flow** signup → Stripe Checkout → webhook → ApiKeyRepository.create + email
- [ ] **PR #9.4 — tests** Stripe Webhook sim + integration test'leri

**Memory notları (PR #5'ten devredilen requirement'lar):**
- `ApiKeyRepository.create()` çağrısı `IntegrityError` retry loop (max 3) ile sarılmalı — key_prefix collision için
- `hash_password` yazılırken bcrypt.hashpw'a `truncate_error=True` geçilmeli — Latin-1 dışı karakterli password için silent truncation = auth bypass riskini önler

### B. Public Docs (Mintlify)

Önce repo içi MDX content (`docs/`) sağlamlaştırılacak, sonra Mintlify project bağlanacak. Plan:

- [x] **Docs Foundation PR** — repo içi reality-catchup docs (architecture, api-reference, local-development, configuration, operations-runbook, sprint-1-closeout) ✅
- [ ] **PR docs-1** Mintlify project init, `docs.json`, theme, GitHub deploy, geçici `borsadata.mintlify.app`
- [ ] **PR docs-2** OpenAPI export pipeline + 9 endpoint API reference auto-gen
- [ ] **PR docs-3** Getting Started + Authentication + Rate Limits guides
- [ ] **PR docs-4** Architecture (public-facing) + Errors reference + Changelog
- [ ] *Domain (`borsadata.io`) alındığında 1 PR'lık DNS swap*

SDK + Cookbook + Tutorial Sprint 3+ olarak ertelendi.

### C. Test + Operations

- [ ] Stripe webhook integration test (signature verification real flow)
- [ ] Signup flow E2E test
- [ ] Smoke test script (post-deploy curl seti)
- [ ] Coverage hedefi: %80+ (Sprint 1 sonu %84, gerilemesin)

---

## Definition of Done (Sprint 2)

- Stripe test mode'da end-to-end ödeme + API key flow çalışıyor
- Webhook signature verification production setting'leri ile doğrulandı
- ngrok veya Stripe CLI ile gerçek webhook delivery test edildi
- 9 endpoint'in OpenAPI spec'i Mintlify üzerinde gözüküyor
- Public docs sitesi en az `borsadata.mintlify.app` üzerinden ulaşılabilir
- Sprint 1 coverage seviyesi korundu

---

## Bilinen Riskler

1. **Stripe test mode + production mode farkı.** Webhook secret + API key set'leri ayrı; .env'de tek tanım, env-per-environment.
2. **bcrypt cost factor 12 latency.** Signup flow'da blocking olmamalı — `run_in_executor` ile thread'e taşı.
3. **Webhook retry idempotency.** Stripe aynı event'i tekrar tetikleyebilir; handler `stripe_event_id` unique constraint ile guard etmeli.
4. **Mintlify free plan limitleri.** Custom domain, search, AI chat hangi tier'da? Domain swap öncesi netleştir.

---

## Sprint Notları

- 2026-05-18: Sprint 1 kapandı (PR #16 squash merge, `8d28b59`). Stripe Sprint 1'den Sprint 2'ye taşındı. Detay için bkz. [`docs/sprint-1-closeout.md`](docs/sprint-1-closeout.md).
- 2026-05-18: Docs Foundation PR açıldı — `docs/architecture-notes.md` yerine 6 yeni dosyaya genişletildi, README + SPRINT gerçekle hizalandı.

---

## Geçmiş Sprint Özetleri

### Sprint 1 — Core API (TAMAM, 2026-05-12 → 2026-05-18)

**Çıktılar:** 9 canlı endpoint, API key auth (bcrypt), tier-aware sliding window rate limit (Redis Lua atomic), per-request usage tracking, AI worker (Celery Beat, idempotent), 4-state AI endpoint semantik, settings-driven AI model selection (Haiku 4.5 default, Sonnet 4.6 hazır).

**Squash merge edilen PR'lar:** #3 (`61e00d9`), #4a (`b4bcb2d`), #4b (`a3dae58`), #5 (`2ae17b2`), #6 (`0821034`), #7 (`ec834c4`), #11 (`75277c0`), #12 (`fde4d3b`), #13 (`b11923e`), #14 (`19f94c1`), #15 (`63516f8`), #16 (`8d28b59`).

**Sprint 2'ye taşınanlar:** PR #9 (Stripe + signup flow). Detaylı retrospective için bkz. [`docs/sprint-1-closeout.md`](docs/sprint-1-closeout.md).

### Sprint 0 — Foundation (TAMAM, 2026-05-12 → 2026-05-14)

PR #1 (`c373c1f`) + PR #2 (`4ae6eec`). Repo iskeleti, KAP scraper, AI enrichment POC, 3 model + migration 001, 69 ticker seed, Docker stack çalışır.
