"""Tests for Config JSON Export/Import and SQLite Backup Download/Restore."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.main import create_app
from backend.config import PERSISTED_SETTING_KEYS, get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.repository import load_runtime_settings, upsert_match
from backend.scheduler.events import get_event_bus


@pytest_asyncio.fixture
async def sync_client(tmp_path: Path):
    from backend.proxy_pool import get_proxy_pool

    db_file = tmp_path / "sync_test.sqlite3"
    store = get_config_store()
    saved_state = {k: getattr(store.settings, k) for k in PERSISTED_SETTING_KEYS}
    old_db = store.settings.db_path
    old_pw = store.settings.dashboard_password
    old_dry = store.settings.dry_run_default

    store.settings.db_path = db_file
    store.settings.dashboard_password = ""
    store.settings.scheduler_enabled = False
    store.settings.allow_live_execution = False
    store.settings.auto_bet_enabled = False
    store.settings.auto_bet_mode = "dry_run"
    store.settings.proxy_url = ""
    store.settings.proxy_urls = []
    store.settings.proxy_enabled = False
    store.settings.telegram_bot_token = ""
    store.settings.telegram_commands_enabled = False
    store.settings.socketcluster_enabled = False
    get_proxy_pool().sync_proxies([])
    get_proxy_pool().reset()

    await close_db()
    await init_db(db_file)
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, tmp_path, db_file

    await close_db()
    get_event_bus().state.running = False
    store.settings.db_path = old_db
    store.settings.dashboard_password = old_pw
    store.settings.dry_run_default = old_dry
    for k, v in saved_state.items():
        setattr(store.settings, k, list(v) if isinstance(v, list) else v)
    get_proxy_pool().sync_proxies([])
    get_proxy_pool().reset()


@pytest.mark.asyncio
async def test_config_export_masks_secrets_and_import_safe_mode(sync_client):
    client, _, _ = sync_client
    store = get_config_store()

    # Configure local secrets and risky flags
    res_patch = await client.patch(
        "/api/config",
        json={
            "bankroll_k": 500.0,
            "snapshot_retention_days": 45,
            "proxy_url": "http://myuser:supersecret@192.0.2.10:8080",
            "proxy_enabled": True,
            "telegram_bot_token": "123456789:ABCDEF_SECRET_TOKEN",
            "telegram_chat_id": "-100999888",
            "allow_live_execution": True,
            "auto_bet_enabled": True,
            "auto_bet_mode": "live",
            "telegram_commands_enabled": True,
            "socketcluster_enabled": True,
        },
    )
    assert res_patch.status_code == 200

    # Export JSON config
    res_exp = await client.get("/api/system/config/export")
    assert res_exp.status_code == 200
    assert "attachment;" in res_exp.headers.get("content-disposition", "")
    assert ".json" in res_exp.headers.get("content-disposition", "")
    bundle = res_exp.json()
    assert bundle["schema_version"] == 1
    assert bundle["secrets_masked"] is True
    exported = bundle["settings"]
    assert exported["bankroll_k"] == 500.0
    assert exported["snapshot_retention_days"] == 45
    assert "supersecret" not in str(exported)
    assert "ABCDEF_SECRET_TOKEN" not in str(exported)
    assert "****" in exported["telegram_bot_token"]
    assert "****" in exported["proxy_url"]

    # Mutate settings locally, then import exported bundle with safe_mode=True
    await client.patch("/api/config", json={"bankroll_k": 150.0, "snapshot_retention_days": 10})
    exported["bankroll_k"] = 777.0
    res_imp = await client.post(
        "/api/system/config/import",
        json={"settings": exported, "safe_mode": True},
    )
    assert res_imp.status_code == 200
    body = res_imp.json()
    assert body["ok"] is True
    assert body["safe_mode"] is True
    assert body["config"]["bankroll_k"] == 777.0
    assert body["config"]["snapshot_retention_days"] == 45
    assert body["config"]["allow_live_execution"] is False
    assert body["config"]["auto_bet_enabled"] is False
    assert body["config"]["auto_bet_mode"] == "dry_run"
    assert body["config"]["telegram_commands_enabled"] is False
    assert body["config"]["socketcluster_enabled"] is False
    assert "allow_live_execution" in body["safe_overrides_applied"]
    assert "telegram_bot_token" in body["skipped_masked_secrets"]

    # Existing local secrets must be preserved (not overwritten with ****)
    assert store.settings.telegram_bot_token == "123456789:ABCDEF_SECRET_TOKEN"
    assert store.settings.proxy_url == "http://myuser:supersecret@192.0.2.10:8080"
    assert store.settings.dry_run_default is True

    # Import with safe_mode=False keeps live toggles from bundle
    res_imp_unsafe = await client.post(
        "/api/system/config/import",
        json={"settings": exported, "safe_mode": False},
    )
    assert res_imp_unsafe.status_code == 200
    unsafe_body = res_imp_unsafe.json()
    assert unsafe_body["safe_mode"] is False
    assert unsafe_body["config"]["allow_live_execution"] is True
    assert unsafe_body["config"]["auto_bet_enabled"] is True
    assert unsafe_body["config"]["auto_bet_mode"] == "live"
    assert store.settings.dry_run_default is True


@pytest.mark.asyncio
async def test_config_import_validation_errors(sync_client):
    client, _, _ = sync_client

    res_empty = await client.post("/api/system/config/import", json={"settings": {}, "safe_mode": True})
    assert res_empty.status_code == 400

    res_unknown = await client.post("/api/system/config/import", json={"settings": {"foo": "bar"}, "safe_mode": True})
    assert res_unknown.status_code == 400

    res_invalid = await client.post(
        "/api/system/config/import",
        json={"settings": {"kelly_fraction": 5.0}, "safe_mode": True},
    )
    assert res_invalid.status_code == 422


@pytest.mark.asyncio
async def test_sqlite_download_and_restore_roundtrip(sync_client):
    client, tmp_path, db_file = sync_client
    store = get_config_store()

    # Seed VPS-like state: a match + risky live settings
    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_vps_999",
                "tournament_name": "LCK Spring",
                "bo_type": 3,
                "status": "pre_match",
                "start_time": datetime.now(timezone.utc),
                "team_home": "T1",
                "team_away": "HLE",
                "market_count": 5,
                "data_reliability": 0.9,
            },
        )
    await client.patch(
        "/api/config",
        json={
            "bankroll_k": 888.0,
            "allow_live_execution": True,
            "auto_bet_enabled": True,
            "auto_bet_mode": "live",
            "telegram_commands_enabled": True,
            "socketcluster_enabled": True,
        },
    )

    # Download fresh SQLite online backup
    res_dl = await client.get("/api/system/backup/download")
    assert res_dl.status_code == 200
    assert "attachment;" in res_dl.headers.get("content-disposition", "")
    assert ".sqlite3" in res_dl.headers.get("content-disposition", "")
    backup_bytes = res_dl.content
    assert backup_bytes[:16] == b"SQLite format 3\x00"

    # Simulate different local DB state
    await client.patch("/api/config", json={"bankroll_k": 111.0, "allow_live_execution": False})
    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_local_only",
                "tournament_name": "Local Cup",
                "bo_type": 1,
                "status": "pre_match",
                "start_time": datetime.now(timezone.utc),
                "team_home": "AAA",
                "team_away": "BBB",
                "market_count": 1,
            },
        )

    # Restore VPS backup to local with safe_mode=True
    res_restore = await client.post(
        "/api/system/backup/restore?safe_mode=true",
        content=backup_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert res_restore.status_code == 200
    rbody = res_restore.json()
    assert rbody["ok"] is True
    assert rbody["safe_mode"] is True
    assert rbody["pre_restore_backup"]
    assert (db_file.parent / "backups" / rbody["pre_restore_backup"]).exists()
    assert rbody["tables_restored"]["matches"] == 1
    assert rbody["config"]["bankroll_k"] == 888.0
    assert rbody["config"]["allow_live_execution"] is False
    assert rbody["config"]["auto_bet_enabled"] is False
    assert rbody["config"]["auto_bet_mode"] == "dry_run"
    assert rbody["config"]["telegram_commands_enabled"] is False
    assert rbody["config"]["socketcluster_enabled"] is False

    # Verify restored DB actually has m_vps_999 (and not m_local_only) and safe settings persisted
    res_matches = await client.get("/api/matches")
    assert res_matches.status_code == 200
    match_ids = [m["match_id"] for m in res_matches.json()["items"]]
    assert "m_vps_999" in match_ids
    assert "m_local_only" not in match_ids

    async with get_session() as session:
        persisted = await load_runtime_settings(session)
        assert persisted["bankroll_k"] == 888.0
        assert persisted["allow_live_execution"] is False
        assert persisted["auto_bet_enabled"] is False
        assert persisted["auto_bet_mode"] == "dry_run"

    # Restore with safe_mode=False keeps VPS live toggles
    res_restore_raw = await client.post(
        "/api/system/backup/restore?safe_mode=false",
        content=backup_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert res_restore_raw.status_code == 200
    raw_body = res_restore_raw.json()
    assert raw_body["config"]["allow_live_execution"] is True
    assert raw_body["config"]["auto_bet_enabled"] is True
    assert raw_body["config"]["auto_bet_mode"] == "live"
    assert store.settings.dry_run_default is True


@pytest.mark.asyncio
async def test_sqlite_restore_rejects_invalid_and_busy_states(sync_client):
    client, tmp_path, _ = sync_client

    # Empty upload
    res_empty = await client.post("/api/system/backup/restore", content=b"")
    assert res_empty.status_code == 400

    # Non-SQLite payload
    res_bad = await client.post("/api/system/backup/restore", content=b"not a sqlite file at all")
    assert res_bad.status_code == 400

    # Valid SQLite file but unrelated schema (no Raybet tables)
    foreign_db = tmp_path / "foreign.sqlite3"
    conn = sqlite3.connect(str(foreign_db))
    conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT);")
    conn.commit()
    conn.close()
    res_foreign = await client.post("/api/system/backup/restore", content=foreign_db.read_bytes())
    assert res_foreign.status_code == 400

    # Active pipeline conflict (409)
    get_event_bus().state.running = True
    try:
        res_busy = await client.post("/api/system/backup/restore", content=foreign_db.read_bytes())
        assert res_busy.status_code == 409
    finally:
        get_event_bus().state.running = False


@pytest.mark.asyncio
async def test_export_import_endpoints_require_auth_when_password_set(sync_client):
    client, _, _ = sync_client
    store = get_config_store()
    store.settings.dashboard_password = "unit-test-password"

    assert (await client.get("/api/system/config/export")).status_code == 401
    assert (await client.post("/api/system/config/import", json={"settings": {"bankroll_k": 200}})).status_code == 401
    assert (await client.get("/api/system/backup/download")).status_code == 401
    assert (await client.post("/api/system/backup/restore", content=b"SQLite format 3\x00")).status_code == 401
