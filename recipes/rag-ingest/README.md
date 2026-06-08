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
subject line, in that order), embeds the text with OpenAI
`text-embedding-3-small`, and upserts the resulting vectors into a local
persistent Chroma collection. The operation is idempotent: re-running it
updates existing records rather than duplicating them.

**Step 2 -- ask**

`fineventa-rag-ask` embeds your question with the same model, queries the Chroma
collection for the nearest N filing documents (optionally filtered by ticker),
feeds those documents into a grounded prompt, and asks `gpt-4o-mini` to answer
using ONLY those excerpts. The answer includes cited filing IDs.

---

## Prerequisites

1. A running FinEventa instance and an API key.
2. Python 3.12 or later.
3. The FinEventa SDK (lives in `../../sdk` relative to this recipe).
4. An OpenAI API key with access to `text-embedding-3-small` and `gpt-4o-mini`.

---

## Install and run

```bash
cd recipes/rag-ingest

# 1. Install the SDK from its local path.
pip install -e ../../sdk

# 2. Install this recipe with dev tools.
pip install -e ".[dev]"

# 3. Export required environment variables.
export FINEVENTA_BASE_URL=http://localhost:8000
export FINEVENTA_API_KEY=bdt_live_...
export OPENAI_API_KEY=sk-...

# 4. Ingest the latest 200 filings.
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
| `OPENAI_API_KEY` | Yes | - | OpenAI API key for embeddings and chat |
| `CHROMA_PATH` | No | `./chroma_db` | Local directory for the Chroma persistent store |
| `EMBEDDING_MODEL` | No | `text-embedding-3-small` | OpenAI embedding model |
| `CHAT_MODEL` | No | `gpt-4o-mini` | OpenAI chat model for the answer step |
| `COLLECTION_NAME` | No | `filings` | Chroma collection name |

If a required variable is missing the command exits with a clear message naming
the missing variable. Secret values are never printed.

---

## Cost note

Both the ingest step (embeddings) and the ask step (chat completion) call the
OpenAI API and incur cost. `text-embedding-3-small` is inexpensive; embedding
200 filings typically costs a fraction of a cent. `gpt-4o-mini` is the most
cost-effective OpenAI chat model. Set `--limit` to a reasonable number during
initial testing.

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
OpenAI implementation by passing any object that satisfies
`embed(texts: list[str]) -> list[list[float]]` to `ingest()` or `ask()`.
This is also how the tests run entirely offline without an API key.

---

## Running tests

Tests are fully network-free and disk-free. Chroma runs in-memory via
`EphemeralClient`; the OpenAI embedder and the LLM step are replaced with
deterministic fakes.

```bash
pip install -e ../../sdk
pip install -e ".[dev]"
pytest -q
```
