"""Embedder abstraction and OpenAI implementation.

The Embedder Protocol lets tests inject a fake without touching the network.
OpenAIEmbedder wraps the OpenAI embeddings API; it imports openai lazily so
the package import itself does not fail when the key is absent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    pass


@runtime_checkable
class Embedder(Protocol):
    """Produce dense float vectors for a list of text strings."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one embedding vector per input text, in the same order."""
        ...


class OpenAIEmbedder:
    """Embedder backed by the OpenAI embeddings API.

    The openai package is imported inside __init__ so that importing this
    module at the top level does not require openai to be installed or
    an API key to be present.
    """

    def __init__(self, api_key: str, model: str = "text-embedding-3-small") -> None:
        import openai  # noqa: PLC0415 -- lazy import is intentional

        self._model = model
        self._client = openai.OpenAI(api_key=api_key)

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts in a single batched request and return vectors in order."""
        if not texts:
            return []
        response = self._client.embeddings.create(model=self._model, input=texts)
        # The API guarantees the same order as input, but the response carries
        # an index field; sort by it to be safe.
        items = sorted(response.data, key=lambda d: d.index)
        return [item.embedding for item in items]
