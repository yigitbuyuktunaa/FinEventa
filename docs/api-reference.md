# API Reference

> Current self-hosted API contracts. Covers /v1/filings (multi-source),
> /v1/kap/notifications (backward compat), auth, pagination, error format,
> historical context, extraction, and usage.
> URL base: local `http://localhost:8000`, prod `https://api.finevent.io` (not yet live).

---

## Auth

All endpoints except `GET /v1/health` require an API key:

```
Authorization: Bearer fev_live_<rest>
```

Key absent or invalid: `401 invalid_api_key`. Revoked keys return the same response.

For self-hosted installs, create bootstrap keys with
`python -m app.cli create-key`. Direct DB seeding is only an administrative
fallback for operators.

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

`pagination` appears only on list endpoints. Detail endpoints exclude it via
`response_model_exclude={"pagination"}`.

`disclaimer` is a fixed string on every response.

### Error

```json
{
  "error": {
    "code": "not_found",
    "message": "Filing 999999 not found.",
    "details": null
  }
}
```

`details` is populated on request validation errors (e.g. field path `query.limit`).

---

## Standard Error Codes

| Code | HTTP | Meaning |
|---|---|---|
| `invalid_request` | 400 | Missing or invalid query param |
| `invalid_api_key` | 401 | Missing, invalid, or revoked API key |
| `forbidden` | 403 | Authenticated but unauthorized (not yet used) |
| `not_found` | 404 | Resource does not exist |
| `conflict` | 409 | State conflict |
| `rate_limit_exceeded` | 429 | Tier limit exceeded. Response includes `Retry-After` + `X-RateLimit-*` headers |
| `internal_error` | 500 | Unexpected server-side exception |
| `upstream_error` | 502 | AI provider or scraper failure |
| `ai_parse_error` | 502 | AI response failed structured JSON validation |
| `service_unavailable` | 503 | Planned downtime |
| `missing_api_key` | 503 | AI provider key not configured |

---

## Pagination

All list endpoints use offset-based pagination:

```
?limit=50&offset=0
```

- `limit`: 1-200 (default 50). `/v1/filings/latest` and `/v1/kap/notifications/latest`
  cap at 50 and are non-paginated.
- `offset`: 0-100,000 (cap prevents large table scans)
- `pagination.next` preserves all current filter params

```json
"pagination": {
  "total": 247,
  "limit": 50,
  "offset": 0,
  "next": "/v1/filings?source=kap&limit=50&offset=50"
}
```

`next` is `null` when `offset + limit >= total`.

---

## Datetime and Number Format

- Datetime: ISO 8601 UTC, timezone-aware (`2026-05-10T14:23:00Z`)
- Naive datetime in a query param returns `400 invalid_request`
- Numbers as JSON `number` type (not string); sentiment to 2 decimal, money to 2 decimal
- Explicit `null`, not an absent field

---

## Rate Limit Headers

On every successful response:

```
X-RateLimit-Limit: 60
X-RateLimit-Remaining: 47
X-RateLimit-Reset: 1747531200
```

On a 429 response:

```
Retry-After: 23
```

