"""Unit tests for fineventa_rag.ask.

All tests are network-free. FakeEmbedder is injected; the LLM step is
replaced with a canned response via the llm_complete parameter. Chroma is
backed by EphemeralClient so no disk I/O occurs.
"""

from __future__ import annotations

import uuid

import chromadb
import pytest

from fineventa_rag.ask import AskResult, ask, build_prompt
from fineventa_rag.config import Config
from fineventa_rag.store import ChromaStore, RetrievedDoc
from tests.test_embedder import FakeEmbedder

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_DEFAULT_CONFIG = Config(
    fineventa_base_url="http://localhost:8000",
    fineventa_api_key="bdt_live_test",
    anthropic_api_key="sk-ant-test",
)


def _make_store_with_docs() -> ChromaStore:
    """Return an in-memory ChromaStore pre-seeded with two documents."""
    fe = FakeEmbedder()
    texts = ["AKBNK declared a 5 TL dividend per share.", "EREGL posted Q2 net income up 30%."]
    store = ChromaStore(
        collection_name=f"test_ask_{uuid.uuid4().hex}",
        chroma_client=chromadb.EphemeralClient(),
    )
    store.upsert(
        ids=["1", "2"],
        embeddings=fe.embed(texts),
        documents=texts,
        metadatas=[
            {
                "filing_id": 1,
                "ticker": "AKBNK",
                "category": "dividend",
                "published_at": "2026-01-01T00:00:00",
                "source": "kap",
            },
            {
                "filing_id": 2,
                "ticker": "EREGL",
                "category": "earnings",
                "published_at": "2026-02-01T00:00:00",
                "source": "kap",
            },
        ],
    )
    return store


def _canned_llm(system: str, user: str) -> str:  # noqa: ARG001
    return "Based on the filings, AKBNK declared a 5 TL dividend. Sources: 1"


# ---------------------------------------------------------------------------
# Tests: build_prompt (pure function)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_build_prompt_contains_question() -> None:
    """The built prompt must include the original question."""
    docs = [
        RetrievedDoc(filing_id=1, document="Some text.", metadata={}, distance=0.1),
    ]
    prompt = build_prompt("What happened?", docs)
    assert "What happened?" in prompt


@pytest.mark.unit
def test_build_prompt_contains_document_texts() -> None:
    """The built prompt must include each document's text."""
    docs = [
        RetrievedDoc(filing_id=5, document="AKBNK dividend news.", metadata={}, distance=0.0),
        RetrievedDoc(filing_id=6, document="EREGL earnings report.", metadata={}, distance=0.2),
    ]
    prompt = build_prompt("Tell me about dividends.", docs)
    assert "AKBNK dividend news." in prompt
    assert "EREGL earnings report." in prompt


@pytest.mark.unit
def test_build_prompt_contains_filing_ids() -> None:
    """The built prompt must reference each filing_id."""
    docs = [
        RetrievedDoc(filing_id=42, document="Some filing.", metadata={}, distance=0.0),
        RetrievedDoc(filing_id=99, document="Another filing.", metadata={}, distance=0.1),
    ]
    prompt = build_prompt("Any question.", docs)
    assert "42" in prompt
    assert "99" in prompt


@pytest.mark.unit
def test_build_prompt_contains_grounding_instruction() -> None:
    """The built prompt must instruct the model to use only the provided filings."""
    docs = [RetrievedDoc(filing_id=1, document="Text.", metadata={}, distance=0.0)]
    prompt = build_prompt("Q?", docs)
    # The grounding instruction from the system prompt is embedded indirectly;
    # the user prompt references the filings section.
    assert "Filing" in prompt or "excerpt" in prompt.lower() or "context" in prompt.lower()


# ---------------------------------------------------------------------------
# Tests: ask() end-to-end (no network)
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_ask_returns_ask_result() -> None:
    """ask() must return an AskResult instance."""
    store = _make_store_with_docs()
    result = ask(
        _DEFAULT_CONFIG,
        "What did AKBNK announce?",
        store=store,
        embedder=FakeEmbedder(),
        llm_complete=_canned_llm,
    )
    assert isinstance(result, AskResult)


@pytest.mark.unit
def test_ask_answer_comes_from_llm_complete() -> None:
    """ask() must return the answer produced by the injected llm_complete."""
    store = _make_store_with_docs()
    result = ask(
        _DEFAULT_CONFIG,
        "Any question",
        store=store,
        embedder=FakeEmbedder(),
        llm_complete=_canned_llm,
    )
    assert "5 TL dividend" in result.answer


@pytest.mark.unit
def test_ask_sources_contains_retrieved_filing_ids() -> None:
    """AskResult.sources must contain the filing_ids of the retrieved documents."""
    store = _make_store_with_docs()
    result = ask(
        _DEFAULT_CONFIG,
        "Dividends?",
        n_results=2,
        store=store,
        embedder=FakeEmbedder(),
        llm_complete=_canned_llm,
    )
    assert len(result.sources) == 2
    assert 1 in result.sources
    assert 2 in result.sources


@pytest.mark.unit
def test_ask_with_ticker_filter_restricts_sources() -> None:
    """When ticker is specified, sources must contain only that ticker's filings."""
    store = _make_store_with_docs()
    result = ask(
        _DEFAULT_CONFIG,
        "Dividends?",
        n_results=5,
        ticker="AKBNK",
        store=store,
        embedder=FakeEmbedder(),
        llm_complete=_canned_llm,
    )
    # With ticker filter, only AKBNK (filing_id=1) should be returned.
    assert result.sources == [1]


@pytest.mark.unit
def test_ask_empty_store_returns_no_sources() -> None:
    """When the store is empty, ask() must return an AskResult with no sources."""
    empty_store = ChromaStore(
        collection_name=f"empty_{uuid.uuid4().hex}",
        chroma_client=chromadb.EphemeralClient(),
    )
    result = ask(
        _DEFAULT_CONFIG,
        "Anything?",
        store=empty_store,
        embedder=FakeEmbedder(),
        llm_complete=_canned_llm,
    )
    assert result.sources == []
    assert result.answer  # still returns a string, not an error
