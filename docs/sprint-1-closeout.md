# Sprint 1 Closeout

> Sprint 1 retrospective. 2026-05-12 → 2026-05-18. Tüm PR'lar, çıktılar, taşınanlar, açık risk'ler.

---

## Sprint 1 Hedefi vs Gerçek

**Plandaki hedef:**
> FastAPI app ayağa kalkıyor, API key auth çalışıyor, rate limit Redis sliding window ile çalışıyor, 9 endpoint canlı, Stripe webhook'ları subscribe/cancel/update flow'unu çevriyor, ilk ödeyen kullanıcı teknik olarak mümkün.

**Gerçek:**

| Hedef | Durum |
|---|---|
| FastAPI app ayağa kalkıyor | ✅ |
| API key auth (bcrypt) | ✅ |
| Rate limit Redis sliding window (per-tier) | ✅ |
| 9 endpoint canlı | ✅ |
| Stripe webhook + signup flow | ⏭️ Sprint 2'ye taşındı |
| İlk ödeyen kullanıcı teknik olarak mümkün | ⏭️ Stripe bekleniyor |

**Bonus eklenenler (planda yoktu, ama yapıldı):**
- ✨ Per-request usage tracking middleware + `/v1/usage` endpoint
- ✨ AI endpoint'ler için 4-state semantik (200/202/404/502)
- ✨ Settings-driven AI model seçimi (Sonnet 4.6 hazır, restart ile geçiş)
- ✨ Boot-time validator'lar (REDIS_URL TLS, AI_PRIMARY_MODEL registered)

---

## Merged PR'lar

Tarih sırasıyla, en eskiden en yeniye:

| # | Commit | Branch | Konu | Satır |
|---|---|---|---|---|
| #3 | `61e00d9` | `feat/sprint-1-pr3-fastapi-scaffolding` | Error handler middleware + `BorsaDataError` → JSON envelope + `/v1/health` | ~280 |
| #4a | `b4bcb2d` | `feat/sprint-1-pr4a-auth-models` | User, ApiKey, Subscription, ApiUsage modeller + migration 002 + 4 repository | ~520 |
| #4b | `a3dae58` | `feat/sprint-1-pr4b-bcrypt-keygen` | bcrypt password hash + API key generation utility (`secrets.token_urlsafe(32)`) | ~180 |
| #5 | `2ae17b2` | `feat/sprint-1-pr5-auth-middleware` | `middleware/auth.py` + `AuthContext` frozen dataclass + `last_used_at` sync | ~390 |
| #6 | `0821034` | `feat/sprint-1-pr6-rate-limit` | Tier-aware sliding window + monolitik Lua + Redis TLS validator + credential strip log | ~470 |
| #7 | `ec834c4` | `feat/sprint-1-pr7-read-endpoints` | 4 read endpoint + `Envelope[T]` generic + window function atomic list+count + ILIKE escape + AwareDatetime + offset DoS cap | ~1670 (tests-heavy) |
| #11 | `75277c0` | `docs/sprint-md-sync` | SPRINT.md gerçeklik hizalama (status `Devam ediyor — 5/8 PR merged`) | ~5 |
| #12 | `fde4d3b` | `feat/sprint-1-pr8-1-ai-worker` | Celery Beat + `enqueue_pending_enrichments` + idempotency guard + assert→raise fix + `worker_prefetch_multiplier=1` | ~600 |
| #13 | `b11923e` | `feat/sprint-1-pr8-2-ai-endpoints` | 3 AI endpoint (summary/sentiment/classify) + 4-state semantik + prompt_version schema'lardan kaldırıldı | ~750 |
| #14 | `19f94c1` | `feat/sprint-1-pr8-3-usage-tracking` | UsageTrackingMiddleware + 3 aggregate method + `GET /v1/usage` + Sentry capture | ~451 |
| #15 | `63516f8` | `fix/sprint-1-pr8-cleanup` | PR #8 audit P2/P3 cleanup (app-level usage_session_factory, retry semantik, period_start/end ISO, dead code, Dockerfile stale comment) | ~150 |
| #16 | `8d28b59` | `feat/sprint-1-pr10-ai-model-selection` | Settings-driven AI model seçimi + Sonnet 4.6 pricing + boot validator | ~111 |

**Toplam:** 12 PR, ~5500 satır kod + test. Tek session'da merge edilmedi — günler/PR'lar boyunca işlendi.

---

## Test ve Coverage Durumu

