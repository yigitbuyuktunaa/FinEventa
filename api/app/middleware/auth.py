"""API key authentication FastAPI dependency."""

from dataclasses import dataclass
from typing import Annotated, Final

from fastapi import Depends, Request, WebSocket
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repositories.api_keys import ApiKeyRepository
from app.db.repositories.users import UserRepository
from app.db.session import get_session
from app.exceptions import InvalidAPIKey
from app.utils.api_key_generation import KEY_PREFIX_LENGTH, LEGACY_PRODUCT_PREFIXES, PRODUCT_PREFIX
from app.utils.security import verify_api_key

# Authorization header parsing constants.
_BEARER_SCHEME: Final = "bearer"
# Aliases from api_key_generation to avoid constant drift.
_KEY_PREFIX_LENGTH: Final = KEY_PREFIX_LENGTH
# Generator uses "fev"; auth also accepts legacy "bdt" keys so existing
# self-hosted installs do not have to rotate keys immediately.
_PRODUCT_PREFIXES: Final = tuple(
    f"{prefix}_" for prefix in (PRODUCT_PREFIX, *sorted(LEGACY_PRODUCT_PREFIXES))
)
# Generous upper cap; current format is fev_{env}_{43 chars} = 52 chars.
# Rejects multi-megabyte tokens before .encode("utf-8") heap allocation.
_MAX_TOKEN_LENGTH: Final = 128
# _KEY_PREFIX_LENGTH is the prefix *slice* length, not the minimum full key
# length. However, any token shorter than the prefix slice cannot yield a valid
# prefix to look up, so the check is semantically correct.
_MIN_PLAUSIBLE_TOKEN_LENGTH: Final = KEY_PREFIX_LENGTH

# User status values that are allowed to make API calls.
_USER_STATUS_ACTIVE: Final = "active"


@dataclass(frozen=True, slots=True)
class AuthContext:
    """Scalar snapshot of auth state for the current request.

    Populated by require_api_key() and stored on request.state.auth.
    All fields are plain Python scalars -- no ORM instances.  This prevents
    DetachedInstanceError / MissingGreenlet if the session closes before
    the caller reads a field.

    tier comes from ApiKey.tier -- the authoritative source for rate limiting.
    """

    api_key_id: int
    key_prefix: str
    tier: str
    user_id: int
    user_email: str
    user_status: str


def _extract_bearer_token(authorization: str | None) -> str | None:
    """Parse 'Bearer <token>' from an Authorization header value.

    Scheme matching is case-insensitive.  Returns None on any malformed input
    rather than raising so the caller can emit a consistent 401.
    """
    if not authorization:
        return None
    parts = authorization.split(maxsplit=1)
    if len(parts) != 2:
        return None
    scheme, token = parts
    if scheme.lower() != _BEARER_SCHEME:
        return None
    token = token.strip()
    if not token:
        return None
    return token


async def authenticate_token(
    token: str | None,
    session: AsyncSession,
) -> AuthContext:
    """Verify an API key token and return an AuthContext on success.

    This is the token-verification core, decoupled from HTTP or WebSocket
    transport.  Both require_api_key (HTTP) and authenticate_websocket (WS)
    delegate here.

    Flow:
    1. Reject tokens that cannot possibly match (format guard, avoids bcrypt).
    2. Look up the API key row by prefix (repo already filters status + expiry).
    3. Verify the full token against the stored bcrypt hash.
    4. Fetch the owning user; reject if suspended.
    5. Stamp last_used_at and commit.
    6. Return an AuthContext built from scalar fields only.

    Raises:
        InvalidAPIKey: on any failure (missing, malformed, wrong hash, etc.).
            Uniform exception type avoids information leakage.
    """
    if token is None:
        raise InvalidAPIKey()

    # DoS guard: reject oversized tokens before any heap-heavy operation.
    if len(token) > _MAX_TOKEN_LENGTH:
        raise InvalidAPIKey()

    # Format guard: skip the DB round-trip for keys that cannot match.
    if not token.startswith(_PRODUCT_PREFIXES) or len(token) < _MIN_PLAUSIBLE_TOKEN_LENGTH:
        raise InvalidAPIKey()

    key_prefix = token[:_KEY_PREFIX_LENGTH]

    api_key_repo = ApiKeyRepository(session)
    api_key = await api_key_repo.get_by_prefix(key_prefix)
    if api_key is None:
        raise InvalidAPIKey()

    if not verify_api_key(token, api_key.key_hash):
        raise InvalidAPIKey()

    user_repo = UserRepository(session)
    user = await user_repo.get_by_id(api_key.user_id)
    # None means a data integrity gap -- surface the same 401 to avoid leaking
    # whether the user row exists.
    if user is None:
        raise InvalidAPIKey()
    if user.status != _USER_STATUS_ACTIVE:
        raise InvalidAPIKey()

    # Stamp last_used_at then commit.  Sync call per architect decision (see docstring).
    await api_key_repo.update_last_used(api_key.id)
    await session.commit()

    return AuthContext(
        api_key_id=api_key.id,
        key_prefix=api_key.key_prefix,
        tier=api_key.tier,  # authoritative source for rate limiting
        user_id=user.id,
        user_email=user.email,
        user_status=user.status,
    )


async def require_api_key(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> AuthContext:
    """FastAPI dependency. Authenticates Authorization: Bearer <api_key>.

    Flow:
    1. Parse the Bearer token from the Authorization header.
    2. Delegate token verification to authenticate_token().
    3. Store the resulting AuthContext on request.state.auth and return it.

    Raises:
        InvalidAPIKey: 401 on any failure. The same exception type is used for
            missing, malformed, and incorrect keys to avoid information leakage.
    """
    token = _extract_bearer_token(request.headers.get("authorization"))
    ctx = await authenticate_token(token, session)
    request.state.auth = ctx
    return ctx


async def authenticate_websocket(
    websocket: WebSocket,
    session: AsyncSession,
) -> AuthContext | None:
    """Authenticate a WebSocket connection from header or query-param token.

    Tries Authorization: Bearer <token> first (programmatic clients), then
    falls back to ?api_key=<token> (browser clients cannot set custom headers
    on the WebSocket handshake).

    Returns:
        AuthContext on success, None on any auth failure.  The caller is
        responsible for closing the socket on None.
    """
    # Prefer the Authorization header; fall back to the api_key query param so
    # browser-based clients (which cannot set WS headers) can still authenticate.
    raw_header = websocket.headers.get("authorization")
    token = _extract_bearer_token(raw_header)
    if token is None:
        query_token = websocket.query_params.get("api_key")
        token = query_token or None

    try:
        return await authenticate_token(token, session)
    except InvalidAPIKey:
        return None
