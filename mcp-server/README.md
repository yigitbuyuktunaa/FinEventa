# fineventa-mcp

MCP server for FinEventa -- query your self-hosted financial event API from any MCP client (Claude Desktop, Cursor, Cline).

---

## How It Works

The server is a stdio bridge. It exposes FinEventa filings and AI enrichment as
MCP tools and resources, so AI agents can call them directly without custom
integration code.

```
AI client (Claude Desktop / Cursor / Cline)
        |
     stdio
        |
  fineventa-mcp   <-- this package
        |
  HTTP + Bearer
        |
  FinEventa API   (your self-hosted instance, default http://localhost:8000)
```

The MCP server holds no state and makes no database calls. Every tool call
translates to one HTTP request against your running FinEventa instance.

---

## Prerequisites

1. A running FinEventa API. See the [root README](../README.md) for setup.
2. An API key. Create one inside the running instance:

```bash
docker compose exec api python -m app.cli create-key --tier pro
```

The key is printed once. Copy it -- it is never stored in plaintext.

---

## Install

**Development (editable install from the repo):**

```bash
pip install -e ./mcp-server
```

Requires Python 3.12 or later.

**With uv / uvx (no prior install needed):**

```bash
uvx --from ./mcp-server fineventa-mcp
```

---

## Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `FINEVENTA_API_KEY` | Yes | -- | Bearer token created with `create-key` |
| `FINEVENTA_API_URL` | No | `http://localhost:8000` | Base URL of your FinEventa instance |

---

## Claude Desktop

Edit `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS).
Add or merge the `mcpServers` block:

```json
{
  "mcpServers": {
    "fineventa": {
      "command": "fineventa-mcp",
      "args": [],
      "env": {
        "FINEVENTA_API_KEY": "fev_live_your_key_here",
        "FINEVENTA_API_URL": "http://localhost:8000"
      }
    }
  }
}
```

This assumes you installed with `pip install -e ./mcp-server` and `fineventa-mcp`
is on your PATH. If you prefer not to install, use the `uvx` form:

```json
{
  "mcpServers": {
    "fineventa": {
      "command": "uvx",
      "args": ["--from", "/absolute/path/to/mcp-server", "fineventa-mcp"],
      "env": {
        "FINEVENTA_API_KEY": "fev_live_your_key_here",
        "FINEVENTA_API_URL": "http://localhost:8000"
      }
    }
  }
}
```

Restart Claude Desktop after editing the config.

---

## Cursor

Edit `~/.cursor/mcp.json`. The structure mirrors Claude Desktop:

```json
{
  "mcpServers": {
    "fineventa": {
      "command": "fineventa-mcp",
      "args": [],
      "env": {
        "FINEVENTA_API_KEY": "fev_live_your_key_here",
        "FINEVENTA_API_URL": "http://localhost:8000"
      }
    }
  }
}
```

---

## Tools and Resources

### Tools

| Tool | Description |
|---|---|
| `list_filings` | List filings across all sources with filters (source, ticker, category, date range, enrichment status). Offset-paginated. |
| `get_latest_filings` | Return the most recent filings, ordered by published_at descending. |
| `get_filing` | Return full detail of a single filing, including AI enrichment when available. |
| `get_filing_summary` | Return the AI-generated bilingual (TR/EN) summary for a filing. Handles the 4-state enrichment contract (done/pending/failed). |
| `get_filing_sentiment` | Return the AI-generated sentiment score (-1.0 to 1.0) for a filing. Textual tone only -- not a price forecast. |
| `get_filing_classify` | Return the AI-generated category and importance score for a filing. Importance is triage priority, not expected price impact. |

### Resources

| URI | Description |
|---|---|
| `fineventa://sources` | Reference Markdown listing all data sources, filing categories, and event subtypes in the FinEventa taxonomy. |

### AI enrichment tool states

The three AI tools (`get_filing_summary`, `get_filing_sentiment`, `get_filing_classify`)
return a tagged dict with a `status` field:

- `"done"` -- enrichment completed. The `result` key holds the payload.
- `"pending"` -- enrichment is still running. `retry_after_seconds` gives the
  recommended wait time before retrying. `message` has a human description.
- `"failed"` -- the AI pipeline failed for this filing. Do not retry automatically.

---

## Testing with MCP Inspector

```bash
npx @modelcontextprotocol/inspector fineventa-mcp
```

Set `FINEVENTA_API_KEY` in your shell before running, or pass it in the
Inspector's environment panel.

---

## Further Reading

- [Root README](../README.md) -- full FinEventa setup, Docker, API surface
- [API reference](../docs/api-reference.md) -- endpoint contracts and query parameters
- [Configuration](../docs/configuration.md) -- all environment variables