| Metric | Sprint 1 başı | Sprint 1 sonu |
|---|---|---|
| Toplam test | 75 (Sprint 0) | 255 |
| Unit | 60 | 139 |
| Integration | 15 | 116 |
| Coverage | %62 | %84.07 |
| Coverage gate | %60 | %70 (PR #7'de yükseltildi) |
| Mypy strict | clean | clean |
| Ruff | clean | clean |

CI runtime: ~3 dakika (lint 1m + tests 2m). PR sayısı arttıkça CI cache hit oranı düştü, image rebuild yavaşlatabilir.

---

## Mimari + Convention Kararları

Sprint 1 boyunca konsolide edilen kural ve pattern'ler:

1. **Router prefix:** Her router `APIRouter(prefix="/x")` ile kendi alt path'ini tanımlıyor, `app.include_router(r, prefix="/v1")` ile mount ediliyor → `/v1/x`. Çift prefix tuzağı bilinçli olarak yakalanıyor (PR #7 review'da).
2. **Repository pattern:** `session.commit()` repository içinde sıfır kez. Service/router/middleware seviyesinde.
3. **`Envelope[T]` generic:** List endpoint'lerde `data + pagination + disclaimer`, detail'de `response_model_exclude={"pagination"}` ile pagination kaldırılır.
4. **List + count atomic:** `select(Model, func.count().over().label("total_count"))` — tek SELECT'te rows + total (snapshot race önler).
5. **ILIKE wildcard escape:** `_escape_like()` helper backslash-first sıralamasıyla, `.ilike(..., escape="\\")` ile parametre olarak veriliyor.
6. **AwareDatetime query param:** `Annotated[AwareDatetime | None, Query(alias="from")]`. Naive datetime → 422 → handler 400 envelope.
7. **RequestValidationError → 400 envelope:** `error_handler.py`'da custom handler, `loc` tuple'ı `query.limit`/`body.x.y` formatında dot-join.
8. **Offset DoS cap:** `Query(0, ge=0, le=100_000)` — büyük OFFSET tablo taraması engellendi.
9. **AI 4-state semantik:** `done`/`pending`/`processing`/`failed` durumları HTTP 200/202/202/502'ye eşlenir. Stored AI result endpoint'leri salt-okur DB cache, AI çağrısı tetiklemez.
10. **Settings-driven AI model:** `AI_PRIMARY_MODEL` env var ile model swap (Haiku ↔ Sonnet 4.6). Boot validator pricing tablosunda olmayan modeli reddediyor.
11. **TIMESTAMPTZ + aware datetime:** PR #5 + PR #15'te tekrarlanan bug fix'leri sonrası kural netleşti — DB'ye yazılırken kolon tipini doğrula, naive yazma TIMESTAMPTZ'ye.
12. **Domain exception → header propagation:** `BorsaDataError.headers` field'ı, error handler otomatik kopyalar. `RateLimitExceeded` `Retry-After` + `X-RateLimit-*` bunu kullanıyor.
13. **Fail-open + Sentry capture pattern:** Redis fail (rate limit, usage tracking) → swallow + `sentry_sdk.capture_exception(exc)` + warning log + request akışı bloklanmaz.

Detay için: [`CLAUDE.md`](../CLAUDE.md) ve [`docs/architecture.md`](architecture.md).

---

## Sprint 2'ye Taşınan İşler

### PR #9 — Stripe + Signup Flow (alt-PR'lara bölünecek)

- `services/billing.py` Stripe client wrapper
- Webhook handler: `customer.subscription.{created,updated,deleted}` + signature verification
- Signup → Stripe Checkout → API key generation + email
- **Memory'den devredilen requirement'lar:**
  - `ApiKeyRepository.create()` `IntegrityError` retry loop (max 3) — key_prefix collision için
  - `bcrypt.hashpw` `truncate_error=True` — Latin-1 dışı password silent truncation = auth bypass riski

### Mintlify Public Docs Sprint

Bu repo içi Docs Foundation PR'ı sonrası, ayrı bir sprint:
- Mintlify project init + `borsadata.mintlify.app` (domain alındığında `docs.borsadata.io` swap)
- OpenAPI export pipeline
- Getting Started / Authentication / Rate Limits guide'ları
- Architecture overview (public-facing)
- Changelog skeleton

---

## Sprint 2'ye Taşınan Tech Debt

