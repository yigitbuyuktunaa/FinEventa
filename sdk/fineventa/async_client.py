"""Asynchronous HTTP client for the FinEventa REST API."""

from __future__ import annotations

from datetime import datetime
from types import TracebackType
from typing import TYPE_CHECKING

import httpx

from fineventa._http import (
    build_filings_latest_params,
    build_filings_list_params,
    parse_envelope,
    transport_error_to_fineventa,
)
from fineventa.config import DEFAULT_API_URL
from fineventa.exceptions import AuthError, FineventaError, error_for_status
from fineventa.models import Filing, FilingDetail, FilingsPage, Health, Pagination

if TYPE_CHECKING:
    # Module-level alias resolves 'list' to the builtin, not to AsyncFilingsAPI.list.
    # Used only for type annotations; no runtime cost.
    _DetailList = list[FilingDetail]


class AsyncFilingsAPI:
    """Namespace for filing-related endpoints, accessed as client.filings (async)."""

    def __init__(self, client: AsyncFineventaClient) -> None:
        self._client = client

    async def list(
        self,
        *,
        source: str | None = None,
        ticker: str | None = None,
        filing_type: str | None = None,
        category: str | None = None,
        enrichment_status: str | None = None,
        from_: str | datetime | None = None,
        to: str | datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> FilingsPage:
        """List filings with optional filters.

        Maps to GET /v1/filings. Uses offset-based pagination.
        ``from_`` maps to the wire param ``from`` to avoid the Python keyword.
        ticker is uppercased automatically.
        """
        params = build_filings_list_params(
            source=source,
            ticker=ticker,
            filing_type=filing_type,
            category=category,
            enrichment_status=enrichment_status,
            from_=from_,
            to=to,
            limit=limit,
            offset=offset,
        )

        envelope = await self._client._get("/v1/filings", params=params)
        raw_items = envelope.get("data")
        raw_pagination = envelope.get("pagination")

        if not isinstance(raw_items, list):
            raise FineventaError("Unexpected response shape: 'data' is not a list.")
        if not isinstance(raw_pagination, dict):
            raise FineventaError("Unexpected response shape: 'pagination' is missing.")

        return FilingsPage(
            items=[Filing.model_validate(item) for item in raw_items],
            pagination=Pagination.model_validate(raw_pagination),
        )

    async def latest(
        self,
        *,
        limit: int = 10,
        source: str | None = None,
        ticker: str | None = None,
        category: str | None = None,
        include_pending: bool = False,
    ) -> _DetailList:
        """Return the most-recent filings with full detail.

        Maps to GET /v1/filings/latest. Returns list[FilingDetail]; pagination is null.
        ticker is uppercased automatically.
        """
        params = build_filings_latest_params(
            limit=limit,
            source=source,
            ticker=ticker,
            category=category,
            include_pending=include_pending,
        )

        envelope = await self._client._get("/v1/filings/latest", params=params)
        raw_items = envelope.get("data")

        if not isinstance(raw_items, list):
            raise FineventaError("Unexpected response shape: 'data' is not a list.")

        return [FilingDetail.model_validate(item) for item in raw_items]

    async def get(self, filing_id: int) -> FilingDetail:
        """Return full detail for a single filing by internal ID.

        Maps to GET /v1/filings/{filing_id}. Raises NotFoundError on 404.
        """
        envelope = await self._client._get(f"/v1/filings/{filing_id}")
        raw_data = envelope.get("data")

        if not isinstance(raw_data, dict):
            raise FineventaError("Unexpected response shape: 'data' is not an object.")

        return FilingDetail.model_validate(raw_data)


class AsyncFineventaClient:
    """Asynchronous typed client for the FinEventa REST API.

    Usage::

        async with AsyncFineventaClient(api_key="bdt_live_...") as client:
            page = await client.filings.list(ticker="AKBNK", limit=20)
            detail = await client.filings.get(page.items[0].id)

    Or without a context manager::

        client = AsyncFineventaClient(api_key="bdt_live_...")
        page = await client.filings.list()
        await client.aclose()

    Pass ``http_client`` to inject a pre-built httpx.AsyncClient (useful in tests).
    When injected, the SDK does not close it on aclose.
    """

    def __init__(
        self,
        api_url: str = DEFAULT_API_URL,
        api_key: str | None = None,
        timeout: float = 30.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_url = api_url.rstrip("/")
        # Store the key privately. Never expose it in repr, log lines, or error messages.
        self._api_key = api_key

        self._owned_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            base_url=self._api_url,
            timeout=timeout,
        )

        self.filings = AsyncFilingsAPI(self)

    # ------------------------------------------------------------------
    # Internal request helper
    # ------------------------------------------------------------------

    async def _get(
        self,
        path: str,
        params: dict[str, str | int | bool] | None = None,
    ) -> dict[str, object]:
        """Issue an async GET and return the parsed JSON envelope dict.

        Attaches the Bearer header when api_key is set.
        Raises the appropriate FineventaError subclass on any non-2xx status
        or transport failure. Never leaks the api_key.
        """
        headers: dict[str, str] = {}
        if self._api_key is not None:
            headers["Authorization"] = f"Bearer {self._api_key}"

        try:
            response = await self._http.get(path, params=params, headers=headers)
        except httpx.TimeoutException as exc:
            raise transport_error_to_fineventa(self._api_url) from exc
        except httpx.TransportError as exc:
            raise transport_error_to_fineventa(self._api_url) from exc

        if response.is_success:
            return parse_envelope(response, path)

        raise error_for_status(response)

    # ------------------------------------------------------------------
    # Top-level endpoints
    # ------------------------------------------------------------------

    async def health(self) -> Health:
        """Return the API health status.

        Maps to GET /v1/health. No auth header required (but it is sent
        harmlessly if api_key is set).
        """
        envelope = await self._get("/v1/health")
        return Health.model_validate(envelope)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def aclose(self) -> None:
        """Close the underlying async HTTP client if it was created internally."""
        if self._owned_client:
            await self._http.aclose()

    async def __aenter__(self) -> AsyncFineventaClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    # Ensure repr never leaks the api_key.
    def __repr__(self) -> str:
        masked = "***" if self._api_key else "None"
        return f"AsyncFineventaClient(api_url={self._api_url!r}, api_key={masked})"


# Re-export AuthError so callers that check isinstance(e, AuthError) can import
# it from fineventa.async_client without digging into fineventa.exceptions.
__all__ = [
    "AsyncFineventaClient",
    "AsyncFilingsAPI",
    "AuthError",
]
