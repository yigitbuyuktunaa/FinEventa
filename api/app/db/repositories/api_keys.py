"""Repository for ApiKey model.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.
"""

from datetime import UTC, datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ApiKey

# Status constants -- must match the DB CHECK constraint on api_keys.status.
API_KEY_STATUS_ACTIVE = "active"
API_KEY_STATUS_REVOKED = "revoked"


class ApiKeyRepository:
    """Data access layer for the api_keys table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        user_id: int,
        key_prefix: str,
        key_hash: str,
        name: str,
        tier: str,
        expires_at: datetime | None = None,
    ) -> ApiKey:
        """Insert a new API key row and return it with the generated id.

        key_prefix must be the first 16 characters of the raw (plaintext) key.
        key_hash must be the bcrypt hash of the full raw key.

        The caller must commit the session.
        """
        api_key = ApiKey(
            user_id=user_id,
            key_prefix=key_prefix,
            key_hash=key_hash,
            name=name,
            tier=tier,
            expires_at=expires_at,
        )
        self._session.add(api_key)
        await self._session.flush()
        await self._session.refresh(api_key)
        return api_key

    async def get_by_id(self, api_key_id: int) -> ApiKey | None:
        """Return the ApiKey with the given primary key, or None."""
        stmt = select(ApiKey).where(ApiKey.id == api_key_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_prefix(self, key_prefix: str) -> ApiKey | None:
        """Return the active, non-expired ApiKey matching the given prefix, or None.

        Only returns keys with status='active' that have not passed their
        expires_at deadline.  Revoked and expired keys are invisible to the
        auth middleware -- callers receive the same 401 as for an unknown prefix.
        """
        stmt = select(ApiKey).where(
            ApiKey.key_prefix == key_prefix,
            ApiKey.status == API_KEY_STATUS_ACTIVE,
            or_(ApiKey.expires_at.is_(None), ApiKey.expires_at > func.now()),
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_user(self, user_id: int) -> list[ApiKey]:
        """Return all API keys for the given user, including revoked ones.

        Revoked keys are included so the user's UI can show a full key history.
        Ordered by created_at DESC (newest first).
        """
        stmt = select(ApiKey).where(ApiKey.user_id == user_id).order_by(ApiKey.created_at.desc())
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def revoke(self, api_key_id: int) -> None:
        """Set status='revoked' on the given API key.

        Idempotent: revoking an already-revoked key is a no-op at the DB level.
        The caller must commit the session.
        """
        stmt = update(ApiKey).where(ApiKey.id == api_key_id).values(status=API_KEY_STATUS_REVOKED)
        await self._session.execute(stmt)

    async def update_last_used(self, api_key_id: int) -> None:
        """Stamp last_used_at with the current UTC time.

        The caller must commit the session.
        """
        stmt = (
            update(ApiKey)
            .where(ApiKey.id == api_key_id)
            .values(last_used_at=datetime.now(UTC).replace(tzinfo=None))
        )
        await self._session.execute(stmt)
