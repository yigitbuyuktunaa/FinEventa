"""Synchronous HTTP client for the FinEventa REST API."""

from __future__ import annotations

from datetime import datetime
from types import TracebackType
from typing import TYPE_CHECKING

import httpx

from fineventa.config import DEFAULT_API_URL
from fineventa.exceptions import AuthError, FineventaError, error_for_status
from fineventa.models import Filing, FilingDetail, FilingsPage, Health, Pagination

if TYPE_CHECKING:
    # Module-level alias resolves 'list' to the builtin, not to FilingsAPI.list.
    # Used only for type annotations; no runtime cost.
    _DetailList = list[FilingDetail]


class FilingsAPI:
    """Namespace for filing-related endpoints, accessed as client.filings."""

    def __init__(self, client: FineventaClient) -> None:
        self._client = client

    def list(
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
        params: dict[str, str | int | bool] = {"limit": limit, "offset": offset}

        if source is not None:
            params["source"] = source
        if ticker is not None:
            params["ticker"] = ticker.upper()
        if filing_type is not None:
            params["filing_type"] = filing_type
        if category is not None:
            params["category"] = category
        if enrichment_status is not None:
            params["enrichment_status"] = enrichment_status
        if from_ is not None:
            params["from"] = _to_iso(from_)
        if to is not None:
            params["to"] = _to_iso(to)

        envelope = self._client._get("/v1/filings", params=params)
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

    def latest(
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
        params: dict[str, str | int | bool] = {
            "limit": limit,
            "include_pending": include_pending,
        }

        if source is not None:
            params["source"] = source
        if ticker is not None:
            params["ticker"] = ticker.upper()
        if category is not None:
            params["category"] = category

        envelope = self._client._get("/v1/filings/latest", params=params)
        raw_items = envelope.get("data")

        if not isinstance(raw_items, list):
            raise FineventaError("Unexpected response shape: 'data' is not a list.")

        return [FilingDetail.model_validate(item) for item in raw_items]

    def get(self, filing_id: int) -> FilingDetail:
        """Return full detail for a single filing by internal ID.

        Maps to GET /v1/filings/{filing_id}. Raises NotFoundError on 404.
        """
        envelope = self._client._get(f"/v1/filings/{filing_id}")
        raw_data = envelope.get("data")

        if not isinstance(raw_data, dict):
            raise FineventaError("Unexpected response shape: 'data' is not an object.")

        return FilingDetail.model_validate(raw_data)


class FineventaClient:
    """Synchronous typed client for the FinEventa REST API.

    Usage::

        client = FineventaClient(api_key="bdt_live_...")
        page = client.filings.list(ticker="AKBNK", limit=20)
        detail = client.filings.get(42)

    Supports context manager::

        with FineventaClient(api_key="...") as client:
            ...

    Pass ``http_client`` to inject a pre-built httpx.Client (useful in tests).
    When injected, the SDK does not close it on exit.
    """

    def __init__(
        self,
        api_url: str = DEFAULT_API_URL,
        api_key: str | None = None,
        timeout: float = 30.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._api_url = api_url.rstrip("/")
        # Store the key privately. Never expose it in repr, log lines, or error messages.
        self._api_key = api_key

        self._owned_client = http_client is None
        self._http = http_client or httpx.Client(
            base_url=self._api_url,
            timeout=timeout,
        )

        self.filings = FilingsAPI(self)

    # ------------------------------------------------------------------
    # Internal request helper
    # ------------------------------------------------------------------

    def _get(
        self,
        path: str,
        params: dict[str, str | int | bool] | None = None,
    ) -> dict[str, object]:
        """Issue a GET and return the parsed JSON envelope dict.

        Attaches the Bearer header when api_key is set.
        Raises the appropriate FineventaError subclass on any non-2xx status
        or transport failure. Never leaks the api_key.
        """
        headers: dict[str, str] = {}
        if self._api_key is not None:
            headers["Authorization"] = f"Bearer {self._api_key}"

        try:
            response = self._http.get(path, params=params, headers=headers)
        except httpx.TimeoutException as exc:
            raise FineventaError(
                f"Could not reach FinEventa API at {self._api_url}. Is it running?"
            ) from exc
        except httpx.TransportError as exc:
            raise FineventaError(
                f"Could not reach FinEventa API at {self._api_url}. Is it running?"
            ) from exc

        if response.is_success:
            return self._parse_envelope(response, path)

        raise error_for_status(response)

    @staticmethod
    def _parse_envelope(response: httpx.Response, path: str) -> dict[str, object]:
        """Parse a 2xx response body as a JSON envelope dict."""
        try:
            payload: object = response.json()
        except (ValueError, httpx.DecodingError) as exc:
            raise FineventaError(f"FinEventa API returned malformed JSON for {path}.") from exc

        if not isinstance(payload, dict):
            raise FineventaError(f"Unexpected response shape from FinEventa API: {path}.")

        return payload

    # ------------------------------------------------------------------
    # Top-level endpoints
    # ------------------------------------------------------------------

    def health(self) -> Health:
        """Return the API health status.

        Maps to GET /v1/health. No auth header required (but it is sent
        harmlessly if api_key is set).
        """
        envelope = self._get("/v1/health")
        return Health.model_validate(envelope)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close the underlying HTTP client if it was created internally."""
        if self._owned_client:
            self._http.close()

    def __enter__(self) -> FineventaClient:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    # Ensure repr never leaks the api_key.
    def __repr__(self) -> str:
        masked = "***" if self._api_key else "None"
        return f"FineventaClient(api_url={self._api_url!r}, api_key={masked})"


# ------------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------------


def _to_iso(value: str | datetime) -> str:
    """Convert a datetime or an already-formatted string to an ISO 8601 string."""
    if isinstance(value, datetime):
        return value.isoformat()
    return value


# Re-export AuthError so callers that check isinstance(e, AuthError) can import
# it from fineventa.client without digging into fineventa.exceptions.
__all__ = [
    "FineventaClient",
    "FilingsAPI",
    "AuthError",
]
