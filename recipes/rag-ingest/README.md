# FinEventa RAG Ingest

A self-contained recipe that turns your FinEventa instance into a
Retrieval-Augmented Generation (RAG) data layer. You run two commands: one to
ingest filing summaries into a local vector store, and one to ask
natural-language questions whose answers are grounded exclusively in those
filings with filing IDs cited as sources.

RAG means the LLM never invents facts from its training data. It can only draw
on the documents you have retrieved from your own vector store. This reduces
hallucination and makes it straightforward to audit which filing each claim
came from.

---

## How it works

**Step 1 -- ingest**

`fineventa-rag-ingest` calls `GET /v1/filings/latest` via the SDK, picks the
best available text for each filing (English summary, Turkish summary, or
subject line, in that order), embeds the text with a **local**
`sentence-transformers` model (`all-MiniLM-L6-v2` by default), and upserts the
resulting vectors into a local persistent Chroma collection. The operation is
idempotent: re-running it updates existing records rather than duplicating them.

Embeddings run entirely offline after the first run. The model is downloaded
once from the Hugging Face Hub and cached locally. No API key or network
connection is required for the ingest step.

**Step 2 -- ask**

`fineventa-rag-ask` embeds your question with the same local model, queries the
Chroma collection for the nearest N filing documents (optionally filtered by
ticker), feeds those documents into a grounded prompt, and asks
`claude-haiku-4-5-20251001` to answer using ONLY those excerpts. The answer
includes cited filing IDs. Only this step calls an external API (Anthropic).

---

## Prerequisites

1. A running FinEventa instance and an API key.
2. Python 3.12 or later.
3. The FinEventa SDK (lives in `../../sdk` relative to this recipe).
4. An Anthropic API key (for the answer step only).
5. `sentence-transformers` installed via the `[embeddings]` extra (for ingest
   and the embed step of ask).

---

## Install and run

```bash
cd recipes/rag-ingest

# 1. Install the SDK from its local path.
pip install -e ../../sdk

# 2. Install this recipe with dev tools and the embeddings extra.
pip install -e ".[dev,embeddings]"

# 3. Export required environment variables.
export FINEVENTA_BASE_URL=http://localhost:8000
export FINEVENTA_API_KEY=bdt_live_...
export ANTHROPIC_API_KEY=sk-ant-...

# 4. Ingest the latest 200 filings.
#    The sentence-transformers model is downloaded on the first run (~80 MB).
fineventa-rag-ingest --limit 200

# 5. Ask a question.
fineventa-rag-ask "What did AKBNK announce about dividends recently?"

# 6. Filter by ticker for more focused results.
fineventa-rag-ask "Recent dividend announcements?" --ticker AKBNK
```

---

## Environment variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `FINEVENTA_BASE_URL` | Yes | - | Base URL of your FinEventa instance |
| `FINEVENTA_API_KEY` | Yes | - | API key from your FinEventa instance |
| `ANTHROPIC_API_KEY` | Yes | - | Anthropic API key for the answer step |
| `CHROMA_PATH` | No | `./chroma_db` | Local directory for the Chroma persistent store |
| `EMBEDDING_MODEL` | No | `all-MiniLM-L6-v2` | sentence-transformers model name |
| `CHAT_MODEL` | No | `claude-haiku-4-5-20251001` | Anthropic chat model for the answer step |
| `COLLECTION_NAME` | No | `filings` | Chroma collection name |

If a required variable is missing the command exits with a clear message naming
the missing variable. Secret values are never printed.

---

## Cost note

Only the **ask step** (chat completion) calls an external API and incurs cost.
Ingest and question embedding run locally with no API calls. `claude-haiku-4-5`
is the most cost-effective Anthropic model. Set `--limit` to a reasonable number
during initial testing.

---

## Answers are grounded and cited

The LLM is instructed to answer ONLY from the filing excerpts returned by the
retrieval step. If the retrieved filings do not contain enough information it
will say so. Every answer ends with the filing IDs it relied on, for example:

```
AKBNK announced a gross dividend of 5.00 TL per share for fiscal year 2025,
payable from 15 June 2026.

Sources: 1042, 1039
```

---

## Pluggable embedder

The `Embedder` interface is a simple Protocol. You can swap the default
local implementation by passing any object that satisfies
`embed(texts: list[str]) -> list[list[float]]` to `ingest()` or `ask()`.
This is also how the tests run entirely offline without sentence-transformers
or torch installed.

---

## Running tests

Tests are fully network-free, disk-free, and do not require
sentence-transformers or torch. Chroma runs in-memory via `EphemeralClient`;
the local embedder and the LLM step are replaced with deterministic fakes.

```bash
pip install -e ../../sdk
pip install -e ".[dev]"
pytest -q
```
