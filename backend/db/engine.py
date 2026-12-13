"""Async SQLAlchemy SQLite engine configured with WAL mode."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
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

_SQLITE_COLUMN_MIGRATIONS: dict[str, tuple[tuple[str, str], ...]] = {
    "matches": (
        ("home_score", "INTEGER"),
        ("away_score", "INTEGER"),
        ("round_scores_json", "TEXT DEFAULT '{}'"),
        ("archived_predictions_json", "TEXT DEFAULT '[]'"),
        ("settlement_results_json", "TEXT DEFAULT '{}'"),
        ("result_synced_at", "DATETIME"),
    ),
    "market_snapshots": (
        ("is_opening", "BOOLEAN DEFAULT 0"),
        ("is_closing", "BOOLEAN DEFAULT 0"),
    ),
    "bet_ledger": (
        ("market_type", "VARCHAR(64) DEFAULT ''"),
        ("market_category", "VARCHAR(32) DEFAULT 'main'"),
        ("source", "VARCHAR(16) DEFAULT 'manual'"),
        ("closing_odds", "FLOAT"),
        ("closing_devig_prob", "FLOAT"),
        ("clv_pct", "FLOAT"),
        ("implied_prob_devig_at_bet", "FLOAT"),
        ("overround_pct_at_bet", "FLOAT"),
    ),
    "auto_bet_decisions": (
        ("market_id", "VARCHAR(64) DEFAULT ''"),
        ("selection_id", "VARCHAR(64) DEFAULT ''"),
        ("win_prob", "FLOAT"),
        ("ev_pct", "FLOAT"),
        ("reason_code", "VARCHAR(32) DEFAULT ''"),
    ),
}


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


async def _run_sqlite_migrations(conn: AsyncConnection) -> None:
    for table_name, columns in _SQLITE_COLUMN_MIGRATIONS.items():
        res = await conn.execute(text(f"PRAGMA table_info({table_name})"))
        existing = {row[1] for row in res.fetchall()}
        if not existing:
            continue
        for col_name, col_ddl in columns:
            if col_name not in existing:
                await conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}"))


async def init_db(db_path: Path | None = None) -> None:
    engine = get_engine(db_path)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _run_sqlite_migrations(conn)
        await conn.execute(text("PRAGMA journal_mode=WAL;"))


def backup_sqlite_db(
    db_path: Path | None = None,
    backups_dir: Path | None = None,
    keep_days: int = 7,
) -> dict[str, Any]:
    source_path = (db_path or _active_db_path or get_settings().db_path).resolve()
    if not source_path.exists():
        raise FileNotFoundError(f"SQLite database not found: {source_path}")

    target_dir = (backups_dir or (source_path.parent / "backups")).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    base_name = f"raybet_backup_{now.strftime('%Y%m%d_%H%M%S')}"
    dest_path = target_dir / f"{base_name}.sqlite3"
    if dest_path.exists():
        dest_path = target_dir / f"{base_name}_{now.strftime('%f')}.sqlite3"

    src_conn = sqlite3.connect(str(source_path), timeout=10.0)
    try:
        src_conn.execute("PRAGMA optimize;")
        dst_conn = sqlite3.connect(str(dest_path))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()

    pruned = 0
    if keep_days > 0:
        cutoff_ts = (now - timedelta(days=keep_days)).timestamp()
        for f in target_dir.glob("raybet_backup_*.sqlite3"):
            if f.resolve() == dest_path.resolve():
                continue
            try:
                if f.stat().st_mtime < cutoff_ts:
                    f.unlink()
                    pruned += 1
            except OSError:
                pass

    return {
        "ok": True,
        "backup_path": str(dest_path),
        "filename": dest_path.name,
        "size_bytes": dest_path.stat().st_size,
        "pruned_count": pruned,
        "created_at": now.isoformat().replace("+00:00", "Z"),
        "message": f"Đã sao lưu SQLite thành công ({dest_path.name})",
    }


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
