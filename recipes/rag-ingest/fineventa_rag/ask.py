"""Ask pipeline: embed a question, retrieve relevant filings, answer grounded in them.

Flow:
    1. Embed the question using the configured embedder.
    2. Query ChromaStore for the nearest n_results documents.
       Optionally filter by ticker metadata.
    3. Build a grounded prompt that instructs the LLM to answer ONLY from
       the provided filings and to cite filing_ids.
    4. Call the LLM (default: Anthropic Claude).
    5. Return AskResult with the answer text and source filing_ids.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from fineventa_rag.config import Config
from fineventa_rag.embedder import Embedder, LocalEmbedder
from fineventa_rag.store import ChromaStore, RetrievedDoc

# System prompt template for the grounded QA step.
_SYSTEM_PROMPT = (
    "You are a financial research assistant. "
    "Answer the user's question using ONLY the filing excerpts provided below. "
    "If the excerpts do not contain sufficient information to answer, "
    "say 'I do not have enough information in the provided filings to answer this question.' "
    "Always cite the filing_id(s) you relied on at the end of your answer, "
    "formatted as: Sources: <filing_id>, <filing_id>, ..."
)

# Maximum tokens the LLM may use for its answer.
_MAX_TOKENS = 1024


@dataclass
class AskResult:
    """Result of a RAG ask call."""

    answer: str
    sources: list[int] = field(default_factory=list)


def build_prompt(question: str, docs: list[RetrievedDoc]) -> str:
    """Build the user-turn prompt for the grounded QA step.

    The prompt lists each retrieved filing by its filing_id and document text,
    then asks the question. It is a pure function with no side effects.
    """
    filing_blocks: list[str] = []
    for doc in docs:
        filing_blocks.append(f"[Filing {doc.filing_id}]\n{doc.document}")

    filings_section = "\n\n".join(filing_blocks)
    return (
        f"The following filing excerpts are provided for context:\n\n"
        f"{filings_section}\n\n"
        f"Question: {question}"
    )


def _default_llm_complete(config: Config) -> Callable[[str, str], str]:
    """Return the default LLM completion function using Anthropic Claude."""

    def _call(system: str, user: str) -> str:
        import anthropic  # noqa: PLC0415 -- lazy import keeps startup fast

        client = anthropic.Anthropic(api_key=config.anthropic_api_key)
        message = client.messages.create(
            model=config.chat_model,
            max_tokens=_MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        # message.content is a list of content blocks; the first is the text block.
        block = message.content[0]
        # anthropic SDK types content blocks as a union; guard for the text case.
        if hasattr(block, "text"):
            return str(block.text)
        return ""

    return _call


def ask(
    config: Config,
    question: str,
    *,
    n_results: int = 5,
    ticker: str | None = None,
    embedder: Embedder | None = None,
    store: ChromaStore | None = None,
    llm_complete: Callable[[str, str], str] | None = None,
) -> AskResult:
    """Answer a natural-language question grounded in ingested filings.

    Parameters
    ----------
    config:
        Runtime configuration (API keys, paths, model names).
    question:
        The user's natural-language question.
    n_results:
        Number of nearest filings to retrieve as context.
    ticker:
        When set, restrict retrieval to filings for this ticker symbol.
    embedder:
        Embedder instance. Defaults to LocalEmbedder from config.
    store:
        ChromaStore to query. Defaults to a PersistentClient store.
    llm_complete:
        Callable(system, user) -> answer_str. Defaults to Anthropic Claude
        with config.chat_model. Inject a stub for tests.

    Returns
    -------
    AskResult
        The answer and filing_ids of the retrieved documents used as context.
    """
    if embedder is None:
        embedder = LocalEmbedder(model_name=config.embedding_model)

    if store is None:
        store = ChromaStore(path=config.chroma_path, collection_name=config.collection_name)

    if llm_complete is None:
        llm_complete = _default_llm_complete(config)

    # Embed the question.
    question_vectors = embedder.embed([question])
    if not question_vectors:
        return AskResult(answer="Could not embed the question.", sources=[])
    query_vec = question_vectors[0]

    # Retrieve relevant filings.
    where: dict[str, str] | None = {"ticker": ticker.upper()} if ticker else None
    docs = store.query(embedding=query_vec, n_results=n_results, where=where)

    if not docs:
        return AskResult(
            answer="No relevant filings found in the store for this query.",
            sources=[],
        )

    # Build the grounded prompt and call the LLM.
    user_prompt = build_prompt(question, docs)
    answer = llm_complete(_SYSTEM_PROMPT, user_prompt)

    sources = [doc.filing_id for doc in docs]
    return AskResult(answer=answer, sources=sources)
