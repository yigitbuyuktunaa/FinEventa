# API Reference

> Sprint 2 itibariyle canlı endpoint'lerin tam sözleşmesi. Auth, envelope, pagination, error formatları.
> URL base: lokal `http://localhost:8000`, prod `https://api.borsadata.io` (henüz yok).

---

## Auth

Public health endpoint (`GET /v1/health`) hariç tüm endpoint'ler API key gerektirir:

```
Authorization: Bearer bdt_live_<rest>
```

Key bulunmazsa veya geçersizse `401 invalid_api_key`. Key revoke edilmişse de aynı response.

Self-serve signup henüz yok (Sprint 3 hedefi). Key'ler şimdilik manuel olarak DB'ye seed ediliyor.

---

## Response Envelope

### Success

```json
{
  "data": { ... } | [ ... ],
  "pagination": { "total": 247, "limit": 50, "offset": 0, "next": "..." },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

`pagination` sadece list endpoint'lerinde döner. Detail endpoint'lerinde `response_model_exclude={"pagination"}` ile JSON'dan çıkarılır.

`disclaimer` her response'da sabit metindir.

### Error

```json
{
  "error": {
    "code": "not_found",
    "message": "Notification 999999 not found.",
    "details": null
  }
}
```

`details` field'ı request validation hatalarında doldurulur (örn. `query.limit` field path'i).

---

## Standart Error Code'ları

| Code | HTTP | Domain Exception | Anlam |
|---|---|---|---|
| `invalid_request` | 400 | `ValidationError`, FastAPI `RequestValidationError` | Eksik/yanlış query param, geçersiz tip |
| `invalid_webhook_signature` | 400 | `InvalidWebhookSignature` | Stripe signature fail (henüz signup yok) |
| `invalid_api_key` | 401 | `InvalidAPIKey` | Eksik/geçersiz/revoked key |
| `forbidden` | 403 | `ForbiddenError` | Yetkili ama izinsiz (henüz kullanılmıyor) |
| `not_found` | 404 | `NotFoundError` | Resource yok |
| `conflict` | 409 | `ConflictError` | State çakışması |
| `rate_limit_exceeded` | 429 | `RateLimitExceeded` | Tier limiti aşıldı (response'da `Retry-After` + `X-RateLimit-*` header'lar) |
| `internal_error` | 500 | `BorsaDataError` (catch-all) | Beklenmeyen exception |
| `upstream_error` | 502 | `UpstreamError`, `AIUpstreamError` | AI provider veya KAP scraper hata |
| `ai_parse_error` | 502 | `AIParseError` | AI response JSON parse fail |
| `service_unavailable` | 503 | `ServiceUnavailableError` | Planlı downtime |
| `missing_api_key` | 503 | `MissingAPIKeyError` | AI provider key configured değil |

---

## Pagination

Tüm list endpoint'leri offset-based:

```
?limit=50&offset=0
```

- `limit`: 1-200 (default 50)
- `offset`: 0-100,000 (cap büyük table scan DoS önler)
- `pagination.next` URL filter param'larını korur

Response:

```json
"pagination": {
  "total": 247,
  "limit": 50,
  "offset": 0,
  "next": "/v1/kap/notifications?ticker=AKBNK&limit=50&offset=50"
}
```

`offset + limit >= total` ise `next` null döner.

---

## Datetime, Number Format

- Datetime: ISO 8601 UTC, timezone-aware (`2026-05-10T14:23:00Z` veya `+00:00`)
- Naive datetime query param → 422 → handler 400 envelope'a çevirir
- Sayılar JSON number olarak (string değil), sentiment 2 decimal, para 2 decimal
- `null` explicit, eksik field değil

---

## Rate Limit Header'ları

Her successful response'da:

```
X-RateLimit-Limit: 60
X-RateLimit-Remaining: 47
X-RateLimit-Reset: 1747531200
```

429 response'unda ayrıca:

```
Retry-After: 23
```

Tier limitleri için bkz. [`architecture.md` § Auth + Rate Limit](architecture.md#auth--rate-limit-detayı).

---

# Endpoint'ler

## GET /v1/health

**Public** (auth gerekmez). Postgres + Redis health probe.

```bash
curl http://localhost:8000/v1/health
```

```json
{
  "status": "ok",
  "version": "0.3.0",
  "environment": "development",
  "dependencies": {
    "postgres": { "status": "ok", "detail": null },
    "redis":    { "status": "ok", "detail": null }
  }
}
```

`status`:
- `"ok"` — her iki bağımlılık çalışıyor
- `"degraded"` — en az biri down (response yine 200 döner; uptime monitor `status` field'ına bakmalı)

`dependencies[*].status` `"down"` olduğunda `detail` exception class name'ini içerir (örn. `"ConnectionRefusedError"`).

---

## GET /v1/companies

BIST şirket listesi.

Query params:

| Param | Tip | Default | Açıklama |
|---|---|---|---|
| `sector` | string | - | Tam eşleşme (örn. `Bankacılık`) |
| `search` | string | - | Ticker veya name üzerinde ILIKE (min 2 char). Wildcard otomatik escape edilir. |
| `limit` | int | 50 | 1-200 |
| `offset` | int | 0 | 0-100,000 |

```bash
curl -H "Authorization: Bearer bdt_live_xxx" \
  "http://localhost:8000/v1/companies?sector=Bankacılık&limit=10"
