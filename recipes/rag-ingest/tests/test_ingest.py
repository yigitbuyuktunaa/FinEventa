"""Unit tests for fineventa_rag.ingest.

All tests are network-free. A fake SDK client, FakeEmbedder, and an
EphemeralClient-backed ChromaStore are injected so no real HTTP requests
or disk writes occur.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from unittest.mock import MagicMock

import chromadb
import pytest

from fineventa_rag.config import Config
from fineventa_rag.ingest import ingest
from fineventa_rag.store import ChromaStore
from tests.test_embedder import FakeEmbedder

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_DEFAULT_CONFIG = Config(
    fineventa_base_url="http://localhost:8000",
    fineventa_api_key="fev_live_test",
    anthropic_api_key="sk-ant-test",
)


def _make_filing_stub(
    filing_id: int,
    ticker: str,
    summary_en: str | None = None,
    summary_tr: str | None = None,
    subject: str | None = None,
    category: str | None = None,
) -> MagicMock:
    """Build a FilingDetail-like MagicMock with the fields ingest() uses."""
    stub = MagicMock()
    stub.id = filing_id
    stub.ticker = ticker
    stub.published_at = datetime(2026, 1, 1, tzinfo=UTC)
    stub.source = "kap"
    stub.subject = subject

    if summary_en is not None or summary_tr is not None or category is not None:
        enrichment = MagicMock()
        enrichment.summary_en = summary_en
        enrichment.summary_tr = summary_tr
        enrichment.category = category
        stub.enrichment = enrichment
    else:
        stub.enrichment = None

    return stub


def _make_client(filings: list[MagicMock]) -> MagicMock:
    """Build a fake SDK client whose .filings.latest() returns the given list."""
    client = MagicMock()
    client.filings.latest.return_value = filings
    return client


def _make_store() -> ChromaStore:
    """Return a ChromaStore backed by a fresh in-memory EphemeralClient with a unique collection."""
    return ChromaStore(
        collection_name=f"test_ingest_{uuid.uuid4().hex}",
        chroma_client=chromadb.EphemeralClient(),
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_ingest_returns_count_of_ingested_filings() -> None:
    """ingest() must return the number of filings that had usable text."""
    # Arrange
    filings = [
        _make_filing_stub(1, "AKBNK", summary_en="AKBNK raised dividends."),
        _make_filing_stub(2, "EREGL", summary_en="EREGL posted record profits."),
    ]
    client = _make_client(filings)
    store = _make_store()

    # Act
    count = ingest(_DEFAULT_CONFIG, client=client, embedder=FakeEmbedder(), store=store)

    # Assert
    assert count == 2


@pytest.mark.unit
def test_ingest_skips_filings_with_no_text() -> None:
    """ingest() must skip filings with no summary and no subject, returning correct count."""
    # Arrange
    filings = [
        _make_filing_stub(1, "AKBNK", summary_en="Good text."),
        # No summary, no subject -- should be skipped
        _make_filing_stub(2, "GARAN"),
    ]
    client = _make_client(filings)
    store = _make_store()

    # Act
    count = ingest(_DEFAULT_CONFIG, client=client, embedder=FakeEmbedder(), store=store)

    # Assert
    assert count == 1


@pytest.mark.unit
def test_ingest_upserts_with_expected_ids_and_metadata() -> None:
    """Upserted documents must have ids=str(filing_id) and correct metadata fields."""
    # Arrange
    filings = [
        _make_filing_stub(
            7, "THYAO", summary_en="Turkish Airlines expands routes.", category="expansion"
        ),
    ]
    client = _make_client(filings)
    store = _make_store()

    # Act
    ingest(_DEFAULT_CONFIG, client=client, embedder=FakeEmbedder(), store=store)

    # Verify by querying the store
    results = store.query(
        embedding=FakeEmbedder().embed(["Turkish Airlines expands routes."])[0], n_results=1
    )

    # Assert
    assert len(results) == 1
    assert results[0].filing_id == 7
    assert results[0].metadata["ticker"] == "THYAO"
    assert results[0].metadata["category"] == "expansion"
    assert results[0].metadata["source"] == "kap"


@pytest.mark.unit
def test_ingest_falls_back_to_summary_tr_when_summary_en_absent() -> None:
    """When summary_en is absent, ingest() must use summary_tr as the document text."""
    # Arrange
    filings = [
        _make_filing_stub(3, "KCHOL", summary_en=None, summary_tr="Koc Holding buyume raporladi."),
    ]
    client = _make_client(filings)
    store = _make_store()

    # Act
    ingest(_DEFAULT_CONFIG, client=client, embedder=FakeEmbedder(), store=store)

    results = store.query(
        embedding=FakeEmbedder().embed(["Koc Holding buyume raporladi."])[0],
        n_results=1,
    )

    # Assert
    assert results[0].document == "Koc Holding buyume raporladi."


@pytest.mark.unit
def test_ingest_falls_back_to_subject_when_no_enrichment() -> None:
    """When enrichment is None, ingest() must fall back to filing.subject."""
    # Arrange
    filings = [
        _make_filing_stub(5, "SISE", subject="Sisecam Annual Meeting Notice"),
    ]
    client = _make_client(filings)
    store = _make_store()

    # Act
    count = ingest(_DEFAULT_CONFIG, client=client, embedder=FakeEmbedder(), store=store)

    # Assert
    assert count == 1
    results = store.query(
        embedding=FakeEmbedder().embed(["Sisecam Annual Meeting Notice"])[0],
        n_results=1,
    )
    assert results[0].document == "Sisecam Annual Meeting Notice"


@pytest.mark.unit
def test_ingest_zero_filings_returns_zero() -> None:
    """When latest() returns an empty list, ingest() must return 0."""
    client = _make_client([])
    store = _make_store()

    count = ingest(_DEFAULT_CONFIG, client=client, embedder=FakeEmbedder(), store=store)

    assert count == 0
