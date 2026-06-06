# fineventa-sdk

Official Python SDK for FinEventa -- a typed sync and async client for your
self-hosted financial event API (KAP, SEC EDGAR, TCMB).

## Install

```bash
pip install fineventa-sdk
```

From a clone of the monorepo:

```bash
pip install -e sdk
```

Requires Python 3.12 or newer.

## Get an API key

The SDK talks to your own running FinEventa instance. Create a key with the
API's bootstrap CLI:

```bash
docker compose exec api python -m app.cli create-key --tier pro
```

Copy the printed `bdt_live_...` key (shown once) and pass it to the client.

## Quickstart (sync)

```python
from fineventa import FineventaClient

client = FineventaClient(api_url="http://localhost:8000", api_key="bdt_live_...")

# List filings with filters (offset pagination)
page = client.filings.list(source="sec_edgar", ticker="AAPL", limit=20)
for f in page.items:
    print(f.ticker, f.subject, f.published_at)
print("total:", page.pagination.total)

# Most recent filings (full detail, no pagination)
latest = client.filings.latest(limit=10)

# Single filing with AI enrichment
detail = client.filings.get(page.items[0].id)
if detail.enrichment:
    print(detail.enrichment.summary_en, detail.enrichment.sentiment_score)

client.close()
# or: with FineventaClient(api_key="...") as client: ...
```

## Quickstart (async)

```python
import asyncio
from fineventa import AsyncFineventaClient

async def main() -> None:
    async with AsyncFineventaClient(api_url="http://localhost:8000", api_key="bdt_live_...") as client:
        page = await client.filings.list(source="tcmb_evds", limit=5)
        for f in page.items:
            print(f.source, f.subject, f.published_at)
        detail = await client.filings.get(page.items[0].id)
        print(detail.enrichment.summary_tr if detail.enrichment else "not enriched")

asyncio.run(main())
```

## API reference

Both `FineventaClient` and `AsyncFineventaClient` expose the same surface
(async methods are awaitable).

### `client.filings.list(...) -> FilingsPage`

| Param | Type | Notes |
|---|---|---|
| `source` | str | kap, sec_edgar, tcmb_evds, tuik |
| `ticker` | str | uppercased automatically |
| `filing_type` | str | provider-specific |
| `category` | str | announcement, dividend, corporate_action, financial_report, material_event, regulatory, merger_acquisition, macro_data, other |
| `enrichment_status` | str | pending, processing, done, failed |
| `from_` | str \| datetime | maps to the wire param `from` |
| `to` | str \| datetime | |
| `limit` | int | 1-200, default 50 |
| `offset` | int | 0-100000, default 0 |

Returns `FilingsPage` with `.items: list[Filing]` and `.pagination: Pagination`.

### `client.filings.latest(...) -> list[FilingDetail]`

Params: `limit` (1-50, default 10), `source`, `ticker`, `category`,
`include_pending` (bool). Returns the most recent filings with full detail.

### `client.filings.get(filing_id: int) -> FilingDetail`

Single filing by internal ID. Raises `NotFoundError` on 404.

### `client.health() -> Health`

API health probe. No auth required.

## Models

- **`Filing`**: `id`, `kap_id`, `ticker`, `subject`, `published_at`, `enrichment_status`, `source`, `filing_type`, `external_id`, `source_url`
- **`FilingDetail`** (extends `Filing`): `content`, `pdf_urls`, `fetched_at`, `enrichment`
- **`Enrichment`**: `notification_id`, `summary_tr`, `summary_en`, `sentiment_score`, `category`, `event_subtype`, `importance`
- **`Pagination`**: `total`, `limit`, `offset`, `next`
- **`FilingsPage`**: `items`, `pagination`
- **`Health`**: `status` (plus any extra fields the API returns)

Unknown fields from the API are ignored, so the SDK keeps working as the API adds fields.

## Exceptions

All inherit from `FineventaError`:

| Exception | HTTP |
|---|---|
| `AuthError` | 401 |
| `ValidationError` | 400 |
| `NotFoundError` | 404 |
| `RateLimitError` | 429 |
| `ServerError` | 5xx |

Each carries `.message`, `.status_code`, and `.code` (from the API error envelope).
The API key is never included in any exception message or `repr`.

## Streaming

Subscribe to real-time filing events over WebSocket. The server sends
filings as they arrive, plus periodic heartbeats (~30 s) that the SDK
consumes silently.

### Sync streaming

```python
from fineventa import FineventaClient

client = FineventaClient(api_url="http://localhost:8000", api_key="bdt_live_...")

for filing in client.filings.stream(source="kap"):
    print(filing.ticker, filing.subject)
```

### Async streaming

```python
import asyncio
from fineventa import AsyncFineventaClient

async def main() -> None:
    async with AsyncFineventaClient(api_url="http://localhost:8000", api_key="bdt_live_...") as client:
        async for filing in client.filings.stream(source="kap", ticker="AKBNK"):
            print(filing.ticker, filing.subject, filing.published_at)

asyncio.run(main())
```

### `client.filings.stream(...)` parameters

| Param | Type | Default | Notes |
|---|---|---|---|
| `source` | str | None | Filter by source (kap, sec_edgar, ...) |
| `ticker` | str | None | Filter by ticker; uppercased automatically |
| `reconnect` | bool | True | Auto-reconnect on transient connection drops |
| `max_reconnect_delay` | float | 30.0 | Backoff cap in seconds |

### Reconnect behaviour

When `reconnect=True` (the default), the SDK reconnects automatically on
any connection drop that is not an auth failure. Backoff starts at 1 second
and doubles on each attempt up to `max_reconnect_delay`.

An `AuthError` is raised immediately on WebSocket close code 1008 (server
rejected the key). Reconnecting with a bad key will never succeed, so the
SDK does not retry.

### At-least-once delivery

The server guarantees at-least-once delivery per `external_id`. If you need
exact-once semantics, deduplicate on `filing.external_id` in your consumer:

```python
seen: set[str] = set()
for filing in client.filings.stream():
    if filing.external_id in seen:
        continue
    seen.add(filing.external_id)
    process(filing)
```

## Related

- Main project + API: see the repository root README.
- MCP server (use FinEventa from Claude Desktop / Cursor): `mcp-server/`.
