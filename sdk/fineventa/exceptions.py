"""SDK exception hierarchy and the error_for_status factory."""

from __future__ import annotations

import httpx


class FineventaError(Exception):
    """Base exception raised by FineventaClient on non-2xx responses or transport failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        self.message = message
        self.status_code = status_code
        self.code = code
        super().__init__(message)


class AuthError(FineventaError):
    """Raised on HTTP 401."""


class NotFoundError(FineventaError):
    """Raised on HTTP 404."""


class ValidationError(FineventaError):
    """Raised on HTTP 400 (request validation failures from the server)."""


class RateLimitError(FineventaError):
    """Raised on HTTP 429."""


class ServerError(FineventaError):
    """Raised on HTTP 5xx."""


def _extract_error_envelope(response: httpx.Response) -> tuple[str | None, str | None]:
    """Return (code, message) from the JSON error envelope when present.

    Returns (None, None) if the body cannot be parsed or does not follow
    {"error": {"code": ..., "message": ...}}.
    """
    try:
        body: object = response.json()
    except Exception:  # noqa: BLE001
        return None, None

    if not isinstance(body, dict):
        return None, None

    error_block = body.get("error")
    if not isinstance(error_block, dict):
        return None, None

    raw_code = error_block.get("code")
    raw_message = error_block.get("message")
    code = raw_code if isinstance(raw_code, str) else None
    message = raw_message if isinstance(raw_message, str) else None
    return code, message


def error_for_status(response: httpx.Response) -> FineventaError:
    """Map an HTTP error response to the most specific FineventaError subclass.

    Pulls code/message from the JSON error envelope when present. The raw
    api_key is never included in any message produced here.
    """
    status = response.status_code
    env_code, env_message = _extract_error_envelope(response)

    def _msg(default: str) -> str:
        return env_message if env_message else default

    if status == 400:
        return ValidationError(
            _msg("Bad request."),
            status_code=status,
            code=env_code,
        )
    if status == 401:
        return AuthError(
            _msg("Authentication failed. Check your API key."),
            status_code=status,
            code=env_code,
        )
    if status == 404:
        return NotFoundError(
            _msg("Resource not found."),
            status_code=status,
            code=env_code,
        )
    if status == 429:
        return RateLimitError(
            _msg("Rate limit exceeded. Retry later."),
            status_code=status,
            code=env_code,
        )
    if status >= 500:
        return ServerError(
            _msg(f"Server error ({status})."),
            status_code=status,
            code=env_code,
        )
    # Unexpected non-2xx (e.g. 3xx without redirect follow).
    return FineventaError(
        _msg(f"Unexpected HTTP {status}."),
        status_code=status,
        code=env_code,
    )
