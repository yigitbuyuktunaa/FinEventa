"""CLI entry points: fineventa-rag-ingest and fineventa-rag-ask.

Both entry points:
- Load config from environment via load_config().
- Set httpx and anthropic loggers to WARNING so URLs (which may contain keys)
  are never emitted at INFO level.
- Exit with a non-zero code and a clear message on config or auth errors.
"""

from __future__ import annotations

import argparse
import logging
import sys

from fineventa_rag.config import MissingEnvError, load_config

logger = logging.getLogger(__name__)


def _setup_logging() -> None:
    """Configure basic structured logging for the CLI."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        stream=sys.stdout,
    )
    # httpx logs request URLs at INFO which may contain API keys in query params.
    # anthropic may also emit key-adjacent info at DEBUG/INFO.
    # Raise both to WARNING to prevent accidental leakage.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("anthropic").setLevel(logging.WARNING)


def ingest_main() -> None:
    """Entry point for fineventa-rag-ingest."""
    _setup_logging()

    parser = argparse.ArgumentParser(
        prog="fineventa-rag-ingest",
        description=(
            "Fetch enriched filings from FinEventa, embed their summaries, "
            "and upsert into a local Chroma vector store."
        ),
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum number of recent filings to fetch (default: 100).",
    )
    args = parser.parse_args()

    try:
        config = load_config()
    except MissingEnvError as exc:
        logger.error("Configuration error: %s", exc.args[0])
        sys.exit(1)

    # Defer heavy imports until after config is validated.
    from fineventa import AuthError  # noqa: PLC0415

    from fineventa_rag.ingest import ingest  # noqa: PLC0415

    try:
        count = ingest(config, limit=args.limit)
    except AuthError:
        logger.error("Authentication failed. Check FINEVENTA_API_KEY and restart.")
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        logger.error("Ingest failed: %s", exc)
        sys.exit(1)

    print(f"Ingested {count} filing(s) into Chroma at '{config.chroma_path}'.")


def ask_main() -> None:
    """Entry point for fineventa-rag-ask."""
    _setup_logging()

    parser = argparse.ArgumentParser(
        prog="fineventa-rag-ask",
        description=("Answer a natural-language question grounded in ingested filings."),
    )
    parser.add_argument(
        "question",
        help="The question to answer (e.g. 'What did AKBNK announce about dividends?').",
    )
    parser.add_argument(
        "--ticker",
        default=None,
        help="Restrict retrieval to filings for this ticker symbol (e.g. AKBNK).",
    )
    parser.add_argument(
        "--n",
        type=int,
        default=5,
        dest="n_results",
        help="Number of filings to retrieve as context (default: 5).",
    )
    args = parser.parse_args()

    try:
        config = load_config()
    except MissingEnvError as exc:
        logger.error("Configuration error: %s", exc.args[0])
        sys.exit(1)

    from fineventa_rag.ask import ask  # noqa: PLC0415

    try:
        result = ask(
            config,
            args.question,
            n_results=args.n_results,
            ticker=args.ticker,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Ask failed: %s", exc)
        sys.exit(1)

    print(result.answer)
    if result.sources:
        print(f"\nSources: {', '.join(str(s) for s in result.sources)}")
    else:
        print("\nSources: (none)")