Tier limits: see [`docs/architecture.md` -- Auth and Rate Limit](architecture.md#auth-and-rate-limit).

---

# Endpoints

## GET /v1/filings

List filings across all sources with optional filters.

**Auth:** API key required.

Query params:

| Param | Type | Description |
|---|---|---|
| `source` | string | `kap` \| `sec_edgar` \| `tcmb_evds` |
| `ticker` | string | 2-10 chars, `^[A-Z0-9]+$`, auto-uppercased |
| `filing_type` | string | Source-specific: `8-K`, `macro_indicator`, etc. |
| `category` | string | One of 9 category values (see taxonomy below) |
| `from` | datetime | ISO 8601 timezone-aware, inclusive |
| `to` | datetime | ISO 8601 timezone-aware, exclusive (half-open range) |
| `enrichment_status` | string | `pending` \| `processing` \| `done` \| `failed` |
| `limit` | int | 1-200, default 50 |
| `offset` | int | 0-100,000, default 0 |

`category` filter performs an INNER JOIN on `kap_enrichments` -- only
AI-processed filings with that category are returned.

```bash
curl -H "Authorization: Bearer fev_live_xxx" \
  "http://localhost:8000/v1/filings?source=kap&ticker=AKBNK&limit=10"
```

```json
{
  "data": [
    {
      "id": 12345,
      "kap_id": "1234567",
      "source": "kap",
      "filing_type": null,
      "external_id": "1234567",
      "ticker": "AKBNK",
      "subject": "Olagan Genel Kurul Toplantisi Sonucu",
      "published_at": "2026-05-10T14:23:00Z",
      "enrichment_status": "done",
      "source_url": "https://www.kap.org.tr/tr/Bildirim/1234567"
    }
  ],
  "pagination": { "total": 89, "limit": 10, "offset": 0, "next": "..." },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

`from >= to` returns `400 invalid_request`. Unrecognized `source`, `category`,
or `enrichment_status` returns `400 invalid_request`.

---

## GET /v1/filings/latest

Returns the newest filings (all sources by default). Non-paginated, capped at 50 rows.
By default returns only AI-enriched filings (`include_pending=false`).

**Auth:** API key required.

Query params:

| Param | Type | Default | Description |
|---|---|---|---|
| `limit` | int | 10 | 1-50 |
| `source` | string | -- | Filter by source |
| `ticker` | string | -- | Filter by ticker |
| `filing_type` | string | -- | Filter by filing type |
| `category` | string | -- | Filter by category |
| `include_pending` | bool | false | Include filings without AI enrichment |

```bash
curl -H "Authorization: Bearer fev_live_xxx" \
  "http://localhost:8000/v1/filings/latest?source=tcmb_evds&limit=5"
```

Response shape is `FilingDetailResponseSchema` (same as `GET /v1/filings/{id}`).

---

## GET /v1/filings/{filing_id}

Fetch a single filing with its enrichment record.

**Auth:** API key required.

Path param: `filing_id` -- positive integer.

```bash
curl -H "Authorization: Bearer fev_live_xxx" \
  http://localhost:8000/v1/filings/12345
```

```json
{
  "data": {
    "id": 12345,
    "kap_id": "1234567",
    "source": "kap",
    "filing_type": null,
    "external_id": "1234567",
    "ticker": "AKBNK",
    "subject": "Olagan Genel Kurul Toplantisi Sonucu",
    "content": "Sirketimizin olagan genel kurulu...",
    "pdf_urls": ["https://kap.org.tr/.../genel_kurul.pdf"],
    "published_at": "2026-05-10T14:23:00Z",
    "fetched_at": "2026-05-10T14:23:42Z",
    "enrichment_status": "done",
    "source_url": "https://www.kap.org.tr/tr/Bildirim/1234567",
    "enrichment": {
      "notification_id": 12345,
      "summary_tr": "Akbank'in olagan genel kurulu...",
      "summary_en": "Akbank held its AGM...",
      "sentiment_score": 0.65,
      "category": "corporate_action",
      "event_subtype": "agm_egm",
      "importance": "medium"
    }
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

`enrichment` is `null` when status is `pending`, `processing`, or `failed`.

`raw_html` is never included in any response. `ai_model`, `ai_cost_usd`, and
`prompt_version` are internal observability fields stored in DB but excluded from
the public schema.

`source_url` is computed per-source:
- `kap`: KAP bildirim detail page URL
- `sec_edgar`: EDGAR archive index URL derived from accession number
- `tcmb_evds`: empty string (no stable public URL pattern)

Not found: `404 not_found`.

---

## FilingResponseSchema

Shape returned by `GET /v1/filings` (list):

| Field | Type | Notes |
|---|---|---|
| `id` | int | Internal DB primary key |
| `kap_id` | string \| null | KAP bildirim ID; null for non-KAP rows |
| `source` | string | `kap` \| `sec_edgar` \| `tcmb_evds` |
| `filing_type` | string \| null | Source-specific: `8-K`, `macro_indicator`, etc. |
| `external_id` | string | Dedup key within source |
| `ticker` | string \| null | Ticker symbol |
| `subject` | string \| null | Filing title or description |
| `published_at` | datetime | ISO 8601 UTC |
| `enrichment_status` | string | `pending` \| `processing` \| `done` \| `failed` |
| `source_url` | string | Computed public URL for the filing; empty string if unavailable |

---

## FilingDetailResponseSchema

Shape returned by `GET /v1/filings/{id}` and `GET /v1/filings/latest`. Extends
`FilingResponseSchema` with:

| Field | Type | Notes |
|---|---|---|
| `content` | string \| null | Parsed text content of the filing |
| `pdf_urls` | list[string] | Attached PDF URLs (KAP only; empty for other sources) |
| `fetched_at` | datetime | When the adapter fetched this filing |
| `enrichment` | object \| null | AI enrichment record (null if not yet processed) |

Enrichment object fields:

| Field | Type | Notes |
|---|---|---|
| `notification_id` | int | Foreign key to filing |
| `summary_tr` | string \| null | Turkish AI summary |
| `summary_en` | string \| null | English AI summary |
| `sentiment_score` | float \| null | -1.0 (negative) to +1.0 (positive). Model-assigned textual tone, not a human-labeled truth set and not a price forecast. |
| `category` | string \| null | One of 9 KapCategory values |
| `event_subtype` | string \| null | One of 18 EventSubtype values; null when not applicable |
| `importance` | string \| null | `low` \| `medium` \| `high`. Workflow priority estimate, not price impact. |

---

## GET /v1/filings/{filing_id}/summary
## GET /v1/filings/{filing_id}/sentiment
## GET /v1/filings/{filing_id}/classify

These three endpoints expose stored AI enrichment results via the 4-state
semantics (same as their `/v1/kap/notifications/{id}/*` counterparts):

| DB status | HTTP | Response |
|---|---|---|
| `done` | 200 | Enrichment payload |
| `pending` or `processing` | 202 | `EnrichmentPendingResponseSchema` + `Retry-After: 30` header |
| `failed` | 502 | `error.code = "upstream_error"` |
| (id not found) | 404 | `error.code = "not_found"` |

202 response body:

```json
{
  "data": {
    "notification_id": 12345,
    "status": "processing",
    "message": "Notification enrichment is not ready yet.",
    "retry_after_seconds": 30
  },
  "disclaimer": "..."
}
```

---

## Category Taxonomy v2 (9 values)

Used in the `category` field on enrichment objects and as a filter on list endpoints.

| Value | Meaning |
|---|---|
| `announcement` | Generic corporate disclosure |
| `dividend` | Cash or stock dividend |
| `corporate_action` | AGM, EGM, buyback, capital increase, management change |
| `financial_report` | Quarterly/annual results, financial statements |
| `material_event` | Unexpected material event (includes bankruptcy) |
| `regulatory` | SPK/SEC penalty, regulatory action, regulation_fd |
| `merger_acquisition` | M&A announcement, tender offer, acquisition |
| `macro_data` | Country-level economic data (TCMB EVDS) |
| `other` | Uncategorizable |

Note: Sprint 2 used 11 category values. Migration 005 consolidated
`agm_egm`, `share_buyback`, `capital_increase`, `management_change`, and
`related_party` into `corporate_action`. The removed granularity is preserved in
`event_subtype`.

---

## EventSubtype Taxonomy (18 values)

Fine-grain classification nested under `category`. `null` when not applicable.

Corporate action subtypes:
`agm_egm`, `share_buyback`, `capital_increase`, `management_change`,
`related_party_transaction`, `executive_departure`

Material / regulatory subtypes:
`bankruptcy`, `litigation`, `regulation_fd`, `spk_penalty`

M&A subtypes:
`merger_announcement`, `tender_offer`

Macro subtypes:
`inflation_release`, `policy_rate_decision`, `fx_reserves`, `usd_try_rate`,
`employment_report`, `production_index`

AI responses returning values outside this set cause a `AIParseError` and a
worker retry rather than silently persisting unknown data.

---

## GET /v1/filings/{filing_id}/historical-context

Returns the historical reaction distribution for past filings of the same type
as the requested filing. This is a BASE RATE over sampled past events, NOT a
prediction or investment advice. The `disclaimer` field is always present.

Reaction data is computed only for `source="sec_edgar"` filings. KAP and TCMB EVDS
filings return `sample_size=0` with a clear `reason` (still HTTP 200).

**Cohort basis selection:** event_subtype (when set) takes priority over category.

**Path param:** `filing_id` -- positive integer.

**Successful response (full stats):**

```json
{
  "data": {
    "filing_id": 42,
    "window": "0_1",
    "cohort": {
      "basis": "event_subtype",
      "value": "agm_egm",
      "source": "sec_edgar",
      "ticker": "AAPL"
    },
    "sample_size": 87,
    "stats": {
      "mean": 0.0023,
      "stddev": 0.0181,
      "median": 0.0008,
      "p10": -0.0142,
      "p25": -0.0061,
      "p75": 0.0089,
      "p90": 0.0201,
      "share_positive": 0.54,
      "share_negative": 0.40
    },
    "ticker_cut": {
      "mean": 0.0031,
      "stddev": 0.0094,
      "median": 0.0019,
      "p10": -0.0055,
      "p25": -0.0011,
      "p75": 0.0072,
      "p90": 0.0140,
      "share_positive": 0.58,
      "share_negative": 0.37
    },
    "low_confidence": false,
    "reason": null,
    "disclaimer": "Historical base rate over the sampled past filings; not a prediction. Past reactions do not imply future ones."
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

All abnormal return values are decimals: `0.0023` means +0.23 percent.

Stats are shown only when `sample_size >= 20`. For smaller cohorts, `sample_size`
is still returned, but `stats` and `ticker_cut` are `null`,
`low_confidence=true`, and `reason` explains the low sample size. This avoids
presenting tiny samples as a reliable distribution.

`ticker_cut` is `null` when the broad cohort is below the reliability threshold
or when the specific ticker has no computed reactions in a reliable cohort.

**Insufficient-data response (200, not an error):**

Returned when reactions cannot be shown: non-SEC source, no enrichment yet,
empty cohort, or a cohort below the reliability threshold.

```json
{
  "data": {
    "filing_id": 17,
    "window": "0_1",
    "cohort": null,
    "sample_size": 0,
    "stats": null,
    "ticker_cut": null,
    "low_confidence": true,
    "reason": "filing has no category/event_subtype yet (enrichment pending or unavailable)",
    "disclaimer": "Historical base rate over the sampled past filings; not a prediction. Past reactions do not imply future ones."
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

Possible `reason` values:
- `"filing has no category/event_subtype yet (enrichment pending or unavailable)"` -- enrichment not done
- `"no historical reaction data for this source yet (reactions are computed for SEC filings)"` -- non-SEC source
- `"not enough historical filings of this type yet"` -- SEC but cohort is empty
- `"cohort sample size below reliability threshold"` -- SEC cohort exists, but `sample_size < 20`

**Error responses:**

| Status | Condition |
|---|---|
| 404 | `filing_id` does not exist |
| 401 | Missing or invalid API key |
| 429 | Rate limit exceeded |

---

## GET /v1/filings/{filing_id}/extraction

Returns AI-extracted typed facts for a single filing. Each extracted field is
paired with a verbatim evidence snippet from the original filing text so the
caller can verify the extraction against the source document.

The extraction is produced by an AI model. It must be verified before use and
is NOT investment advice. The `disclaimer` field is always present.

Non-extractable filing types (general announcements, etc.) return
`status="not_applicable"` rather than an error. Filings whose extraction worker
has not yet run return `status="pending"`. Both are HTTP 200.

**Path param:** `filing_id` -- positive integer.

**Four status states:**

| status | Meaning |
|---|---|
| `computed` | `fields`, `evidence`, and `confidence` are populated. |
| `pending` | Extraction worker has not run for this filing yet. |
| `not_applicable` | This filing type does not yield structured facts. |
| `unavailable` | Extraction was attempted but failed; `reason` explains why. |

**Successful response (computed dividend):**

```json
{
  "data": {
    "filing_id": 42,
    "status": "computed",
    "extraction_type": "dividend",
    "fields": {
      "amount_per_share": 0.25,
      "currency": "USD",
      "dividend_kind": "cash",
      "ex_date": "2025-04-15",
      "payment_date": "2025-05-01",
      "gross_or_net": "gross"
    },
    "evidence": {
      "amount_per_share": "a cash dividend of $0.25 per share",
      "ex_date": "ex-dividend date of April 15, 2025",
      "payment_date": "payable on May 1, 2025"
    },
    "confidence": 0.94,
    "schema_version": "v1",
    "reason": null,
    "disclaimer": "Facts extracted by an AI model from the filing text; verify against the source. Not investment advice."
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

**Non-computed response (pending example):**

```json
{
  "data": {
    "filing_id": 17,
    "status": "pending",
    "extraction_type": null,
    "fields": null,
    "evidence": null,
    "confidence": null,
    "schema_version": null,
    "reason": "extraction has not run for this filing yet",
    "disclaimer": "Facts extracted by an AI model from the filing text; verify against the source. Not investment advice."
  },
  "disclaimer": "Bu API yatirim tavsiyesi degildir."
}
```

Possible `reason` values:
- `"extraction has not run for this filing yet"` -- status pending
- `"this filing type does not yield structured facts"` -- status not_applicable
- `"extraction was attempted but no structured data could be produced"` -- status unavailable (generic)
- any string set by the worker -- status unavailable (specific, e.g. AI parse failure message)

**Error responses:**

| Status | Condition |
|---|---|
| 404 | `filing_id` does not exist |
| 401 | Missing or invalid API key |
| 429 | Rate limit exceeded |

---

## Backward Compatibility: /v1/kap/notifications

The `/v1/kap/notifications/*` namespace is preserved from Sprint 1/2 and returns
only `source="kap"` rows. It will not return SEC EDGAR or TCMB EVDS data
even if those sources are enabled.

Use `/v1/filings` for multi-source queries. The KAP namespace is kept for
existing integrations and will not be removed before a major version bump.

### GET /v1/kap/notifications

Same query params as `/v1/filings` except `source` is fixed to `kap` and
`filing_type` is not accepted. Returns `KapNotificationResponseSchema`.

### GET /v1/kap/notifications/latest

Same as `/v1/filings/latest?source=kap` but returns `KapNotificationDetailResponseSchema`.

### GET /v1/kap/notifications/{notification_id}

Same as `/v1/filings/{filing_id}` but returns 404 for non-KAP rows to avoid
leaking source details through the KAP namespace.

---

## GET /v1/health

**Public.** Postgres + Redis health probe.

```bash
curl http://localhost:8000/v1/health
```

```json
{
  "status": "ok",
  "version": "0.5.0",
  "environment": "development",
  "dependencies": {
    "postgres": { "status": "ok", "detail": null },
    "redis":    { "status": "ok", "detail": null }
  }
}
```

`status` is `"ok"` when both dependencies are healthy, `"degraded"` otherwise.
The response is always HTTP 200; uptime monitors should inspect the `status` field.

---

## GET /v1/companies

BIST company list.

Query params: `sector`, `search` (ILIKE on ticker or name, min 2 chars),
`limit` (1-200, default 50), `offset` (0-100,000).

```bash
curl -H "Authorization: Bearer fev_live_xxx" \
  "http://localhost:8000/v1/companies?sector=Bankacilik&limit=10"
```

---

## GET /v1/companies/{ticker}

Single company profile. Ticker is auto-uppercased. Returns `404 not_found` for
unknown tickers.

---

## GET /internal/status

Internal operational snapshot. Requires `INTERNAL_ADMIN_TOKEN` bearer token,
not a regular API key.

When `INTERNAL_ADMIN_TOKEN` is unset the endpoint returns `404` (existence
not disclosed). Wrong token returns `401`.

```bash
curl -H "Authorization: Bearer $INTERNAL_ADMIN_TOKEN" \
  http://localhost:8000/internal/status
```

```json
{
  "data": {
    "last_scrape_at": "2026-05-27T14:23:42Z",
    "notifications_today": 317,
    "enrichment_status_counts": {
      "pending": 12,
      "processing": 3,
      "done": 8421,
      "failed": 1
    },
    "dependencies": { "postgres": "ok", "redis": "ok" },
    "ai_config": {
      "anthropic_key_present": true,
      "openai_key_present": false,
      "primary_model": "claude-haiku-4-5-20251001"
    }
  },
  "disclaimer": "..."
}
```

---

## GET /v1/usage

Authenticated caller's usage summary for the current UTC day.

```bash
curl -H "Authorization: Bearer fev_live_xxx" \
  http://localhost:8000/v1/usage
```

```json
{
  "data": {
    "period": "today_utc",
    "period_start": "2026-05-27T00:00:00+00:00",
    "period_end":   "2026-05-28T00:00:00+00:00",
    "requests": 142,
    "tokens": 0,
    "by_endpoint": [
      { "endpoint": "/v1/filings", "requests": 89, "tokens": 0 },
      { "endpoint": "/v1/filings/{filing_id}/summary", "requests": 53, "tokens": 0 }
    ]
  },
  "disclaimer": "..."
}
```

`tokens` is currently `0` for stored enrichment endpoints because they do not
make live AI calls on read. The field is reserved for future on-demand
re-enrichment endpoints and hosted usage accounting.
The `/v1/usage` call itself is not counted in the response.

---

## AI Endpoint Pair: /v1/kap/notifications/{id}/summary

```bash
curl -H "Authorization: Bearer fev_live_xxx" \
  http://localhost:8000/v1/kap/notifications/12345/summary
```

200 response:

```json
{
  "data": {
    "notification_id": 12345,
    "summary_tr": "Akbank'in olagan genel kurulu 10 Mayis'ta yapildi.",
    "summary_en": "Akbank held its AGM on May 10.",
    "processed_at": "2026-05-10T14:25:11Z"
  },
  "disclaimer": "..."
}
```

`ai_model` is not exposed in the public response. It is stored internally for
cost tracking.

## /v1/kap/notifications/{id}/sentiment

200 response includes `sentiment_score` (float, -1.0 to +1.0) and `processed_at`.
Score reflects model-assigned textual tone, not a human-labeled ground truth and
not a stock-price forecast.

## /v1/kap/notifications/{id}/classify

200 response includes `category`, `importance` (`low`|`medium`|`high`), and
`processed_at`. `importance` is a workflow priority estimate, not expected price impact.

All three endpoints share the 4-state semantics described above.
