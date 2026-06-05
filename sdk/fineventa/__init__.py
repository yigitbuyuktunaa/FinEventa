"""FinEventa Python SDK.

Quick start::

    from fineventa import FineventaClient

    with FineventaClient(api_key="bdt_live_...") as client:
        page = client.filings.list(ticker="AKBNK", limit=20)
        detail = client.filings.get(page.items[0].id)
"""

from fineventa.client import FineventaClient
from fineventa.exceptions import (
    AuthError,
    FineventaError,
    NotFoundError,
    RateLimitError,
    ServerError,
    ValidationError,
)
from fineventa.models import (
    Enrichment,
    Filing,
    FilingDetail,
    FilingsPage,
    Health,
    Pagination,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    # Client
    "FineventaClient",
    # Models
    "Enrichment",
    "Filing",
    "FilingDetail",
    "FilingsPage",
    "Health",
    "Pagination",
    # Exceptions
    "FineventaError",
    "AuthError",
    "NotFoundError",
    "RateLimitError",
    "ServerError",
    "ValidationError",
]
