# FinEventa Roadmap

FinEventa is an open-source, self-hosted, bring-your-own-keys financial event
platform. This roadmap is intentionally honest about what exists, what is being
built, and what is still an idea. It is not a promise of dates.

Status legend: **Shipped** / **In progress** / **Planned** / **Exploration**

---

## Shipped (Sprint 1 to 5)

- Core REST API (FastAPI, async, PostgreSQL, Redis).
- Multi-source ingestion via a pluggable `SourceAdapter`: KAP (BIST), SEC EDGAR
  (8-K), TCMB EVDS (TR macro).
- Bilingual AI enrichment (TR/EN summary, sentiment, category) over a versioned
  prompt system.
- API key auth (bcrypt), tier-based rate limiting, per-request usage tracking.
- MCP server (`fineventa-mcp`): 6 tools + a taxonomy resource for Claude Desktop
  and Cursor.
- Python SDK (`fineventa-sdk`): typed sync and async clients.
- WebSocket streaming (`WS /v1/stream/filings`): Redis pub/sub fan-out, real-time
  filing events.
- SDK streaming consumer (`client.stream()`): typed sync/async consumers over the
  WebSocket.
- Self-hosted Telegram bot recipe, Discord webhook push recipe, vector-DB/RAG
  recipe, and offline analysis notebook.
- AI evaluation and event-study pipeline over recorded SEC 8-K outputs, with a
  documented "sentiment is not a forecast" result.
- Structured extraction endpoint for typed facts with evidence snippets.
- Historical-context endpoint for base-rate reaction distributions on similar
  SEC filings.

---

## In progress

- Public launch polish: CI badges, CONTRIBUTING, SECURITY, issue templates,
  license check, screenshot/diagram assets, clean `.env.example`, and a final
  README pass.
- Historical backfill scripts: seed months of SEC and TCMB data on first run.

---

## Planned

- SEC 10-K / 10-Q full-text support (beyond 8-K).
- Cursor pagination for large historical queries.
- Autonomous paper-trading showcase with paper money only, framed as an
  AI-behaviour demo rather than investment advice.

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
