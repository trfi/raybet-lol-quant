"""Async SQLAlchemy SQLite engine configured with WAL mode."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from backend.config import get_settings
from backend.db.models import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None
_active_db_path: Path | None = None


def _configure_sqlite_pragma(dbapi_conn, _connection_record) -> None:
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA busy_timeout=5000;")
    cursor.close()


def get_engine(db_path: Path | None = None) -> AsyncEngine:
    global _engine, _session_factory, _active_db_path
    target = (db_path or get_settings().db_path).resolve()
    if _engine is not None and _active_db_path == target:
        return _engine

    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"sqlite+aiosqlite:///{target.as_posix()}"
    engine = create_async_engine(url, echo=False, future=True)
    event.listen(engine.sync_engine, "connect", _configure_sqlite_pragma)

    _engine = engine
    _active_db_path = target
    _session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    return engine


async def init_db(db_path: Path | None = None) -> None:
    engine = get_engine(db_path)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("PRAGMA journal_mode=WAL;"))


async def close_db() -> None:
    global _engine, _session_factory, _active_db_path
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
    _active_db_path = None


@asynccontextmanager
async def get_session(db_path: Path | None = None) -> AsyncIterator[AsyncSession]:
    if _session_factory is None or (db_path is not None and _active_db_path != db_path.resolve()):
        get_engine(db_path)
    assert _session_factory is not None
    async with _session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
