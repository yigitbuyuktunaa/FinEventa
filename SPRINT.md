# SPRINT.md — BorsaData API

> Mevcut sprint'in hedeflerini, görev listesini ve Definition of Done'unu tutar.
> Her oturum başında bu dosyayı oku.

---

## Mevcut Sprint

**Sprint 1 — Core API**
**Süre:** Hafta 3-4 (2026-05-26 → 2026-06-08)
**Status:** Henüz başlamadı, Yiğit onayı bekleniyor
**Versiyon hedefi:** v0.2.0-alpha (auth + ilk endpoint'ler)

---

## Sprint Hedefi

FastAPI app ayağa kalkıyor, API key auth çalışıyor, rate limit Redis sliding window ile çalışıyor, 9 endpoint canlı, Stripe webhook'ları subscribe/cancel/update flow'unu çevriyor, ilk ödeyen kullanıcı teknik olarak mümkün. Henüz public launch yok (Sprint 4), kapalı beta hazırlığı yapılıyor.

---

## Görev Listesi (taslak, planlama oturumunda netleşecek)

### A. FastAPI Setup

- [ ] `app/main.py` structured logging + Sentry hooks
- [ ] Async DB session dependency
- [ ] Error handler middleware (`BorsaDataError` → JSON envelope)
- [ ] CORS middleware (config-driven allowlist)
- [ ] OpenAPI metadata + tag'ler

### B. Auth + Rate Limit + Usage Tracking

- [ ] User, ApiKey, Subscription, ApiUsage modelleri + migration
- [ ] `middleware/auth.py` API key bcrypt hash compare
- [ ] `middleware/rate_limit.py` Redis sliding window per-tier
- [ ] `middleware/usage_tracking.py` async batch insert
- [ ] API key generation flow (secrets.token_urlsafe(32) + bcrypt)

### C. Endpoint'ler (9 adet)

- [ ] `GET /v1/health`
- [ ] `GET /v1/companies`
- [ ] `GET /v1/companies/{ticker}`
- [ ] `GET /v1/kap/notifications` (filter + paginate)
- [ ] `GET /v1/kap/notifications/{id}`
- [ ] `GET /v1/kap/notifications/{id}/summary`
- [ ] `GET /v1/kap/notifications/{id}/sentiment`
- [ ] `GET /v1/kap/notifications/{id}/classify`
- [ ] `GET /v1/usage`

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

- 2026-05-26: Sprint 1 başlangıç tarihi (Sprint 0 14 Mayıs'ta kapandı, 12 günlük buffer)

---

## Geçmiş Sprint Özetleri

### Sprint 0 — Foundation (TAMAM, 2026-05-12 → 2026-05-14)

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
