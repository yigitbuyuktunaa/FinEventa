"""Repository for User model.

All methods are async and use SQLAlchemy 2.0 Core/ORM style.
No session.commit() here -- callers (service or router) own the transaction.
"""

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, _utcnow


class UserRepository:
    """Data access layer for the users table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(self, email: str, hashed_password: str) -> User:
        """Insert a new user row and return it with the generated id.

        The caller must commit the session.
        """
        user = User(email=email, hashed_password=hashed_password)
        self._session.add(user)
        await self._session.flush()
        await self._session.refresh(user)
        return user

    async def get_by_id(self, user_id: int) -> User | None:
        """Return the User with the given primary key, or None."""
        stmt = select(User).where(User.id == user_id)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """Return the User with the given email address, or None."""
        stmt = select(User).where(User.email == email)
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def update_last_login(self, user_id: int) -> None:
        """Set ``last_login_at`` to the current UTC time.

        Single-statement update; no SELECT round-trip. Safe to call on the login
        hot path. Silently no-ops if ``user_id`` does not exist (the auth layer
        should have already verified the user before reaching here).
        """
        stmt = update(User).where(User.id == user_id).values(last_login_at=_utcnow())
        await self._session.execute(stmt)