| Borç | Konum | Risk |
|---|---|---|
| `_utcnow()` naive datetime yazımı TIMESTAMPTZ kolonlara | `api/app/db/models.py:33` | `users.update_last_login` ve diğer kullanımlar buggy. UTC+3 shift. PR #5'te `api_keys.update_last_used` fix'lendi ama sweep eksik. |
| Scraper worker Celery Beat'e bağlı değil | `api/app/workers/scraper_worker.py` | Manuel çalıştırılıyor (Sprint 0 POC). Production'da otomatik tetiklenmeli. |
| Application cache yok | — | Hot endpoint'ler (companies list, KAP recent) her seferinde DB'ye gidiyor. 60s TTL Redis cache eklenmeli. |
| `/openapi.json` prod'da kapalı | `api/app/main.py:71-72` | Mintlify auto-gen için açmak gerek. Public yapmadan önce sensitive field var mı audit lazım. |
| CHANGELOG yok | repo kökü | Sprint 2 docs sprint'inde eklenecek. |
| Smoke test script yok | `api/scripts/` | Şimdilik manuel curl seti runbook'ta. Sprint 2'de script'leşecek. |
| Cost dashboard yok | — | `ai_worker_cost_breakdown` log event'larından ad-hoc çıkarılıyor. Otomatize edilmesi gerek. |
| Webhook idempotency için `stripe_event_id` tablo yok | DB schema | PR #9 ile gelecek. |
| Worker scale-out engeli | `celery_app.py` | Beat aynı process'te (`-B` flag). Çoklu worker'a geçmek için Beat'i ayır. |

---

## Açık Risk'ler

1. **bcrypt cost factor 12 latency.** Signup flow'da blocking → request thread bloklayabilir. PR #9'da `run_in_executor` ile thread'e taşımak gerek.
2. **Webhook retry idempotency.** Stripe aynı event'i tekrar tetikleyebilir; handler `stripe_event_id` unique constraint ile guard etmeli yoksa duplicate subscription oluşturur.
3. **AI key rotation flow yok.** Key compromise olursa manuel revoke + new key issue. Sprint 2/3'te user-facing endpoint gerek.
4. **Rate limit testleri lokal venv'de `lupa` yoksa silent fail-open path test eder.** `pip install -e ".[dev]"` zorunlu, dev onboarding'da flagle.
5. **macOS sync duplicate dosyalar (`*  2.py`)** her sprint başında bir kere temizleme gerektiriyor. Pre-commit hook eklenebilir.
6. **Domain (`borsadata.io`) alınmamış.** Public docs ve API URL'leri kararlı değil. Mintlify sprint'te placeholder `borsadata.mintlify.app` kullanılacak.

---

## Notable PR Audit Bulguları (PR #8 + #16)

Sprint sonunda yapılan code-reviewer + security-auditor audit'lerinden çıkan ve fix'lenen item'lar (referans için, hepsi kapatıldı):

**P1 (kritik, kapatıldı):**
- `assert self._anthropic is not None` production path'te → `raise MissingAPIKeyError` ile değiştirildi (PR #12)
- 409 ConflictError AI endpoint'ler için yanlış semantik → 202 + EnrichmentPendingResponseSchema 4-state'e değiştirildi (PR #13)
- `prompt_version` AI response'da expose ediliyordu → internal field olarak schema'lardan kaldırıldı (PR #13)
- TIMESTAMPTZ + naive datetime 3 aggregate method'da → aware datetime'a geçildi (PR #15)
- Hardcoded `ANTHROPIC_MODEL` constant → settings-driven (PR #16)

**P2/P3 (cleanup, PR #15'te kapatıldı):**
- `_usage_session` workaround → app-level `usage_session_factory`
- AI retry semantik: retry hakkı varken `processing`, son retry patlarsa `failed`
- `/v1/usage` response `period_start` + `period_end` ekledi (önceden sadece `period` string'i vardı)
- Dead code `count_by_key_in_window` repository'den silindi
- `Dockerfile.worker` Sprint 0 stale comment temizlendi
- `get_call_timestamp_ms()` private (`_`) yapıldı

---

## Sprint 1 Çıkarımları

**İyi giden:**
- PR boyutlarını disiplinli tutmak (PR #7 hariç ki tests heavy idi)
- Plan-önce-kod-sonra workflow konsantrasyonu artırdı
- Subagent kullanımı (researcher + architect + code-reviewer + security-auditor) audit kalitesini yükseltti
- 4-state semantik gibi non-trivial kararlar sprint sırasında konsolide oldu

**Tekrarlanmaması gereken:**
- PR #7 1670 satıra çıktı (test ağırlığı ile). Bir sonraki büyük read endpoint sprint'inde tests'i ayrı PR'a almak lazım.
- README + SPRINT.md sprint boyunca gerçeklikle senkron tutulmadı → bu Foundation PR'ı çıkararak temizledik. Bundan sonra her PR'da `SPRINT.md` güncellenmeli.
- macOS sync duplicate dosyalar 3 ayrı PR'da CI'ı kırdı. Pre-commit hook yazılmalı.

**Sürpriz yok:**
- Sprint 1 fiziksel olarak planlandığı gibi tamamlandı (Stripe hariç). Stripe'ı taşımak doğru karardı; ayrı bir disiplin gerektiriyor (webhook retry, signature verification, IntegrityError retry loop).
