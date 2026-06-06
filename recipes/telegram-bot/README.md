# FinEventa Telegram Bot

A self-hosted recipe that streams new BIST filings from a running FinEventa
instance directly into a Telegram chat or channel. Each filing that matches
your filters is formatted as an HTML message and posted in real time.

This is a push-only bot. There are no commands, no persistence, and no
multi-user infrastructure to manage. You run your own instance with your
own keys.

---

## What it does

The bot connects to the FinEventa WebSocket stream (`/v1/stream/filings`),
receives Filing objects as they arrive, formats them as Telegram HTML messages,
and posts them via the Bot API `sendMessage` endpoint. The SDK handles
reconnection with exponential backoff automatically. Telegram send failures
are logged and skipped - they do not kill the stream loop.

Delivery is at-least-once on `external_id`. If the bot reconnects mid-stream
you may receive a duplicate for the most recent filing.

---

## Prerequisites

1. A running FinEventa instance and an API key.

   If you are running FinEventa locally:
   ```
   python -m app.cli create-key --tier hobby --label "telegram-bot"
   ```
   Save the key that is printed. It starts with `bdt_live_`.

2. Python 3.12 or later.

3. The FinEventa SDK. The SDK lives in `../../sdk` (relative to this recipe)
   and is not yet on PyPI, so install it from the local path first (see
   "Install and run" below).

---

## Get a Telegram bot token

1. Open Telegram and search for `@BotFather`.
2. Send `/newbot` and follow the prompts (pick a name and a username ending in
   `bot`, e.g. `MyFineventaBot`).
3. BotFather will reply with a token in the format `1234567890:AAFakeToken...`.
   Copy it - you will need it as `TELEGRAM_BOT_TOKEN`.

---

## Find your chat_id

For a private chat with the bot:
1. Start a conversation with your bot (search for it in Telegram and press Start).
2. Send any message to it.
3. Run:
   ```
   curl "https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates"
   ```
4. Look for `"chat": {"id": ...}` in the response. That number is your `TELEGRAM_CHAT_ID`.

For a group or channel:
- Add the bot to the group/channel and grant it permission to post messages.
- The chat_id for groups and channels is a negative number starting with `-100`.
- Use the same `getUpdates` approach or a tool like `@userinfobot`.

---

## Install and run

The FinEventa SDK must be installed before this recipe because it is not on
PyPI.

```bash
# 1. Clone the BorsaData repo (or navigate to it if you already have it).
cd recipes/telegram-bot

# 2. Install the SDK from its local path.
pip install -e ../../sdk

# 3. Install this recipe (with dev tools if you want to run tests).
pip install -e ".[dev]"

# 4. Copy the example env file and fill in your values.
cp .env.example .env
# Edit .env with your FINEVENTA_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.

# 5. Load the env and start the bot.
set -a; source .env; set +a
fineventa-telegram-bot
```

The bot will log `Starting FinEventa Telegram bot` and begin streaming.
Press Ctrl-C to stop.

---

## Configuration

All configuration is via environment variables. Load them with
`set -a; source .env; set +a` or pass them inline:

| Variable | Required | Default | Description |
|---|---|---|---|
| `FINEVENTA_API_KEY` | Yes | - | API key from your FinEventa instance |
| `TELEGRAM_BOT_TOKEN` | Yes | - | Token from @BotFather |
| `TELEGRAM_CHAT_ID` | Yes | - | Target chat/channel ID |
| `FINEVENTA_API_URL` | No | `http://localhost:8000` | Base URL of your FinEventa instance |
| `FILTER_SOURCE` | No | (all sources) | Only forward filings from this source (e.g. `kap`, `sec`) |
| `FILTER_TICKER` | No | (all tickers) | Only forward filings for this ticker (e.g. `AKBNK`) |

If a required variable is missing the bot exits with a clear error message
naming the missing variable. The variable values (tokens, keys) are never
printed.

---

## Message format

Each filing is posted as an HTML-formatted Telegram message. Example:

```
[Fineventa] AKBNK (kap)
Yillik Faaliyet Raporu - 2025
Published: 2026-06-01 09:45 UTC
Status: done
View filing
```

"View filing" is a hyperlink to `source_url` and is only included when the
URL is present. The filing subject is HTML-escaped so that subjects containing
`<`, `>`, or `&` characters do not break rendering.

---

## Running tests

```bash
pip install -e ../../sdk
pip install -e ".[dev]"
pytest -q
```

Tests are fully network-free. httpx is mocked via respx.

---

## Notes

- Self-hosted and bring-your-own-keys. No data leaves your machine except to
  your own Telegram bot and your own FinEventa instance.
- Push-only for v1. No command handling, no inline queries.
- At-least-once delivery on `external_id`. Deduplicate in downstream systems
  if exact-once semantics are needed.
- Screenshot placeholder: _(add a screenshot of a real filing message in
  Telegram here once you have the bot running)_
