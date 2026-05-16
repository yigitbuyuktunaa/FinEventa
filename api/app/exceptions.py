"""Domain exceptions for BorsaData API.

All exceptions derive from BorsaDataError and carry an HTTP status code
plus a machine-readable error code.  The global exception handler in
middleware/error_handler.py converts these into the standard JSON envelope.
"""


class BorsaDataError(Exception):
    """Base exception for all domain errors.

    Subclasses can attach response headers via the `headers` attribute; the
    global error handler copies them onto the JSONResponse before returning.
    This is how RateLimitExceeded surfaces X-RateLimit-* and Retry-After.
    """

    code: str = "internal_error"
    http_status: int = 500

    def __init__(
        self,
        message: str = "An internal error occurred.",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.message = message
        self.headers = headers
        super().__init__(message)


class NotFoundError(BorsaDataError):
    """Raised when a requested resource does not exist."""

    code = "not_found"
    http_status = 404

    def __init__(self, message: str = "The requested resource was not found.") -> None:
        super().__init__(message)


class RateLimitExceeded(BorsaDataError):
    """Raised when a caller exceeds their tier's rate limit."""

    code = "rate_limit_exceeded"
    http_status = 429

    def __init__(
        self,
        message: str = "Rate limit exceeded. Please slow down.",
        retry_after: int | None = None,
        rate_limit_headers: dict[str, str] | None = None,
    ) -> None:
        merged: dict[str, str] = dict(rate_limit_headers or {})
        if retry_after is not None:
            merged["Retry-After"] = str(retry_after)
        super().__init__(message, headers=merged or None)
        self.retry_after = retry_after


class InvalidAPIKey(BorsaDataError):
    """Raised when an API key is missing, malformed, or revoked."""

    code = "invalid_api_key"
    http_status = 401

    def __init__(self, message: str = "Invalid or missing API key.") -> None:
        super().__init__(message)


class ForbiddenError(BorsaDataError):
    """Raised when the caller is authenticated but lacks permission."""

    code = "forbidden"
    http_status = 403

    def __init__(
        self, message: str = "You do not have permission to access this resource."
    ) -> None:
        super().__init__(message)


class InvalidWebhookSignature(BorsaDataError):
    """Raised when a Stripe webhook signature verification fails."""

    code = "invalid_webhook_signature"
    http_status = 400

    def __init__(self, message: str = "Webhook signature verification failed.") -> None:
        super().__init__(message)


class ValidationError(BorsaDataError):
    """Raised for request payload validation failures not caught by Pydantic."""

    code = "invalid_request"
    http_status = 400

    def __init__(self, message: str = "Invalid request.") -> None:
        super().__init__(message)


class ConflictError(BorsaDataError):
    """Raised when a resource already exists or a state conflict is detected."""

    code = "conflict"
    http_status = 409

    def __init__(self, message: str = "Resource conflict.") -> None:
        super().__init__(message)


class UpstreamError(BorsaDataError):
    """Raised when an upstream dependency (KAP, AI provider) returns an error."""

    code = "upstream_error"
    http_status = 502

    def __init__(self, message: str = "An upstream service returned an error.") -> None:
        super().__init__(message)


class ServiceUnavailableError(BorsaDataError):
    """Raised during planned downtime or when the service is temporarily unavailable."""

    code = "service_unavailable"
    http_status = 503

    def __init__(self, message: str = "Service temporarily unavailable.") -> None:
        super().__init__(message)


class MissingAPIKeyError(BorsaDataError):
    """Raised when a required AI provider API key is not configured."""

    code = "missing_api_key"
    http_status = 503

    def __init__(self, message: str = "AI provider API key is not configured.") -> None:
        super().__init__(message)


class AIParseError(BorsaDataError):
    """Raised when an AI provider response cannot be parsed into the expected schema."""

    code = "ai_parse_error"
    http_status = 502

    def __init__(self, message: str = "Failed to parse AI provider response.") -> None:
        super().__init__(message)


class AIUpstreamError(BorsaDataError):
    """Raised when an AI provider returns an unexpected error after retries."""

    code = "ai_upstream_error"
    http_status = 502

    def __init__(self, message: str = "AI provider returned an error.") -> None:
        super().__init__(message)
