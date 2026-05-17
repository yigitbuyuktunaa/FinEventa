# SPRINT.md - BorsaData API

> Mevcut sprint'in hedeflerini, görev listesini ve Definition of Done'unu tutar.
> Her oturum başında bu dosyayı oku.

---

## Mevcut Sprint

**Sprint 1 - Core API**
**Süre:** Hafta 3-4 (2026-05-12 → 2026-06-08)
**Status:** Devam ediyor. PR #8 üç parça olarak merge edildi (#12, #13, #14); PR #8 cleanup follow-up açılıyor. Sırada PR #9 (Stripe + signup), PR #10 (Sonnet 4.6, opsiyonel).
**Versiyon hedefi:** v0.2.0-alpha (auth + ilk endpoint'ler)

---

## Sprint Hedefi

FastAPI app ayağa kalkıyor, API key auth çalışıyor, rate limit Redis sliding window ile çalışıyor, 9 endpoint canlı, Stripe webhook'ları subscribe/cancel/update flow'unu çevriyor, ilk ödeyen kullanıcı teknik olarak mümkün. Henüz public launch yok (Sprint 4), kapalı beta hazırlığı yapılıyor.

---

## Görev Listesi (taslak, planlama oturumunda netleşecek)

### A. FastAPI Setup

- [x] `app/main.py` structured logging + Sentry hooks (Sprint 0'da yapıldı)
- [x] Async DB session dependency (Sprint 0'da yapıldı)
- [x] Error handler middleware (`BorsaDataError` → JSON envelope) - PR #3
- [x] CORS middleware (config-driven allowlist) (Sprint 0'da yapıldı)
- [ ] OpenAPI metadata + tag'ler (her endpoint PR'ında inkremental)

### B. Auth + Rate Limit + Usage Tracking

- [x] User, ApiKey, Subscription, ApiUsage modelleri + migration - PR #4a (`b4bcb2d`)
- [x] API key generation flow (secrets.token_urlsafe(32) + bcrypt) - PR #4b (`a3dae58`)
- [x] `middleware/auth.py` API key bcrypt hash compare - PR #5 (`2ae17b2`)
- [x] `middleware/rate_limit.py` Redis sliding window per-tier - PR #6 (`0821034`)
- [x] `middleware/usage_tracking.py` request sonrası per-request insert - PR #14 (`19f94c1`)
- [ ] Usage tracking batch insert optimizasyonu - ileride volume artınca ayrı PR

### C. Endpoint'ler (9 adet)

- [x] `GET /v1/health` - PR #3 (postgres + redis dependency check)
- [x] `GET /v1/companies` - PR #7 (`ec834c4`)
- [x] `GET /v1/companies/{ticker}` - PR #7 (`ec834c4`)
- [x] `GET /v1/kap/notifications` - PR #7 (`ec834c4`, filter + offset paginate, AwareDatetime range, enrichment_status)
- [x] `GET /v1/kap/notifications/{id}` - PR #7 (`ec834c4`, selectinload enrichment)
- [x] `GET /v1/kap/notifications/{id}/summary` - PR #13 (`b11923e`)
- [x] `GET /v1/kap/notifications/{id}/sentiment` - PR #13 (`b11923e`)
- [x] `GET /v1/kap/notifications/{id}/classify` - PR #13 (`b11923e`)
- [x] `GET /v1/usage` - PR #14 (`19f94c1`)

### D. Stripe Entegrasyonu

- [ ] Stripe Products + Prices (4 tier: hobby, startup, pro, enterprise)
- [ ] `services/billing.py` Stripe client wrapper
- [ ] Webhook handler: `customer.subscription.{created,updated,deleted}`
- [ ] Webhook signature verification
- [ ] Signup → Stripe Checkout → API key generation flow

### E. Test Genişletme

- [ ] Endpoint integration testleri (httpx AsyncClient)
- [ ] Auth middleware unit + integration
- [ ] Rate limit testleri (mock Redis)
- [ ] Stripe webhook simulation testleri
- [ ] Coverage hedefi: %75+

---

## Definition of Done (Sprint 1)

- 9 endpoint authenticated user ile çalışıyor
- Rate limit her tier için doğru çalışıyor (load test ile doğrulanmış)
- Stripe webhook → DB sync end-to-end test edildi
- OpenAPI docs otomatik üretiliyor (`/docs`, `/redoc`)
- Coverage %75+
- CI'da tüm jobs yeşil
- `make up` ile tüm stack ayağa kalkıyor, health endpoint 200 dönüyor

---

## Bilinen Riskler

1. **Stripe test mode + production mode ayrımı.** Webhook signature verification dev'de bypass'lanmamalı, ngrok ile gerçek test webhook'larıyla doğrula.
2. **Rate limit Redis bağlantısı kopması.** Redis down olduğunda fail-open mu fail-close mu, kararı önceden ver (önerim: fail-open + Sentry alert).
3. **API key rotation.** Sprint 1 scope dışı ama key revoke endpoint'i baştan düşün, sonradan retrofit zor.
4. **Sprint 0'dan devreden manuel görevler.** Anthropic API key, Supabase Pro, Upstash, domain. Yiğit bunları halledecek.

---

## Sprint Notları

- 2026-05-14: Sprint 1 erken başladı (Sprint 0 follow-up bug fix PR #2 ile pipeline doğrulandıktan sonra)
- 2026-05-26: Originally planned Sprint 1 start (12 günlük buffer kullanıldı)
- 2026-05-17: PR #8 üç parçaya bölündü: 8.1 AI enqueue pipeline, 8.2 stored AI result endpoint'leri, 8.3 usage tracking + `/v1/usage`.
- 2026-05-17: PR #8 parçaları merge edildi: #12 AI enqueue pipeline, #13 AI result endpoint'leri, #14 usage tracking. Cleanup follow-up kalan P2/P3 borçları kapatıyor.

## PR Dilimleme Planı

Sprint 1 scope'u tek PR'a sığmaz (CLAUDE.md 2.3: max 400 satır). Sıra:

1. **PR #3 - FastAPI scaffolding** ✅ (error handler + /v1/health)
2. **PR #4 - Auth models + bcrypt + key generation utility** (User, ApiKey, Subscription, ApiUsage tabloları + migration 002)
3. **PR #5 - Auth middleware** (API key bcrypt compare, tests)
4. **PR #6 - Rate limit middleware** (Redis sliding window, tests with fakeredis)
5. **PR #7 - Read endpoints** ✅ (companies + kap notifications list/detail) - squash merge `ec834c4`
6. **PR #8.1 - AI enqueue pipeline** ✅ - PR #12 squash merge `fde4d3b`
7. **PR #8.2 - AI result endpoints** ✅ - PR #13 squash merge `b11923e`
8. **PR #8.3 - Usage tracking** ✅ - PR #14 squash merge `19f94c1`
9. **PR #8 cleanup - Sprint 1 follow-up** (PR #8 audit P2/P3 cleanup)
10. **PR #9 - Stripe** (services/billing + webhook + signup flow)
11. **PR #10 - Sonnet 4.6 ek modeli** (optional ayrı PR, costs.py pricing eklemesi)

Her PR ayrı CI, ayrı review, daha hızlı feedback.

---

## Geçmiş Sprint Özetleri

### Sprint 0 - Foundation (TAMAM, 2026-05-12 → 2026-05-14)

`feat/sprint-0-foundation` PR #1 squash merge edildi `c373c1f`. 36 commit, 75 unit test + 15 integration test, %62 coverage, lint/format/mypy strict yeşil.

**Çıktılar:**
- Repo iskeleti (Docker, CI, Alembic, klasör yapısı)
- DB: 3 model (Company, KapNotification, KapEnrichment), migration round-trip OK
- KAP scraper (httpx + BeautifulSoup, fixture + production mode)
- AI enrichment POC (AIEnricher + Celery worker + prompt v1 + cost tracking)
- 69 BIST ticker hardcoded seed
- README "Yerel Geliştirme" bölümü

**Açık manuel doğrulama (API key gelince):**
- 500+ bildirim enriched layer'da
- 100 bildirim AI kalite testi
- 24 saat scraper run
- Cost CSV export scripti (log var, CSV yok)

**Devredilen Sprint 2 işi:**
- `prompts/financial_analyze_v1.txt` PDF analizi sprint'inde

**Mimari kararlar (referans için):**
1. Scraper httpx + BeautifulSoup, Playwright Sprint 2'ye
2. Sadece 3 tablo Sprint 0'da, diğer 5 model Sprint 1'de
3. AI worker idempotency: `notification_id` PK + `get_by_notification_id` check
4. Repository pattern disiplinli (`session.commit()` repository içinde sıfır kez)
5. Scraper fixture mode CI'da KAP'a bağımlı olmaktan kurtarıyor
