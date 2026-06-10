"""Source adapter domain exceptions."""

from app.exceptions import FinEventaError


class SourceNotFoundError(FinEventaError):
    """Raised when a requested source name is not registered."""

    code = "source_not_found"
    http_status = 404

    def __init__(self, message: str = "The requested source is not registered.") -> None:
        super().__init__(message)


class AdapterDisabledError(FinEventaError):
    """Raised when a source adapter is requested but disabled via config flag."""

    code = "adapter_disabled"
    http_status = 503

    def __init__(self, message: str = "This source adapter is currently disabled.") -> None:
        super().__init__(message)
