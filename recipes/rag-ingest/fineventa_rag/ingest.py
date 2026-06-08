"""Ingest pipeline: fetch enriched filings from FinEventa and upsert to Chroma.

Flow:
    1. Pull filings via the SDK (client.filings.latest).
    2. Skip any filing that has no usable text (no enrichment summary).
    3. Embed all usable texts in one batch.
    4. Upsert to ChromaStore with id=str(filing_id) and relevant metadata.
    5. Return the count of filings successfully ingested.

The operation is idempotent: re-running with the same filings overwrites
existing vectors rather than duplicating them.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from fineventa_rag.config import Config
from fineventa_rag.embedder import Embedder, OpenAIEmbedder
from fineventa_rag.store import ChromaStore

if TYPE_CHECKING:
    from fineventa import FineventaClient
    from fineventa.models import FilingDetail

logger = logging.getLogger(__name__)

# Number of filings to embed in a single API call.
_EMBED_BATCH_SIZE = 100


def _pick_text(filing: FilingDetail) -> str | None:
    """Return the best available text for a filing, or None if none exists.

    Priority: summary_en > summary_tr > subject.
    """
    enrichment = filing.enrichment
    if enrichment is not None:
        summary_en: str | None = enrichment.summary_en
        if summary_en and summary_en.strip():
            return summary_en.strip()
        summary_tr: str | None = enrichment.summary_tr
        if summary_tr and summary_tr.strip():
            return summary_tr.strip()
    subject: str | None = filing.subject
    if subject and subject.strip():
        return subject.strip()
    return None


def ingest(
    config: Config,
    *,
    limit: int = 100,
    embedder: Embedder | None = None,
    store: ChromaStore | None = None,
    client: FineventaClient | None = None,
) -> int:
    """Fetch enriched filings and upsert their vectors to Chroma.

    Parameters
    ----------
    config:
        Runtime configuration (API keys, paths, model names).
    limit:
        Maximum number of recent filings to fetch.
    embedder:
        Embedder instance to use. Defaults to OpenAIEmbedder from config.
    store:
        ChromaStore to upsert into. Defaults to a PersistentClient store.
    client:
        FinEventa SDK client. Defaults to a new FineventaClient from config.

    Returns
    -------
    int
        Number of filings successfully ingested (skipped ones not counted).
    """
    from fineventa import FineventaClient  # noqa: PLC0415

    if client is None:
        client = FineventaClient(
            api_url=config.fineventa_base_url, api_key=config.fineventa_api_key
        )

    if embedder is None:
        embedder = OpenAIEmbedder(api_key=config.openai_api_key, model=config.embedding_model)

    if store is None:
        store = ChromaStore(path=config.chroma_path, collection_name=config.collection_name)

    filings: list[FilingDetail] = client.filings.latest(limit=limit, include_pending=False)

    logger.info("Fetched %d filings from FinEventa", len(filings))

    usable: list[FilingDetail] = []
    texts: list[str] = []
    skipped = 0

    for filing in filings:
        text = _pick_text(filing)
        if text is None:
            logger.debug(
                "Skipping filing with no usable text",
                extra={"filing_id": filing.id, "ticker": filing.ticker},
            )
            skipped += 1
            continue
        usable.append(filing)
        texts.append(text)

    if skipped:
        logger.info("Skipped %d filings with no summary or subject", skipped)

    if not usable:
        logger.info("No filings with usable text found. Nothing ingested.")
        return 0

    # Embed in batches to stay within API limits.
    all_embeddings: list[list[float]] = []
    for batch_start in range(0, len(texts), _EMBED_BATCH_SIZE):
        batch = texts[batch_start : batch_start + _EMBED_BATCH_SIZE]
        all_embeddings.extend(embedder.embed(batch))

    ids = [str(f.id) for f in usable]
    metadatas = [
        {
            "filing_id": f.id,
            "ticker": f.ticker or "",
            "category": (f.enrichment.category if f.enrichment else None) or "",
            "published_at": f.published_at.isoformat(),
            "source": f.source,
        }
        for f in usable
    ]

    store.upsert(ids=ids, embeddings=all_embeddings, documents=texts, metadatas=metadatas)

    logger.info(
        "Ingested %d filings into Chroma",
        len(usable),
        extra={"collection": config.collection_name},
    )
    return len(usable)
