"""Async engine and session factory."""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

engine = create_async_engine(
    settings.database_url,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    # A request that cannot get a connection in time fails fast with a 503
    # instead of queueing forever (see the handler in app/main.py).
    pool_timeout=settings.db_pool_timeout,
    pool_pre_ping=True,
    connect_args={"command_timeout": settings.db_command_timeout},
)

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with SessionLocal() as session:
        yield session