```

```json
{
  "data": [
    {
      "ticker": "AKBNK",
      "name": "AKBANK T.A.Ş.",
      "sector": "Bankacılık",
      "market": "BIST 30"
    }
  ],
  "pagination": {
    "total": 14,
    "limit": 10,
    "offset": 0,
    "next": "/v1/companies?sector=Bankac%C4%B1l%C4%B1k&limit=10&offset=10"
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

---

## GET /v1/companies/{ticker}

Tek şirket profili.

Path param: `ticker` — 2-10 karakter, `^[A-Z0-9]+$`. Lowercase girilse otomatik upper'a normalize edilir.

```bash
curl -H "Authorization: Bearer bdt_live_xxx" \
  http://localhost:8000/v1/companies/AKBNK
```

```json
{
  "data": {
    "ticker": "AKBNK",
    "name": "AKBANK T.A.Ş.",
    "sector": "Bankacılık",
    "market": "BIST 30"
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

Ticker yoksa: `404 not_found`.

---

## GET /v1/kap/notifications

KAP bildirim listesi.

Query params:

| Param | Tip | Açıklama |
|---|---|---|
| `ticker` | string | 2-10 char, `^[A-Z0-9]+$`, otomatik upper |
| `from` | datetime | ISO 8601 timezone-aware; **inclusive** |
| `to` | datetime | ISO 8601 timezone-aware; **exclusive** (yarı açık aralık) |
| `enrichment_status` | string | `pending` \| `processing` \| `done` \| `failed` |
| `limit` | int | 1-200, default 50 |
| `offset` | int | 0-100,000, default 0 |

```bash
curl -H "Authorization: Bearer bdt_live_xxx" \
  "http://localhost:8000/v1/kap/notifications?ticker=AKBNK&from=2026-05-01T00:00:00Z&limit=10"
```

```json
{
  "data": [
    {
      "id": 12345,
      "kap_id": "1234567",
      "ticker": "AKBNK",
      "subject": "Olağan Genel Kurul Toplantısı Sonucu",
      "published_at": "2026-05-10T14:23:00Z",
      "enrichment_status": "done",
      "source_url": "https://www.kap.org.tr/tr/Bildirim/1234567"
    }
  ],
  "pagination": {
    "total": 247,
    "limit": 10,
    "offset": 0,
    "next": "/v1/kap/notifications?ticker=AKBNK&from=2026-05-01T00%3A00%3A00%2B00%3A00&limit=10&offset=10"
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

Naive datetime (`?from=2026-05-01T00:00:00`) gönderirsen 400 `invalid_request`. `from >= to` da 400.

`raw_html` ve `content` list response'unda **döndürülmez** (sadece detail endpoint'inde, ve `raw_html` orada da yok).

---

## GET /v1/kap/notifications/latest

Demo/dashboard widget için son bildirimler. Non-paginated, max 50 satır.

Query params:

| Param | Tip | Default | Açıklama |
|---|---|---|---|
| `limit` | int | 10 | 1-50 |
| `ticker` | string | - | Opsiyonel ticker filter |
| `category` | string | - | Stable category enum filter |
| `include_pending` | bool | false | Varsayılan sadece `done` enrichment döner |

```bash
curl -H "Authorization: Bearer bdt_live_xxx" \
  "http://localhost:8000/v1/kap/notifications/latest?limit=10"
```

`category` değerleri: `announcement`, `dividend`, `agm_egm`, `management_change`, `capital_increase`, `financial_report`, `material_event`, `share_buyback`, `related_party`, `regulatory`, `other`.

---

## GET /v1/kap/notifications/{notification_id}

Tek bildirim + enrichment.

Path param: `notification_id` — positive integer.

```bash
curl -H "Authorization: Bearer bdt_live_xxx" \
  http://localhost:8000/v1/kap/notifications/12345
```

```json
{
  "data": {
    "id": 12345,
    "kap_id": "1234567",
    "ticker": "AKBNK",
    "subject": "Olağan Genel Kurul Toplantısı Sonucu",
    "content": "Şirketimizin olağan genel kurulu...",
    "pdf_urls": ["https://kap.org.tr/.../genel_kurul.pdf"],
    "published_at": "2026-05-10T14:23:00Z",
    "fetched_at": "2026-05-10T14:23:42Z",
    "enrichment_status": "done",
    "source_url": "https://www.kap.org.tr/tr/Bildirim/1234567",
    "enrichment": {
      "notification_id": 12345,
      "summary_tr": "Akbank'ın olağan genel kurulu...",
      "summary_en": "Akbank held its AGM...",
      "sentiment_score": 0.65,
      "category": "management_change",
      "importance": "medium"
    }
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

`enrichment` null olabilir (status `pending`/`processing`/`failed` ise).

`enrichment.ai_model`, `enrichment.ai_cost_usd`, `enrichment.prompt_version` ve `enrichment.processed_at` API'de **expose edilmez** (internal observability field'ları, DB'de tutuluyor ama public schema dışı). Bu liste `KapEnrichmentResponseSchema`'da kayıt altında.

Yok: `404 not_found`.

---

## AI Endpoint Üçlüsü — 4-State Semantik

`GET /v1/kap/notifications/{id}/summary`, `/sentiment`, `/classify` aynı durum makinasını paylaşır:

| DB durumu | enrichment row | HTTP status | Response body |
|---|---|---|---|
| `done` | var | **200 OK** | enrichment payload (TR/EN summary, sentiment, vb.) |
| `pending` veya `processing` | yok | **202 Accepted** | `EnrichmentPendingResponseSchema` |
| `failed` | yok | **502 Bad Gateway** | `error.code = "upstream_error"` |
| notification_id yok | — | **404 Not Found** | `error.code = "not_found"` |

202 response header:

```http
Retry-After: 30
```

202 response gövdesi:

```json
{
  "data": {
    "notification_id": 12345,
    "status": "processing",
    "message": "Notification enrichment is not ready yet.",
    "retry_after_seconds": 30
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

`status` `"pending"` veya `"processing"` — kullanıcı bunları aynı şekilde "henüz hazır değil, sonra dene" olarak yorumlamalı.

---

## GET /v1/kap/notifications/{notification_id}/summary

```bash
curl -H "Authorization: Bearer bdt_live_xxx" \
  http://localhost:8000/v1/kap/notifications/12345/summary
```

200 response:

```json
{
  "data": {
    "notification_id": 12345,
    "summary_tr": "Akbank'ın olağan genel kurulu 10 Mayıs'ta yapıldı; 2025 yılı için 4.20 TL nakit temettü kararı alındı.",
    "summary_en": "Akbank held its AGM on May 10, deciding on a 4.20 TL cash dividend for FY2025.",
    "processed_at": "2026-05-10T14:25:11Z"
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

`ai_model` API'de expose edilmez (PR #13'te public response'tan kaldırıldı, internal observability field'ı).

---

## GET /v1/kap/notifications/{notification_id}/sentiment

200 response:

```json
{
  "data": {
    "notification_id": 12345,
    "sentiment_score": 0.65,
    "processed_at": "2026-05-10T14:25:11Z"
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

`sentiment_score`: `-1.0` (çok negatif) ile `+1.0` (çok pozitif) arası float, 2 decimal. Bu değer bildirimin metinsel tonunu ifade eder; hisse fiyat beklentisi veya yatırım tavsiyesi değildir.

---

## GET /v1/kap/notifications/{notification_id}/classify

200 response:

```json
{
  "data": {
    "notification_id": 12345,
    "category": "management_change",
    "importance": "medium",
    "processed_at": "2026-05-10T14:25:11Z"
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

`importance`: `"low"` | `"medium"` | `"high"`. İş akışı açısından öncelik tahminidir, fiyat etkisi değildir.

`category` stable enum'dur: `announcement`, `dividend`, `agm_egm`, `management_change`, `capital_increase`, `financial_report`, `material_event`, `share_buyback`, `related_party`, `regulatory`, `other`.

---

## GET /internal/status

Internal operational endpoint. Normal API key kabul etmez.

Auth:

```http
Authorization: Bearer <INTERNAL_ADMIN_TOKEN>
```

`INTERNAL_ADMIN_TOKEN` env'de set değilse endpoint 404 döner. Yanlış veya eksik token 401 döner.

```json
{
  "data": {
    "last_scrape_at": "2026-05-19T14:23:42Z",
    "notifications_today": 317,
    "enrichment_status_counts": {
      "pending": 12,
      "processing": 3,
      "done": 8421,
      "failed": 1
    },
    "dependencies": {
      "postgres": "ok",
      "redis": "ok"
    },
    "ai_config": {
      "anthropic_key_present": true,
      "openai_key_present": false,
      "primary_model": "claude-haiku-4-5-20251001"
    }
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

---

## GET /v1/usage

Authenticated kullanıcının UTC gün başlangıcından itibaren kullanım özeti.

```bash
curl -H "Authorization: Bearer bdt_live_xxx" \
  http://localhost:8000/v1/usage
```

```json
{
  "data": {
    "period": "today_utc",
    "period_start": "2026-05-18T00:00:00+00:00",
    "period_end":   "2026-05-19T00:00:00+00:00",
    "requests": 142,
    "tokens": 0,
    "by_endpoint": [
      {
        "endpoint": "/v1/kap/notifications",
        "requests": 89,
        "tokens": 0
      },
      {
        "endpoint": "/v1/kap/notifications/{notification_id}/summary",
        "requests": 53,
        "tokens": 0
      }
    ]
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

Önemli:

- `period_start`/`period_end` UTC midnight'lar; aralık half-open ([start, end))
- `requests` UsageTrackingMiddleware tarafından her authenticated istek sonrası yazılır
- **`/v1/usage`'in kendi çağrısı bu cevapta sayılmaz** çünkü kayıt response döndükten sonra yazılıyor

Tokens davranışı (Sprint 1 sonu):

- `tokens_consumed` opsiyonel bir field. Route handler `request.state.tokens_consumed`'a `int` basarsa middleware bunu okur ve DB'ye yazar
- Şu anki Sprint 1 endpoint'lerinden **hiçbiri bu field'ı basmıyor.** AI read endpoint'leri DB'deki stored result'ı okur, runtime AI çağrısı yapmaz → token tüketmez
- Dolayısıyla pratikte `/v1/usage` cevabında `tokens` ve `by_endpoint[*].tokens` her zaman `0`
- Mekanizma ileride live AI çağrısı yapan endpoint eklendiğinde (örn. on-demand re-enrich) kullanılmak üzere yerinde duruyor. O zaman bu döküman güncellenecek.

---

## Stripe / Billing

Henüz yok. Sprint 3 hedefi. Webhook endpoint açıldığında bu dosya `POST /v1/webhooks/stripe` bölümü ile güncellenecek.

## WebSocket

Henüz yok. Sprint 3 hedefi.

## Bilanço Analizi

Henüz yok. Sprint 3 hedefi (`/v1/companies/{ticker}/financials/latest`, `POST /v1/financials/analyze`).
