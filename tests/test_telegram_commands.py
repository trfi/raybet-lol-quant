"""Unit tests for Telegram 2-way commands, slash menu sync, and strict chat authorization."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
from typing import Any

import httpx
import pytest
import pytest_asyncio

from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.repository import load_runtime_settings, replace_match_predictions, upsert_match
from backend.notifications.commands import TELEGRAM_BOT_COMMANDS, TelegramCommandPoller
from backend.proxy_pool import get_proxy_pool
from backend.scheduler.events import ProviderHealth, get_event_bus, iso_now
from backend.scheduler.new_match_watcher import NewMatchWatcherState, get_new_match_watcher


def _upd(text: str, chat_id: str | int = "-100777") -> dict[str, Any]:
    return {"update_id": 1, "message": {"chat": {"id": chat_id}, "text": text}}


@pytest_asyncio.fixture
async def tg_cmd_env(tmp_path: Path):
    db_file = tmp_path / "test_tg_cmds.sqlite3"
    store = get_config_store()
    old_db = store.settings.db_path
    old_vals = store.persist_dict()
    old_providers = dict(get_event_bus().state.providers)

    store.settings.db_path = db_file
    store.settings.telegram_enabled = True
    store.settings.telegram_bot_token = "123456:CMDTOKEN"
    store.settings.telegram_chat_id = "-100777"
    store.settings.telegram_commands_enabled = True
    store.settings.telegram_notify_new_matches = False
    store.settings.new_match_scan_interval_minutes = 10
    store.settings.scheduler_enabled = False
    store.settings.scheduler_resume_at = ""
    store.settings.proxy_enabled = False
    store.settings.proxy_url = ""
    store.settings.proxy_urls = []
    get_proxy_pool().sync_proxies([])
    get_new_match_watcher().state = NewMatchWatcherState()

    await close_db()
    await init_db(db_file)
    try:
        yield db_file
    finally:
        await close_db()
        get_new_match_watcher().state = NewMatchWatcherState()
        get_event_bus().state.providers = old_providers
        store.settings.db_path = old_db
        for k, v in old_vals.items():
            setattr(store.settings, k, v)
        get_proxy_pool().sync_proxies(store.all_configured_proxies())


def test_bot_command_menu_schema_valid():
    seen: set[str] = set()
    for item in TELEGRAM_BOT_COMMANDS:
        cmd = item["command"]
        desc = item["description"]
        assert re.fullmatch(r"[a-z0-9_]{1,32}", cmd), f"Invalid Telegram command name: {cmd}"
        assert 3 <= len(desc) <= 256
        assert cmd not in seen
        seen.add(cmd)
    for required in ("help", "status", "signals", "matches", "bets", "pnl", "health", "checknew", "watch", "scan", "autoscan", "pause", "resume"):
        assert required in seen


@pytest.mark.asyncio
async def test_sync_bot_commands_posts_set_my_commands(tg_cmd_env, monkeypatch):
    captured: list[tuple[str, dict[str, Any]]] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url: str, json: dict[str, Any]):
            captured.append((url, json))
            return httpx.Response(200, json={"ok": True, "result": True})

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    poller = TelegramCommandPoller()
    ok = await poller.sync_bot_commands("123456:CMDTOKEN")
    assert ok is True
    assert poller._synced_menu_token == "123456:CMDTOKEN"
    assert len(captured) == 1
    assert captured[0][0].endswith("/bot123456:CMDTOKEN/setMyCommands")
    assert captured[0][1]["commands"] == TELEGRAM_BOT_COMMANDS


@pytest.mark.asyncio
async def test_unauthorized_chat_rejected_for_all_commands(tg_cmd_env):
    poller = TelegramCommandPoller()
    for cmd in ("/help", "/status", "/signals", "/matches", "/checknew", "/watch on", "/scan", "/autoscan 2h", "/health"):
        assert await poller.handle_command_update(_upd(cmd, chat_id="-999999")) is None


@pytest.mark.asyncio
async def test_help_status_signals_matches_and_health(tg_cmd_env):
    start_dt = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_tg_1",
                "tournament_name": "LCK Cup",
                "bo_type": 3,
                "status": "pre_match",
                "start_time": start_dt,
                "team_home": "T1",
                "team_away": "GEN",
                "market_count": 5,
            },
        )
        await replace_match_predictions(
            session,
            "m_tg_1",
            [
                {
                    "signal_id": "sig_s_1",
                    "market_id": "mk_1",
                    "selection_id": "sel_1",
                    "tournament": "LCK Cup",
                    "bo_format": "BO3",
                    "team_a": "T1",
                    "team_b": "GEN",
                    "round_label": "R1",
                    "market_name_vi": "Tổng mạng hạ gục",
                    "selection_name_vi": "<27.5",
                    "decimal_odds": 1.82,
                    "win_prob": 0.68,
                    "ev_pct": 14.5,
                    "kelly_stake_k": 40.0,
                    "tier": "S",
                    "start_time": start_dt,
                },
                {
                    "signal_id": "sig_b_1",
                    "market_id": "mk_2",
                    "selection_id": "sel_2",
                    "tournament": "LCK Cup",
                    "bo_format": "BO3",
                    "team_a": "T1",
                    "team_b": "GEN",
                    "round_label": "Toàn trận",
                    "market_name_vi": "Đội thắng",
                    "selection_name_vi": "T1",
                    "decimal_odds": 1.90,
                    "win_prob": 0.58,
                    "ev_pct": 5.2,
                    "kelly_stake_k": 20.0,
                    "tier": "B",
                    "start_time": start_dt,
                },
            ],
        )

    bus = get_event_bus()
    bus.state.providers = {
        "raybet": ProviderHealth("healthy", 45, "rbvn6.com online", iso_now()),
        "lol_stats": ProviderHealth("healthy", 120, "OE + Leaguepedia", iso_now()),
        "jev": ProviderHealth("degraded", 300, "Timeout fallback", iso_now()),
        "llm": ProviderHealth("healthy", 210, "Primary ready", iso_now()),
    }

    poller = TelegramCommandPoller()

    help_reply = await poller.handle_command_update(_upd("/help"))
    assert help_reply is not None
    for tok in ("/signals", "/matches", "/checknew", "/watch", "/scan", "/autoscan", "/health"):
        assert tok in help_reply

    status_reply = await poller.handle_command_update(_upd("/status"))
    assert status_reply is not None
    assert "Auto-Scan:" in status_reply
    assert "Quét trận mới:" in status_reply

    sig_sa = await poller.handle_command_update(_upd("/signals"))
    assert sig_sa is not None
    assert "T1 vs GEN" in sig_sa
    assert "&lt;27.5" in sig_sa
    assert "Đội thắng" not in sig_sa  # Tier B excluded from default S/A

    sig_b = await poller.handle_command_update(_upd("/signals B"))
    assert sig_b is not None
    assert "Đội thắng" in sig_b

    matches_reply = await poller.handle_command_update(_upd("/matches"))
    assert matches_reply is not None
    assert "T1 vs GEN" in matches_reply
    assert "LCK Cup" in matches_reply
    assert "2 tín hiệu" in matches_reply

    health_reply = await poller.handle_command_update(_upd("/health"))
    assert health_reply is not None
    assert "Raybet" in health_reply
    assert "Gemini Decision 2" in health_reply
    assert "Proxy:" in health_reply


@pytest.mark.asyncio
async def test_watch_checknew_scan_and_autoscan_commands(tg_cmd_env, monkeypatch):
    reschedule_calls = 0
    trigger_calls: list[dict[str, Any]] = []

    class FakeSchedulerMgr:
        def reschedule(self) -> None:
            nonlocal reschedule_calls
            reschedule_calls += 1

        def trigger_background(self, **kwargs: Any) -> dict[str, Any]:
            trigger_calls.append(kwargs)
            return {"status": "started" if len(trigger_calls) == 1 else "already_running"}

    fake_mgr = FakeSchedulerMgr()
    monkeypatch.setattr("backend.scheduler.pipeline.get_scheduler_manager", lambda: fake_mgr)

    async def fake_check_once(trigger: str = "manual") -> dict[str, Any]:
        return {
            "ok": True,
            "notified": False,
            "filtered_showmatch_count": 1,
            "message": "Không có trận LOL mới (đang ghi nhớ 5 trận)",
        }

    monkeypatch.setattr(get_new_match_watcher(), "check_once", fake_check_once)

    poller = TelegramCommandPoller()

    # /checknew
    chk = await poller.handle_command_update(_upd("/checknew"))
    assert chk is not None
    assert "Không có trận LOL mới" in chk
    assert "showmatch" in chk

    # /watch on & /watch off
    w_on = await poller.handle_command_update(_upd("/watch on"))
    assert w_on is not None and "BẬT" in w_on
    assert get_config_store().settings.telegram_notify_new_matches is True
    assert reschedule_calls == 1

    async with get_session() as session:
        saved = await load_runtime_settings(session)
    assert saved["telegram_notify_new_matches"] is True

    w_off = await poller.handle_command_update(_upd("/watch off"))
    assert w_off is not None and "TẮT" in w_off
    assert get_config_store().settings.telegram_notify_new_matches is False

    # /scan (1st starts, 2nd reports already_running)
    s1 = await poller.handle_command_update(_upd("/scan"))
    s2 = await poller.handle_command_update(_upd("/scan"))
    assert s1 is not None and "Đã kích hoạt" in s1
    assert s2 is not None and "đang chạy" in s2
    assert trigger_calls[0]["trigger"] == "telegram"

    # /autoscan 3h sets one-shot resume timer
    as_timer = await poller.handle_command_update(_upd("/autoscan 3h"))
    assert as_timer is not None and "hẹn tự bật lại" in as_timer
    cfg = get_config_store().settings
    assert cfg.scheduler_enabled is False
    assert cfg.scheduler_resume_at.endswith("Z")
    target_dt = datetime.fromisoformat(cfg.scheduler_resume_at.replace("Z", "+00:00"))
    delta_sec = (target_dt - datetime.now(timezone.utc)).total_seconds()
    assert 2.9 * 3600 <= delta_sec <= 3.1 * 3600

    # /autoscan on clears timer and enables
    as_on = await poller.handle_command_update(_upd("/autoscan on"))
    assert as_on is not None and "BẬT" in as_on
    assert cfg.scheduler_enabled is True
    assert cfg.scheduler_resume_at == ""

    # /autoscan off pauses cleanly
    as_off = await poller.handle_command_update(_upd("/autoscan off"))
    assert as_off is not None and "TẠM DỪNG" in as_off
    assert cfg.scheduler_enabled is False

    # /autoscan invalid duration
    as_bad = await poller.handle_command_update(_upd("/autoscan 999h"))
    assert as_bad is not None and "Cú pháp không hợp lệ" in as_bad
