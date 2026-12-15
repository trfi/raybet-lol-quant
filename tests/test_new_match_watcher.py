"""Tests for independent new-match LOL watcher, lightweight Raybet summaries, Telegram batching, and API."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.main import create_app
from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.repository import count_seen_new_matches, list_matches, prune_seen_new_matches
from backend.notifications.telegram import TelegramNotifier
from backend.providers.raybet.client import RaybetClient
from backend.providers.raybet.models import RaybetMarket, RaybetMatchDetail, RaybetSelection, RaybetTeam
from backend.scheduler.events import ProviderHealth, iso_now
from backend.scheduler.new_match_watcher import NewMatchWatcher, NewMatchWatcherState, get_new_match_watcher
from backend.scheduler.pipeline import SchedulerManager


def _make_detail(
    match_id: str,
    tournament: str,
    team_a: str,
    team_b: str,
    *,
    bo_type: int = 3,
    bo_format: str = "BO3",
    start_offset_hours: float = 4.0,
    odds_pair: tuple[float, float] | None = (1.65, 2.20),
) -> RaybetMatchDetail:
    start_dt = datetime(2026, 12, 12, 8, 0, tzinfo=timezone.utc) + timedelta(hours=start_offset_hours)
    home_team = RaybetTeam(team_id=101, pos=1, name=team_a, raw_name=team_a)
    away_team = RaybetTeam(team_id=202, pos=2, name=team_b, raw_name=team_b)
    markets: list[RaybetMarket] = []
    if odds_pair is not None:
        o_a, o_b = odds_pair
        markets.append(
            RaybetMarket(
                market_id="mkt_win",
                odds_group_id=18280,
                round_key="full",
                round_label="Toàn trận",
                market_type="match_winner",
                raw_market_type="match_winner",
                market_category="main",
                market_name_vi="Đội thắng trận",
                tag="win",
                selections=[
                    RaybetSelection(
                        selection_id=f"{match_id}_a",
                        odds_id=1,
                        name_vi=team_a,
                        name=team_a,
                        team_id=101,
                        decimal_odds=o_a,
                        implied_prob_raw=round(1.0 / o_a, 4),
                        implied_prob_devig=0.55,
                    ),
                    RaybetSelection(
                        selection_id=f"{match_id}_b",
                        odds_id=2,
                        name_vi=team_b,
                        name=team_b,
                        team_id=202,
                        decimal_odds=o_b,
                        implied_prob_raw=round(1.0 / o_b, 4),
                        implied_prob_devig=0.45,
                    ),
                ],
            )
        )
    return RaybetMatchDetail(
        match_id=match_id,
        tournament_id="t1",
        tournament_name=tournament,
        tournament=tournament,
        bo_type=bo_type,
        bo_format=bo_format,
        status="pre_match",
        raw_status=1,
        start_time=start_dt,
        team_a=team_a,
        team_b=team_b,
        team_home=team_a,
        team_away=team_b,
        home_team_info=home_team,
        away_team_info=away_team,
        market_count=len(markets),
        markets=markets,
    )


@pytest_asyncio.fixture
async def isolated_db(tmp_path: Path):
    db_file = tmp_path / "test_watcher.sqlite3"
    store = get_config_store()
    old_db = store.settings.db_path
    old_tg = store.settings.telegram_enabled
    old_tok = store.settings.telegram_bot_token
    old_chat = store.settings.telegram_chat_id
    old_watch = store.settings.telegram_notify_new_matches
    old_watch_int = store.settings.new_match_scan_interval_minutes
    old_sched = store.settings.scheduler_enabled
    old_proxy_enabled = store.settings.proxy_enabled

    store.settings.db_path = db_file
    store.settings.telegram_enabled = True
    store.settings.telegram_bot_token = "123456:TESTTOKEN"
    store.settings.telegram_chat_id = "-100999"
    store.settings.telegram_notify_new_matches = True
    store.settings.new_match_scan_interval_minutes = 10
    store.settings.scheduler_enabled = False
    store.settings.proxy_enabled = False

    watcher = get_new_match_watcher()
    watcher.state = NewMatchWatcherState()

    await close_db()
    await init_db(db_file)
    try:
        yield db_file
    finally:
        await close_db()
        watcher.state = NewMatchWatcherState()
        store.settings.db_path = old_db
        store.settings.telegram_enabled = old_tg
        store.settings.telegram_bot_token = old_tok
        store.settings.telegram_chat_id = old_chat
        store.settings.telegram_notify_new_matches = old_watch
        store.settings.new_match_scan_interval_minutes = old_watch_int
        store.settings.scheduler_enabled = old_sched
        store.settings.proxy_enabled = old_proxy_enabled


@pytest.mark.asyncio
async def test_raybet_lightweight_match_summaries_skip_odds_endpoint():
    called_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called_paths.append(request.url.path)
        if request.url.path.endswith("/match"):
            mtype = request.url.params.get("match_type")
            if mtype == "2":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": [
                            {
                                "id": 9001,
                                "game_id": 70,
                                "status": 1,
                                "round": "bo3",
                                "start_time": "2026-12-12 18:00:00",
                                "tournament_short_name": "LCK Cup",
                                "team": [
                                    {"team_id": 1, "pos": 1, "team_short_name": "T1"},
                                    {"team_id": 2, "pos": 2, "team_short_name": "GEN"},
                                ],
                                "odds": [
                                    {
                                        "id": 11,
                                        "odds_group_id": 18280,
                                        "match_stage": "final",
                                        "group_short_name": "Winner",
                                        "tag": "win",
                                        "team_id": 1,
                                        "name": "T1",
                                        "odds": "1.75",
                                        "status": 1,
                                    },
                                    {
                                        "id": 12,
                                        "odds_group_id": 18280,
                                        "match_stage": "final",
                                        "group_short_name": "Winner",
                                        "tag": "win",
                                        "team_id": 2,
                                        "name": "GEN",
                                        "odds": "2.05",
                                        "status": 1,
                                    },
                                ],
                            },
                            {
                                "id": 9002,
                                "game_id": 999,
                                "status": 1,
                                "round": "bo3",
                                "tournament_short_name": "Other Game",
                                "team": [
                                    {"team_id": 3, "pos": 1, "team_short_name": "A"},
                                    {"team_id": 4, "pos": 2, "team_short_name": "B"},
                                ],
                            },
                            {
                                "id": 9003,
                                "game_id": 70,
                                "status": 2,
                                "round": "bo3",
                                "tournament_short_name": "Live Match",
                                "team": [
                                    {"team_id": 5, "pos": 1, "team_short_name": "C"},
                                    {"team_id": 6, "pos": 2, "team_short_name": "D"},
                                ],
                            },
                        ],
                    },
                )
            return httpx.Response(200, json={"code": 200, "result": []})
        raise AssertionError(f"Unexpected endpoint called: {request.url.path}")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        client = RaybetClient(http_client=http_client)
        summaries = await client.get_prematch_lol_match_summaries()

    assert len(summaries) == 1
    assert summaries[0].match_id == "9001"
    assert summaries[0].team_home == "T1"
    assert summaries[0].team_away == "GEN"
    assert summaries[0].bo_format == "BO3"
    assert all(p.endswith("/match") for p in called_paths)


@pytest.mark.asyncio
async def test_new_match_watcher_baseline_filter_notify_and_retry(isolated_db, monkeypatch):
    sent_messages: list[str] = []
    send_should_fail = False

    async def fake_send(self, html_text: str, *, force: bool = False, chat_id_override: str | None = None):
        if send_should_fail:
            return False, "Simulated Telegram timeout"
        sent_messages.append(html_text)
        return True, "OK"

    monkeypatch.setattr(TelegramNotifier, "send_message", fake_send)

    current_batch: list[RaybetMatchDetail] = [
        _make_detail("1001", "LCK Cup", "T1", "GEN", start_offset_hours=2),
        _make_detail("1002", "LOL Caster and Host Championship", "OIG", "WEG", start_offset_hours=3),
    ]

    async def fake_fetch(**_kw):
        return list(current_batch), ProviderHealth("healthy", 25, "ok", iso_now())

    monkeypatch.setattr("backend.scheduler.new_match_watcher.fetch_raybet_prematch_match_summaries", fake_fetch)

    watcher = NewMatchWatcher()

    # 1. First run: silent baseline (only 1 pro match recorded, showmatch skipped, 0 Telegram sent)
    res1 = await watcher.check_once(trigger="scheduled")
    assert res1["ok"] is True
    assert res1["baseline_initialized"] is True
    assert res1["notified"] is False
    assert res1["filtered_showmatch_count"] == 1
    assert res1["watcher"]["known_matches_count"] == 1
    assert res1["watcher"]["running"] is False
    assert sent_messages == []

    # Main Auto-Scan `matches` table must remain completely untouched
    async with get_session() as session:
        assert await list_matches(session) == []
        assert await count_seen_new_matches(session) == 1

    # 2. Second run with no new pro matches
    res2 = await watcher.check_once(trigger="scheduled")
    assert res2["ok"] is True
    assert res2["status"] == "no_new"
    assert res2["new_matches_count"] == 0
    assert sent_messages == []

    # 3. Two new pro matches + 1 amateur showmatch arrive, but Telegram fails -> should NOT mark as seen
    current_batch.extend([
        _make_detail("1004", "LPL Split 1", "BLG", "TES", bo_type=5, bo_format="BO5", start_offset_hours=6, odds_pair=(1.55, 2.40)),
        _make_detail("1003", "LEC Winter", "G2", "FNC", bo_type=1, bo_format="BO1", start_offset_hours=1, odds_pair=None),
        _make_detail("1005", "Streamer Showmatch Cup", "TeamA", "TeamB", start_offset_hours=1.5),
    ])
    send_should_fail = True
    res3 = await watcher.check_once(trigger="scheduled")
    assert res3["ok"] is False
    assert res3["notified"] is False
    assert res3["new_matches_count"] == 2
    assert sent_messages == []
    async with get_session() as session:
        assert await count_seen_new_matches(session) == 1

    # 4. Telegram recovers -> next check retries and sends 1 consolidated sorted message
    send_should_fail = False
    res4 = await watcher.check_once(trigger="scheduled")
    assert res4["ok"] is True
    assert res4["notified"] is True
    assert res4["new_matches_count"] == 2
    assert res4["filtered_showmatch_count"] == 2
    assert len(sent_messages) == 1
    msg = sent_messages[0]
    assert "Phát hiện 2 trận đấu mới" in msg
    assert "G2 vs FNC" in msg
    assert "BLG vs TES" in msg
    assert "1.55 / 2.40" in msg
    assert "Streamer Showmatch Cup" not in msg
    # Sorted by start_time: G2 vs FNC (offset 1h) appears before BLG vs TES (offset 6h)
    assert msg.index("G2 vs FNC") < msg.index("BLG vs TES")
    async with get_session() as session:
        assert await count_seen_new_matches(session) == 3

    # 5. Subsequent run does not duplicate
    res5 = await watcher.check_once(trigger="scheduled")
    assert res5["ok"] is True
    assert res5["status"] == "no_new"
    assert len(sent_messages) == 1


@pytest.mark.asyncio
async def test_telegram_notify_new_matches_chunks_large_batches(isolated_db, monkeypatch):
    sent_chunks: list[str] = []

    async def fake_send(self, html_text: str, *, force: bool = False, chat_id_override: str | None = None):
        sent_chunks.append(html_text)
        return True, "OK"

    monkeypatch.setattr(TelegramNotifier, "send_message", fake_send)

    notifier = TelegramNotifier()
    many_matches: list[dict[str, Any]] = [
        {
            "match_id": f"m_{i}",
            "tournament_name": f"LCK Spring Regular Season Week {i}",
            "bo_format": "BO3",
            "team_home": f"Team Alpha Long Name {i}",
            "team_away": f"Team Beta Long Name {i}",
            "start_time": datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc) + timedelta(minutes=i * 15),
            "home_odds": 1.80,
            "away_odds": 1.98,
        }
        for i in range(45)
    ]

    ok, _ = await notifier.notify_new_matches(many_matches)
    assert ok is True
    assert len(sent_chunks) >= 2
    assert all(len(c) < 4096 for c in sent_chunks)
    assert f"(1/{len(sent_chunks)})" in sent_chunks[0]
    assert f"({len(sent_chunks)}/{len(sent_chunks)})" in sent_chunks[-1]


@pytest.mark.asyncio
async def test_scheduler_runs_new_match_watch_independently_of_autoscan(isolated_db):
    store = get_config_store()
    store.settings.scheduler_enabled = False
    store.settings.telegram_enabled = True
    store.settings.telegram_notify_new_matches = True
    store.settings.new_match_scan_interval_minutes = 7

    mgr = SchedulerManager()
    mgr.start()
    try:
        assert mgr._scheduler is not None
        assert mgr._scheduler.get_job("prematch_lol_scan") is None
        watch_job = mgr._scheduler.get_job("new_match_watch")
        assert watch_job is not None
        assert int(watch_job.trigger.interval.total_seconds()) == 7 * 60
        assert get_new_match_watcher().state.next_run_at is not None

        # Disabling master Telegram switch removes new_match_watch
        store.settings.telegram_enabled = False
        mgr.reschedule()
        assert mgr._scheduler.get_job("new_match_watch") is None
        assert get_new_match_watcher().state.next_run_at is None
    finally:
        mgr.shutdown()


@pytest.mark.asyncio
async def test_new_match_watcher_api_routes_and_config(isolated_db, monkeypatch):
    async def fake_fetch(**_kw):
        return [_make_detail("2001", "LCP Season", "GAM", "CFO")], ProviderHealth("healthy", 18, "ok", iso_now())

    monkeypatch.setattr("backend.scheduler.new_match_watcher.fetch_raybet_prematch_match_summaries", fake_fetch)

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        patch_resp = await client.patch(
            "/api/config",
            json={"telegram_notify_new_matches": True, "new_match_scan_interval_minutes": 15},
        )
        assert patch_resp.status_code == 200
        cfg_data = patch_resp.json()
        assert cfg_data["telegram_notify_new_matches"] is True
        assert cfg_data["new_match_scan_interval_minutes"] == 15

        bad_resp = await client.patch("/api/config", json={"new_match_scan_interval_minutes": 0})
        assert bad_resp.status_code == 422

        st_resp = await client.get("/api/notifications/new-matches/status")
        assert st_resp.status_code == 200
        assert st_resp.json()["interval_minutes"] == 15

        chk_resp = await client.post("/api/notifications/new-matches/check")
        assert chk_resp.status_code == 200
        body = chk_resp.json()
        assert body["ok"] is True
        assert body["baseline_initialized"] is True
        assert body["watcher"]["known_matches_count"] == 1

    async with get_session() as session:
        pruned = await prune_seen_new_matches(session, retention_days=30)
        assert pruned == 0
