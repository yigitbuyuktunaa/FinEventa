"""Chroma vector store wrapper.

ChromaStore wraps a chromadb collection and exposes typed upsert/query
methods. An injected chroma client (e.g. EphemeralClient) is used when
supplied, which makes tests fully in-memory with no disk I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class RetrievedDoc:
    """A single result returned by a vector similarity query."""

    filing_id: int
    document: str
    metadata: dict[str, Any]
    distance: float


class ChromaStore:
    """Thin wrapper around a single Chroma collection.

    Parameters
    ----------
    path:
        Filesystem path for the PersistentClient. Ignored when
        chroma_client is supplied.
    collection_name:
        Name of the Chroma collection to get or create.
    chroma_client:
        Optional pre-built Chroma client (e.g. EphemeralClient for tests).
        When None, a PersistentClient is created from path.
    """

    def __init__(
        self,
        path: str = "./chroma_db",
        collection_name: str = "filings",
        chroma_client: object | None = None,
    ) -> None:
        import chromadb  # noqa: PLC0415 -- lazy import keeps startup fast

        if chroma_client is None:
            client: Any = chromadb.PersistentClient(path=path)
        else:
            client = chroma_client

        self._collection: Any = client.get_or_create_collection(name=collection_name)

    def upsert(
        self,
        *,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[dict[str, Any]],
    ) -> None:
        """Upsert documents and their embeddings into the collection.

        Chroma upsert is idempotent on id: existing records are updated,
        new ones are inserted.
        """
        self._collection.upsert(
            ids=ids,
            embeddings=embeddings,
            documents=documents,
            metadatas=metadatas,
        )

    def query(
        self,
        *,
        embedding: list[float],
        n_results: int,
        where: dict[str, Any] | None = None,
    ) -> list[RetrievedDoc]:
        """Return the n_results nearest documents to the query embedding.

        Parameters
        ----------
        embedding:
            The query vector to search against.
        n_results:
            Maximum number of results to return.
        where:
            Optional metadata filter, e.g. {"ticker": "AKBNK"}.
        """
        kwargs: dict[str, Any] = {
            "query_embeddings": [embedding],
            "n_results": n_results,
            "include": ["documents", "metadatas", "distances"],
        }
        if where is not None:
            kwargs["where"] = where

        result: Any = self._collection.query(**kwargs)

        docs: list[RetrievedDoc] = []
        for doc, meta, dist in zip(
            result["documents"][0],
            result["metadatas"][0],
            result["distances"][0],
            strict=True,
        ):
            filing_id_raw = meta.get("filing_id", 0)
            docs.append(
                RetrievedDoc(
                    filing_id=int(filing_id_raw),
                    document=doc,
                    metadata=meta,
                    distance=float(dist),
                )
            )
        return docs
