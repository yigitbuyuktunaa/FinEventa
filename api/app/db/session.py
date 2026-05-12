"""Async SQLAlchemy session factory.

Usage (dependency injection in FastAPI routers):

    from typing import AsyncGenerator, Annotated
    from fastapi import Depends
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.db.session import get_session

    SessionDep = Annotated[AsyncSession, Depends(get_session)]

    @router.get("/example")
    async def example(session: SessionDep) -> dict[str, str]:
        ...
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

# TODO(backend-dev): engine is created here with sensible defaults.
# Pool size and overflow can be tuned via environment variables in Sprint 1.
_settings = get_settings()

engine = create_async_engine(
    _settings.DATABASE_URL,
    echo=_settings.DEBUG,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
)

AsyncSessionFactory: async_sessionmaker[AsyncSession] = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
    autocommit=False,
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async DB session, rolling back on unhandled exceptions.

    This is a FastAPI dependency.  The session is closed automatically
    after the request completes.
    """
    async with AsyncSessionFactory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
