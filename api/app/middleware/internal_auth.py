"""Internal admin token authentication helpers."""

import secrets
from typing import Annotated

from fastapi import Header

from app.config import get_settings
from app.exceptions import InvalidAPIKey, NotFoundError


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
    if not secrets.compare_digest(supplied, expected):
        raise InvalidAPIKey("Invalid or missing internal admin token.")
