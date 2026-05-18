"""Internal admin token authentication helpers."""

import secrets
from typing import Annotated, Final

from fastapi import Header

from app.config import get_settings
from app.exceptions import InvalidAPIKey, NotFoundError

# Length cap defense-in-depth: legitimate tokens are 32+ random bytes, but we
# accept up to 256 to leave headroom. Anything longer is rejected before
# secrets.compare_digest sees it -- no oracle, no allocation pressure.
_MAX_TOKEN_LENGTH: Final[int] = 256


async def require_internal_admin_token(
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    """Validate the internal admin Bearer token.

    If INTERNAL_ADMIN_TOKEN is not configured, internal endpoints behave as
    not found so deployments do not reveal the operational surface area.
    """
    settings = get_settings()
    expected = settings.INTERNAL_ADMIN_TOKEN
    if not expected:
        raise NotFoundError("The requested resource was not found.")
    if authorization is None or not authorization.startswith("Bearer "):
        raise InvalidAPIKey("Invalid or missing internal admin token.")
    supplied = authorization.removeprefix("Bearer ").strip()
    if len(supplied) > _MAX_TOKEN_LENGTH:
        raise InvalidAPIKey("Invalid or missing internal admin token.")
    if not secrets.compare_digest(supplied, expected):
        raise InvalidAPIKey("Invalid or missing internal admin token.")
