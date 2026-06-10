"""FinEventa Python SDK.

Sync quick start::

    from fineventa import FineventaClient

    with FineventaClient(api_key="fev_live_...") as client:
        page = client.filings.list(ticker="AKBNK", limit=20)
        detail = client.filings.get(page.items[0].id)

Async quick start::

    from fineventa import AsyncFineventaClient

    async with AsyncFineventaClient(api_key="fev_live_...") as client:
        page = await client.filings.list(ticker="AKBNK", limit=20)
        detail = await client.filings.get(page.items[0].id)
"""

from fineventa.async_client import AsyncFineventaClient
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
    # Clients
    "FineventaClient",
    "AsyncFineventaClient",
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
