"""Thin async httpx wrapper for the FinEventa REST API."""

from __future__ import annotations

from types import TracebackType

import httpx

from fineventa_mcp.config import Config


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
        self._http = http_client or httpx.AsyncClient(
            base_url=self._base_url,
            headers={"Authorization": self._auth_header},
            timeout=30.0,
        )

    async def get(
        self, path: str, params: dict[str, str | int | bool] | None = None
    ) -> dict[str, object]:
        """Send a GET request and return the parsed JSON envelope dict.

        Raises FineventaError with a plain user-facing message on any
        non-200 status or network failure. Never leaks the API key.
        """
        try:
            response = await self._http.get(
                path,
                params=params,
                headers={"Authorization": self._auth_header},
            )
        except httpx.TimeoutException as exc:
            raise FineventaError(
                f"Could not reach FinEventa API at {self._base_url}. Is it running?"
            ) from exc
        except httpx.TransportError as exc:
            raise FineventaError(
                f"Could not reach FinEventa API at {self._base_url}. Is it running?"
            ) from exc

        if response.status_code == 200:
            result: dict[str, object] = response.json()
            return result
        if response.status_code == 401:
            raise FineventaError("Authentication failed. Check FINEVENTA_API_KEY.")
        if response.status_code == 404:
            raise FineventaError(f"Not found: {path}.")
        if response.status_code == 429:
            raise FineventaError("Rate limit exceeded for your tier. Retry later.")
        # Generic 4xx/5xx -- do not include response body as it may contain sensitive data.
        raise FineventaError(f"FinEventa API returned {response.status_code} for {path}.")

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
