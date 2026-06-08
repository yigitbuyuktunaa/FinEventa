"""Embedder abstraction and local sentence-transformers implementation.

The Embedder Protocol lets tests inject a fake without touching the network.
LocalEmbedder wraps a sentence-transformers model; it lazy-imports the library
so that the module can be loaded even when sentence-transformers is not installed
(tests inject a fake instead).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

_MISSING_SENTENCE_TRANSFORMERS_MSG = (
    "sentence-transformers is required for local embeddings. "
    "Install with: pip install 'fineventa-rag[embeddings]'"
)


@runtime_checkable
class Embedder(Protocol):
    """Produce dense float vectors for a list of text strings."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector per input text, in the same order."""
        ...


class LocalEmbedder:
    """Embedder backed by a local sentence-transformers model.

    The sentence_transformers package is imported inside __init__ so that
    importing this module at the top level does not require the library to be
    installed. When it is absent, a clear installation error is raised.
    """

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        try:
            from sentence_transformers import SentenceTransformer  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(_MISSING_SENTENCE_TRANSFORMERS_MSG) from exc

        self._model_name = model_name
        self._model = SentenceTransformer(model_name)

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts using the local model and return plain Python float vectors."""
        if not texts:
            return []
        result = self._model.encode(texts, show_progress_bar=False)
        # Convert numpy arrays to plain Python floats so Chroma never receives
        # numpy types, which can cause serialisation errors.
        return [list(map(float, vec)) for vec in result]
