"""Ask pipeline: embed a question, retrieve relevant filings, answer grounded in them.

Flow:
    1. Embed the question using the configured embedder.
    2. Query ChromaStore for the nearest n_results documents.
       Optionally filter by ticker metadata.
    3. Build a grounded prompt that instructs the LLM to answer ONLY from
       the provided filings and to cite filing_ids.
    4. Call the LLM (default: OpenAI chat completions).
    5. Return AskResult with the answer text and source filing_ids.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from fineventa_rag.config import Config
from fineventa_rag.embedder import Embedder, OpenAIEmbedder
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
    """Return the default LLM completion function using OpenAI chat completions."""

    def _call(system: str, user: str) -> str:
        import openai  # noqa: PLC0415 -- lazy import keeps startup fast

        client = openai.OpenAI(api_key=config.openai_api_key)
        response = client.chat.completions.create(
            model=config.chat_model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        )
        choice = response.choices[0]
        content = choice.message.content
        return content if content is not None else ""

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
        Embedder instance. Defaults to OpenAIEmbedder from config.
    store:
        ChromaStore to query. Defaults to a PersistentClient store.
    llm_complete:
        Callable(system, user) -> answer_str. Defaults to OpenAI chat
        completions with config.chat_model. Inject a stub for tests.

    Returns
    -------
    AskResult
        The answer and filing_ids of the retrieved documents used as context.
    """
    if embedder is None:
        embedder = OpenAIEmbedder(api_key=config.openai_api_key, model=config.embedding_model)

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
