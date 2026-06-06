# FinEventa Roadmap

FinEventa is an open-source, self-hosted, bring-your-own-keys financial event
platform. This roadmap is intentionally honest about what exists, what is being
built, and what is still an idea. It is not a promise of dates.

Status legend: **Shipped** / **In progress** / **Planned** / **Exploration**

---

## Shipped (Sprint 1 to 4)

- Core REST API (FastAPI, async, PostgreSQL, Redis).
- Multi-source ingestion via a pluggable `SourceAdapter`: KAP (BIST), SEC EDGAR
  (8-K), TCMB EVDS (TR macro). TUIK is auth-locked and deferred.
- Bilingual AI enrichment (TR/EN summary, sentiment, category) over a versioned
  prompt system.
- API key auth (bcrypt), tier-based rate limiting, per-request usage tracking.
- MCP server (`fineventa-mcp`): 6 tools + a taxonomy resource for Claude Desktop
  and Cursor.
- Python SDK (`fineventa-sdk`): typed sync and async clients.
- WebSocket streaming (`WS /v1/stream/filings`): Redis pub/sub fan-out, real-time
  filing events.

---

## In progress (Sprint 5)

Theme: make the system tangible and consumable end to end.

- **SDK streaming consumer** (`client.stream()`): an async/sync iterator over the
  WebSocket so consuming the live feed is one line.
- **Telegram bot** (self-hosted recipe): each user runs their own bot with their
  own token; proves the full ingest to delivery pipeline in something you can put
  in your pocket.
- **`recipes/` examples**: Discord webhook push, vector-DB / RAG ingestion, and an
  analysis notebook. Lowers the "what do I do with this" barrier to near zero.
- **AI enrichment eval harness**: a small labelled set plus metrics for summary
  quality and classification accuracy, with prompt regression testing.
- **Deeper AI enrichment**: entity-level synthesis ("what happened to TICKER this
  week across all sources") and structured extraction (dividend amount, buyback
  size, guidance) into typed fields.
- **Event-study enrichment**: when a filing lands, find similar past filings via
  embeddings and report the historical price reaction ("the last N times a company
  announced a buyback, the stock moved +X% on average, std Y%").

---

## Planned

- **Autonomous paper-trading agent** (showcase): an agent subscribes to the
  stream, reasons about each filing, and acts on a paper-trading account
  (free, no real money). A live, watchable demo of the event-driven thesis. Framed
  as an AI-behaviour demo, not investment advice.
- SEC 10-K / 10-Q full-text support (beyond 8-K).
- Cursor pagination for large historical queries.
- Historical backfill scripts (seed months of SEC and TCMB data on first run).
- Public launch: GitHub polish (CI badge, CONTRIBUTING, topics), make the repo
  public, write-up.

---

## Exploration (wild ideas, not committed)

These are the "nobody in the space does this" bets. Each is here to be tried
incrementally in later updates, not promised.

- **Silence signal**: detect expected-but-missing filings. A company that always
  reports by a given date has not filed yet -> flag the absence. Absence as signal.
- **Linguistic drift**: track how a company's own wording, tone, and hedging
  change over time across its filings. A sudden shift is a signal independent of
  the content itself.
- **Natural-language backtest**: describe a strategy in plain language ("buy every
  BIST bank the day it announces a buyback since 2020") and get a backtest. Shares
  infrastructure with the event-study work.
- **Agent swarm debate**: multiple AI personas (bull, bear, quant, regulator)
  debate each filing; the output is their disagreement. High demo value, pairs well
  with the Telegram bot.
- **Natural-language standing alerts**: subscribe to the stream with a plain-language
  rule instead of source/ticker filters; an LLM turns it into a matcher.
