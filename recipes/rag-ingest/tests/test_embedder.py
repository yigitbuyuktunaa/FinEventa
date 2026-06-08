"""Unit tests for fineventa_rag.embedder.

All tests are network-free and do not require sentence-transformers or torch.
LocalEmbedder is tested by injecting a fake SentenceTransformer via sys.modules
so the heavy library is never imported.
"""

from __future__ import annotations

import sys
import types

import pytest

from fineventa_rag.embedder import Embedder, LocalEmbedder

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
    fe = FakeEmbedder()
    texts = ["hello", "world", "foo"]
    result = fe.embed(texts)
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
# Helpers: inject a fake sentence_transformers module
# ---------------------------------------------------------------------------


def _make_fake_st_module(vectors: list[list[float]]) -> types.ModuleType:
    """Return a fake sentence_transformers module whose SentenceTransformer.encode
    returns the provided vectors as plain Python lists (no numpy)."""

    class FakeSentenceTransformer:
        def __init__(self, model_name: str) -> None:
            self._model_name = model_name

        def encode(self, texts: list[str], show_progress_bar: bool = False) -> list[list[float]]:
            # Return one vector per input text (trim or pad to match len).
            return [vectors[i % len(vectors)] for i in range(len(texts))]

    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = FakeSentenceTransformer  # type: ignore[attr-defined]
    return module


# ---------------------------------------------------------------------------
# Tests: LocalEmbedder with injected fake sentence_transformers
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_local_embedder_returns_plain_floats(monkeypatch: pytest.MonkeyPatch) -> None:
    """LocalEmbedder.embed must return list[list[float]] of plain Python floats."""
    fake_vectors = [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
    monkeypatch.setitem(sys.modules, "sentence_transformers", _make_fake_st_module(fake_vectors))

    embedder = LocalEmbedder(model_name="all-MiniLM-L6-v2")
    result = embedder.embed(["text one", "text two"])

    assert len(result) == 2
    for vec in result:
        assert all(isinstance(x, float) for x in vec)


@pytest.mark.unit
def test_local_embedder_empty_input_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """embed([]) must return [] without calling encode."""
    fake_vectors = [[1.0, 0.0]]
    monkeypatch.setitem(sys.modules, "sentence_transformers", _make_fake_st_module(fake_vectors))

    embedder = LocalEmbedder()
    result = embedder.embed([])

    assert result == []


@pytest.mark.unit
def test_local_embedder_satisfies_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    """LocalEmbedder must be recognized as an Embedder at runtime."""
    fake_vectors = [[0.0, 1.0]]
    monkeypatch.setitem(sys.modules, "sentence_transformers", _make_fake_st_module(fake_vectors))

    embedder = LocalEmbedder()
    assert isinstance(embedder, Embedder)


@pytest.mark.unit
def test_local_embedder_raises_clear_error_when_not_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When sentence_transformers is absent, LocalEmbedder.__init__ must raise ImportError
    with a message that includes the install command."""
    # Remove the module from sys.modules so the lazy import fails.
    monkeypatch.delitem(sys.modules, "sentence_transformers", raising=False)

    # Patch builtins.__import__ to raise ImportError only for sentence_transformers.
    real_import = __builtins__.__import__ if hasattr(__builtins__, "__import__") else __import__  # type: ignore[attr-defined]

    def _fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "sentence_transformers":
            raise ImportError("No module named 'sentence_transformers'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", _fake_import)

    with pytest.raises(ImportError, match="pip install 'fineventa-rag\\[embeddings\\]'"):
        LocalEmbedder()
