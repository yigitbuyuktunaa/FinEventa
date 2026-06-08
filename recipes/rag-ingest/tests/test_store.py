"""Unit tests for fineventa_rag.store.

All tests are network-free and disk-free. ChromaStore is constructed with
an injected chromadb.EphemeralClient so no filesystem access occurs.
"""

from __future__ import annotations

import uuid

import chromadb
import pytest

from fineventa_rag.store import ChromaStore, RetrievedDoc

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_store() -> ChromaStore:
    """Return a ChromaStore backed by a fresh in-memory EphemeralClient.

    A unique collection name is generated per call so tests never share state,
    even when EphemeralClient instances share the same in-process backend.
    """
    return ChromaStore(
        collection_name=f"test_{uuid.uuid4().hex}",
        chroma_client=chromadb.EphemeralClient(),
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_upsert_and_query_returns_nearest_doc() -> None:
    """After upserting two docs the query should return the nearest one first."""
    # Arrange
    store = _make_store()
    store.upsert(
        ids=["1", "2"],
        embeddings=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]],
        documents=["Doc about dividends", "Doc about earnings"],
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
                "published_at": "2026-01-02T00:00:00",
                "source": "kap",
            },
        ],
    )

    # Act -- query vector closest to doc 1
    results = store.query(embedding=[1.0, 0.0, 0.0], n_results=1)

    # Assert
    assert len(results) == 1
    assert results[0].filing_id == 1
    assert results[0].document == "Doc about dividends"


@pytest.mark.unit
def test_retrieved_doc_has_correct_shape() -> None:
    """query() must return RetrievedDoc instances with all expected fields."""
    # Arrange
    store = _make_store()
    store.upsert(
        ids=["42"],
        embeddings=[[0.5, 0.5, 0.0]],
        documents=["Some filing text"],
        metadatas=[
            {
                "filing_id": 42,
                "ticker": "GARAN",
                "category": "AGM",
                "published_at": "2026-03-01T00:00:00",
                "source": "kap",
            }
        ],
    )

    # Act
    results = store.query(embedding=[0.5, 0.5, 0.0], n_results=1)

    # Assert
    doc = results[0]
    assert isinstance(doc, RetrievedDoc)
    assert doc.filing_id == 42
    assert doc.document == "Some filing text"
    assert doc.metadata["ticker"] == "GARAN"
    assert isinstance(doc.distance, float)


@pytest.mark.unit
def test_upsert_is_idempotent() -> None:
    """Upserting the same id twice must update the document, not duplicate it."""
    # Arrange
    store = _make_store()
    store.upsert(
        ids=["10"],
        embeddings=[[1.0, 0.0, 0.0]],
        documents=["Original text"],
        metadatas=[
            {
                "filing_id": 10,
                "ticker": "X",
                "category": "",
                "published_at": "2026-01-01T00:00:00",
                "source": "kap",
            }
        ],
    )
    store.upsert(
        ids=["10"],
        embeddings=[[1.0, 0.0, 0.0]],
        documents=["Updated text"],
        metadatas=[
            {
                "filing_id": 10,
                "ticker": "X",
                "category": "",
                "published_at": "2026-01-01T00:00:00",
                "source": "kap",
            }
        ],
    )

    # Act
    results = store.query(embedding=[1.0, 0.0, 0.0], n_results=2)

    # Assert -- only one document exists after two upserts
    assert len(results) == 1
    assert results[0].document == "Updated text"


@pytest.mark.unit
def test_query_with_where_filter_returns_matching_doc() -> None:
    """A where filter on metadata restricts results to matching documents."""
    # Arrange
    store = _make_store()
    store.upsert(
        ids=["1", "2"],
        embeddings=[[1.0, 0.0, 0.0], [1.0, 0.0, 0.0]],
        documents=["AKBNK filing", "EREGL filing"],
        metadatas=[
            {
                "filing_id": 1,
                "ticker": "AKBNK",
                "category": "",
                "published_at": "2026-01-01T00:00:00",
                "source": "kap",
            },
            {
                "filing_id": 2,
                "ticker": "EREGL",
                "category": "",
                "published_at": "2026-01-02T00:00:00",
                "source": "kap",
            },
        ],
    )

    # Act
    results = store.query(
        embedding=[1.0, 0.0, 0.0],
        n_results=5,
        where={"ticker": "AKBNK"},
    )

    # Assert
    assert len(results) == 1
    assert results[0].filing_id == 1
