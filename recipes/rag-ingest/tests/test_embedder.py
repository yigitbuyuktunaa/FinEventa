"""Unit tests for fineventa_rag.embedder.

All tests are network-free. OpenAIEmbedder is tested with a stubbed
openai client so no real HTTP requests are made.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from fineventa_rag.embedder import Embedder, OpenAIEmbedder

# ---------------------------------------------------------------------------
# Fake embedder used across the test suite
# ---------------------------------------------------------------------------


class FakeEmbedder:
    """Deterministic embedder for tests: each text maps to a fixed 3-d vector."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return a stable vector per text based on its hash."""
        return [[float(hash(t) % 100), 1.0, 0.0] for t in texts]


# ---------------------------------------------------------------------------
# Tests: FakeEmbedder satisfies the Embedder Protocol
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_fake_embedder_satisfies_protocol() -> None:
    """FakeEmbedder must be recognized as an Embedder at runtime."""
    assert isinstance(FakeEmbedder(), Embedder)


@pytest.mark.unit
def test_fake_embedder_returns_one_vector_per_text() -> None:
    """embed() must return exactly as many vectors as there are input texts."""
    # Arrange
    fe = FakeEmbedder()
    texts = ["hello", "world", "foo"]

    # Act
    result = fe.embed(texts)

    # Assert
    assert len(result) == 3


@pytest.mark.unit
def test_fake_embedder_is_deterministic() -> None:
    """The same text must produce the same vector on repeated calls."""
    fe = FakeEmbedder()
    assert fe.embed(["stable"])[0] == fe.embed(["stable"])[0]


@pytest.mark.unit
def test_fake_embedder_empty_input_returns_empty() -> None:
    """embed([]) must return an empty list."""
    fe = FakeEmbedder()
    assert fe.embed([]) == []


# ---------------------------------------------------------------------------
# Tests: OpenAIEmbedder with a stubbed openai client
# ---------------------------------------------------------------------------


def _make_embedding_item(index: int, vector: list[float]) -> MagicMock:
    """Build a mock embedding response item."""
    item = MagicMock()
    item.index = index
    item.embedding = vector
    return item


def _make_openai_response(vectors: list[list[float]]) -> MagicMock:
    """Build a mock openai.embeddings.create response."""
    response = MagicMock()
    response.data = [_make_embedding_item(i, v) for i, v in enumerate(vectors)]
    return response


@pytest.mark.unit
def test_openai_embedder_returns_vectors_in_order() -> None:
    """OpenAIEmbedder.embed must return vectors in the same order as input texts."""
    # Arrange
    vectors = [[1.0, 0.0], [0.0, 1.0], [0.5, 0.5]]
    mock_response = _make_openai_response(vectors)

    mock_openai = MagicMock()
    mock_openai.OpenAI.return_value.embeddings.create.return_value = mock_response

    with patch.dict("sys.modules", {"openai": mock_openai}):
        embedder = OpenAIEmbedder(api_key="sk-test", model="text-embedding-3-small")
        result = embedder.embed(["a", "b", "c"])

    # Assert
    assert result == vectors


@pytest.mark.unit
def test_openai_embedder_empty_input_skips_api_call() -> None:
    """embed([]) must return [] without calling the OpenAI API."""
    mock_openai = MagicMock()

    with patch.dict("sys.modules", {"openai": mock_openai}):
        embedder = OpenAIEmbedder(api_key="sk-test")
        result = embedder.embed([])

    assert result == []
    mock_openai.OpenAI.return_value.embeddings.create.assert_not_called()


@pytest.mark.unit
def test_openai_embedder_passes_model_and_texts_to_api() -> None:
    """OpenAIEmbedder must forward the model name and texts to the API."""
    mock_response = _make_openai_response([[0.1, 0.2]])
    mock_openai = MagicMock()
    create_mock = mock_openai.OpenAI.return_value.embeddings.create
    create_mock.return_value = mock_response

    with patch.dict("sys.modules", {"openai": mock_openai}):
        embedder = OpenAIEmbedder(api_key="sk-test", model="text-embedding-3-small")
        embedder.embed(["some text"])

    create_mock.assert_called_once_with(
        model="text-embedding-3-small",
        input=["some text"],
    )
