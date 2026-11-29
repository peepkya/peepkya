from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


def build_engine(database_url: str, *, echo: bool = False) -> AsyncEngine:
    if not database_url.strip():
        raise ValueError("A database URL is required.")
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace(
            "postgresql://",
            "postgresql+asyncpg://",
            1,
        )
    return create_async_engine(database_url, echo=echo, pool_pre_ping=True)


def build_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def session_scope(
    factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with factory() as session:
        yield session


async def create_schema_for_tests(engine: AsyncEngine) -> None:
    """Create metadata for isolated tests; production schema changes use Alembic."""
    from src.models.db import Base as ModelBase  # noqa: PLC0415

    async with engine.begin() as connection:
        await connection.run_sync(ModelBase.metadata.create_all)


def _register_models() -> None:
    """Import mapped classes so declarative metadata is complete."""
    from src.models import db  # noqa: F401, PLC0415
    from src.models import consent  # noqa: F401, PLC0415


_register_models()
