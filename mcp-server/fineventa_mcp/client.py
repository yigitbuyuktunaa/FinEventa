"""Thin async httpx wrapper for the FinEventa REST API."""

from __future__ import annotations

import contextlib
from types import TracebackType

import httpx

from fineventa_mcp.config import Config

# Sentinel used when retry_after_seconds is absent from both body and header.
_DEFAULT_RETRY_AFTER_SECONDS = 30


class FineventaError(Exception):
    """User-facing error raised by FineventaClient on non-2xx responses or network failures."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class FineventaClient:
    """Async HTTP client that wraps the FinEventa REST API.

    Constructed with a Config (or bare base_url + api_key + optional injected
    httpx.AsyncClient for testing). Holds the Authorization header and a 30s
    timeout on every request.
    """

    def __init__(
        self,
        config: Config | None = None,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if config is not None:
            resolved_base = config.api_url
            resolved_key = config.api_key
        elif base_url is not None and api_key is not None:
            resolved_base = base_url.rstrip("/")
            resolved_key = api_key
        else:
            raise ValueError("Provide either a Config or both base_url and api_key.")

        self._base_url = resolved_base
        # Keep the key private; never expose it in repr or error messages.
        self._auth_header = f"Bearer {resolved_key}"

        self._owned_client = http_client is None
        # The Authorization header is attached per-request in _raw_get so that an
        # injected test client (which is built without default headers) authenticates
        # identically to an owned client. Do not also set it on the constructor here,
        # to keep a single source of truth.
        self._http = http_client or httpx.AsyncClient(
            base_url=self._base_url,
            timeout=30.0,
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _raw_get(
        self, path: str, params: dict[str, str | int | bool] | None = None
    ) -> httpx.Response:
        """Issue the GET, mapping network failures to a friendly FineventaError.

        Centralises the timeout/transport handling shared by get() and
        get_enrichment(). Never leaks the API key.
        """
        try:
            return await self._http.get(
                path,
                params=params,
                headers={"Authorization": self._auth_header},
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise FineventaError(
                f"Could not reach FinEventa API at {self._base_url}. Is it running?"
            ) from exc

    @staticmethod
    def _parse_envelope(response: httpx.Response, path: str) -> dict[str, object]:
        """Parse a 200 response body into an envelope dict.

        Raises FineventaError (not a raw JSONDecodeError) when the API returns
        malformed JSON or a non-object top level, so the MCP caller always gets
        a clean user-facing message.
        """
        try:
            payload: object = response.json()
        except (ValueError, httpx.DecodingError) as exc:
            raise FineventaError(
                f"FinEventa API returned malformed JSON for {path}."
            ) from exc
        if not isinstance(payload, dict):
            raise FineventaError(f"Unexpected response shape from FinEventa API: {path}.")
        return payload

    def _raise_for_error_status(self, response: httpx.Response, path: str) -> None:
        """Map well-known non-2xx status codes to FineventaError.

        Called by both get() and get_enrichment() so that error-message
        wording stays consistent and lives in one place.
        Raises FineventaError for every status this method handles.
        Does nothing for statuses the caller wants to handle itself (e.g. 202, 502).
        """
        if response.status_code == 401:
            raise FineventaError("Authentication failed. Check FINEVENTA_API_KEY.")
        if response.status_code == 404:
            raise FineventaError(f"Not found: {path}.")
        if response.status_code == 429:
            raise FineventaError("Rate limit exceeded for your tier. Retry later.")

    def _raise_for_generic_error(self, response: httpx.Response, path: str) -> None:
        """Raise FineventaError for any unexpected non-2xx status.

        Used after all well-known statuses have already been handled.
        """
        # Generic 4xx/5xx -- do not include response body as it may contain sensitive data.
        raise FineventaError(f"FinEventa API returned {response.status_code} for {path}.")

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    async def get(
        self, path: str, params: dict[str, str | int | bool] | None = None
    ) -> dict[str, object]:
        """Send a GET request and return the parsed JSON envelope dict.

        Raises FineventaError with a plain user-facing message on any
        non-200 status or network failure. Never leaks the API key.
        """
        response = await self._raw_get(path, params)

        if response.status_code == 200:
            return self._parse_envelope(response, path)

        self._raise_for_error_status(response, path)
        self._raise_for_generic_error(response, path)
        # Unreachable; _raise_for_generic_error always raises. Satisfies mypy.
        raise AssertionError("unreachable")  # pragma: no cover

    async def get_enrichment(self, path: str) -> dict[str, object]:
        """GET an AI-enrichment endpoint that uses 200/202/502 to signal state.

        Unlike get(), this method treats 202 and 502 as valid enrichment states
        rather than errors. The caller receives a tagged dict that the model can
        inspect to decide whether to display a result, tell the user to retry, or
        surface a failure message.

        Returns a tagged dict:
          - 200 (done):    {"status": "done", "result": <envelope data>}
          - 202 (pending): {"status": "pending", "retry_after_seconds": int, "message": str}
          - 502 (failed):  {"status": "failed", "message": "AI enrichment failed for this filing."}

        Raises FineventaError for 401, 404, 429, and network errors, exactly as
        get() does.
        """
        response = await self._raw_get(path)

        if response.status_code == 200:
            envelope = self._parse_envelope(response, path)
            if "data" not in envelope:
                raise FineventaError(f"Unexpected response shape from FinEventa API: {path}.")
            return {"status": "done", "result": envelope["data"]}

        if response.status_code == 202:
            return self._parse_pending_response(response)

        if response.status_code == 502:
            return {"status": "failed", "message": "AI enrichment failed for this filing."}

        if response.status_code == 401:
            raise FineventaError("Authentication failed. Check FINEVENTA_API_KEY.")
        if response.status_code == 404:
            # More specific than the generic get() 404: the caller asked for a filing.
            raise FineventaError("Filing not found.")
        if response.status_code == 429:
            raise FineventaError("Rate limit exceeded for your tier. Retry later.")
        self._raise_for_generic_error(response, path)
        # Unreachable; satisfies mypy.
        raise AssertionError("unreachable")  # pragma: no cover

    # ------------------------------------------------------------------
    # Internal parsing helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_pending_response(response: httpx.Response) -> dict[str, object]:
        """Extract retry_after_seconds and message from a 202 response.

        Priority for retry_after_seconds:
          1. Body envelope data field ``retry_after_seconds`` (int).
          2. ``Retry-After`` response header (int seconds).
          3. Hard-coded default of 30.
        """
        retry_after: int = _DEFAULT_RETRY_AFTER_SECONDS
        body_provided = False
        message: str = "Enrichment is in progress. Try again shortly."

        try:
            body: dict[str, object] = response.json()
            data = body.get("data")
            if isinstance(data, dict):
                body_retry = data.get("retry_after_seconds")
                if isinstance(body_retry, int):
                    retry_after = body_retry
                    body_provided = True
                body_message = data.get("message")
                if isinstance(body_message, str) and body_message:
                    message = body_message
        except Exception:  # noqa: BLE001
            # Malformed body; fall through to header check.
            pass

        # Fall back to header only when the body did not carry a value.
        if not body_provided:
            header_value = response.headers.get("Retry-After")
            if header_value is not None:
                with contextlib.suppress(ValueError):
                    retry_after = int(header_value)

        return {
            "status": "pending",
            "retry_after_seconds": retry_after,
            "message": message,
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def aclose(self) -> None:
        """Close the underlying HTTP client if it was created internally."""
        if self._owned_client:
            await self._http.aclose()

    async def __aenter__(self) -> FineventaClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()
