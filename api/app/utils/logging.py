"""Structured logging configuration using structlog.

Call configure_logging() once at application startup (in main.py).
Everywhere else, use get_logger(__name__) to obtain a bound logger.

Example:
    logger = get_logger(__name__)
    logger.info("kap_notification_fetched", kap_id="736584", ticker="AKBNK")
"""

import logging
import sys
from typing import Any

import structlog


def configure_logging(json_logs: bool = True, log_level: str = "INFO") -> None:
    """Configure structlog for the application.

    Args:
        json_logs: Emit JSON-formatted log lines (True in production/staging,
                   False in development for human-readable output).
        log_level: Standard Python log level string (DEBUG, INFO, WARNING, ERROR).
    """
    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
    ]

    if json_logs:
        # Production: JSON lines for log aggregation (Datadog, Sentry, etc.)
        renderer: Any = structlog.processors.JSONRenderer()
    else:
        # Development: color-coded, human-readable
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(log_level.upper())

    # Silence noisy third-party loggers
    for noisy in ("uvicorn.access", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Return a structlog BoundLogger bound to the given module name.

    Args:
        name: Typically __name__ of the calling module.

    Returns:
        A structlog BoundLogger ready for structured key-value logging.
        structlog.get_logger returns a lazy proxy at first call; after
        configure_logging() is called the proxy resolves to BoundLogger.
    """
    # structlog.get_logger() is typed as returning FilteringBoundLogger by
    # default, but our configure_logging() sets wrapper_class=BoundLogger.
    # We use cast() to communicate this to mypy without a runtime assertion
    # (the proxy resolves correctly at call time after configure_logging).
    from typing import cast

    return cast(structlog.stdlib.BoundLogger, structlog.get_logger(name))
