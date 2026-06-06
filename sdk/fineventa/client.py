"""Synchronous HTTP client for the FinEventa REST API."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import datetime
from types import TracebackType

import httpx
import websockets.sync.client
from websockets.exceptions import ConnectionClosed
from websockets.frames import CloseCode

from fineventa._http import (
    _parse_stream_message,
    build_filings_latest_params,
    build_filings_list_params,
    parse_envelope,
    to_ws_url,
    transport_error_to_fineventa,
)
from fineventa.config import DEFAULT_API_URL
from fineventa.exceptions import AuthError, FineventaError, error_for_status
from fineventa.models import Filing, FilingDetail, FilingsPage, Health, Pagination

# WebSocket path for the streaming endpoint.
_STREAM_PATH = "/v1/stream/filings"

# Reconnect backoff constants.
_RECONNECT_INITIAL_DELAY: float = 1.0
_RECONNECT_BACKOFF_FACTOR: float = 2.0

# Module-level alias so the `latest` return annotation resolves `list` to the
# builtin (not FilingsAPI.list) for mypy, and stays resolvable at runtime for
# typing.get_type_hints / inspect introspection. Defined at module scope on
# purpose, not under TYPE_CHECKING.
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
        params = build_filings_latest_params(
            limit=limit,
            source=source,
            ticker=ticker,
            category=category,
            include_pending=include_pending,
        )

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

    def stream(
        self,
        *,
        source: str | None = None,
        ticker: str | None = None,
        reconnect: bool = True,
        max_reconnect_delay: float = 30.0,
    ) -> Iterator[Filing]:
        """Consume the real-time filings stream over WebSocket.

        Maps to WS /v1/stream/filings. Yields Filing objects as the server
        pushes them. Connected and heartbeat frames are consumed silently.

        Delivery is at-least-once on external_id. Deduplicate on
        filing.external_id in your consumer if you need exact-once semantics.

        On connection drop (with reconnect=True), reconnects with exponential
        backoff starting at 1 second, capped at max_reconnect_delay seconds.
        On WebSocket close code 1008 (policy violation / auth failure) raises
        AuthError immediately and does not reconnect.
        """
        params: dict[str, str] = {}
        if source is not None:
            params["source"] = source
        if ticker is not None:
            params["ticker"] = ticker.upper()

        url = to_ws_url(self._client._api_url, _STREAM_PATH, params)
        headers: dict[str, str] = {}
        if self._client._api_key is not None:
            headers["Authorization"] = f"Bearer {self._client._api_key}"

        delay = _RECONNECT_INITIAL_DELAY

        while True:
            try:
                with websockets.sync.client.connect(url, additional_headers=headers) as ws:
                    delay = _RECONNECT_INITIAL_DELAY  # reset on successful connect
                    for raw in ws:
                        if not isinstance(raw, str):
                            continue
                        filing = _parse_stream_message(raw)
                        if filing is not None:
                            yield filing
            except ConnectionClosed as exc:
                if exc.rcvd is not None and exc.rcvd.code == CloseCode.POLICY_VIOLATION:
                    raise AuthError(
                        "WebSocket connection rejected: authentication failed."
                    ) from exc
                # Any other close code -- treat as a transient drop.
                if not reconnect:
                    return
            except OSError:
                # Connection refused or network unreachable.
                if not reconnect:
                    return

            if not reconnect:
                return

            time.sleep(delay)
            delay = min(delay * _RECONNECT_BACKOFF_FACTOR, max_reconnect_delay)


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
            raise transport_error_to_fineventa(self._api_url) from exc
        except httpx.TransportError as exc:
            raise transport_error_to_fineventa(self._api_url) from exc

        if response.is_success:
            return parse_envelope(response, path)

        raise error_for_status(response)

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


# Re-export AuthError so callers that check isinstance(e, AuthError) can import
# it from fineventa.client without digging into fineventa.exceptions.
__all__ = [
    "FineventaClient",
    "FilingsAPI",
    "AuthError",
]
