"""Phase 1-3 operational tests for Option 1 Auto-Bet, time window, steam guard, Telegram 2-way commands/digest, SocketCluster, and bankroll sync."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.autobet.engine import AutoBetEngine
from backend.autobet.locks import check_time_to_start_lock
from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.models import AutoBetDecisionRecord, BetLedgerRecord
from backend.db.repository import add_market_snapshots, replace_match_predictions, upsert_match
from backend.notifications.telegram import TelegramCommandPoller, TelegramNotifier
from backend.providers.raybet.socket_listener import RaybetSocketListener, extract_settlement_trigger
from backend.scheduler.adapters import clear_lol_stats_service_cache, get_lol_stats_service
from backend.scheduler.events import get_event_bus
from backend.scheduler.pipeline import PreMatchPipeline
from backend.scheduler.steam_detector import (
    build_telegram_steam_batch,
    clear_steam_cache,
    detect_steam_moves,
    has_adverse_steam,
)


@pytest_asyncio.fixture
async def ops_db(tmp_path: Path):
    db_file = tmp_path / "phase_ops.sqlite3"
    store = get_config_store()
    old_db = store.settings.db_path
    old_vals = store.persist_dict()
    old_live = store.settings.allow_live_execution

    store.settings.db_path = db_file
    store.settings.allow_live_execution = False
    store.settings.telegram_enabled = False
    clear_steam_cache()

    await close_db()
    await init_db(db_file)
    yield db_file

    await close_db()
    clear_steam_cache()
    store.settings.db_path = old_db
    store.settings.allow_live_execution = old_live
    for k, v in old_vals.items():
        setattr(store.settings, k, v)


@pytest.mark.asyncio
async def test_option1_autobet_props_full_kelly_same_side_haircut_and_persisted_decisions(ops_db: Path) -> None:
    store = get_config_store()
    store.settings.auto_bet_enabled = True
    store.settings.auto_bet_mode = "dry_run"
    store.settings.max_single_stake_k = 100.0
    store.settings.daily_max_stake_k = 500.0
    store.settings.daily_stop_loss_k = 200.0
    store.settings.auto_bet_allowed_tiers = ["S", "A"]
    store.settings.correlation_haircut_enabled = True
    store.settings.correlation_haircut_factor = 0.7
    store.settings.auto_bet_min_mins_before_start = 0
    store.settings.auto_bet_max_hours_before_start = 0.0

    start = datetime.now(timezone.utc) + timedelta(hours=2)
    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_opt1", "tournament_name": "LCK Spring", "bo_type": 3, "status": "pre_match",
                "start_time": start, "team_home": "T1", "team_away": "KT", "data_reliability": 0.90,
                "is_showmatch_or_thin": False,
                "raw_markets": [
                    {"market_id": "mk_mw", "market_type": "match_winner", "market_category": "main", "round_label": "Toàn trận", "market_name_vi": "Đội thắng", "selections": [{"selection_id": "s_mw", "name_vi": "T1", "decimal_odds": 1.65, "min_stake_k": 34.0, "max_stake_k": 500.0}]},
                    {"market_id": "mk_mh", "market_type": "map_handicap", "market_category": "main", "round_label": "Toàn trận", "market_name_vi": "Điểm chấp bản đồ", "selections": [{"selection_id": "s_mh", "name_vi": "T1 -1.5", "decimal_odds": 1.72, "min_stake_k": 34.0, "max_stake_k": 500.0}]},
                    {"market_id": "mk_tk", "market_type": "total_kills_ou", "market_category": "prop", "round_label": "R1", "market_name_vi": "Giết địch tổng số", "selections": [{"selection_id": "s_tk", "name_vi": "<27.5", "decimal_odds": 1.75, "min_stake_k": 34.0, "max_stake_k": 500.0}]},
                    {"market_id": "mk_p10", "market_type": "pre_10m_kills_ou", "market_category": "prop", "round_label": "R1", "market_name_vi": "Trước phút 10", "selections": [{"selection_id": "s_p10", "name_vi": "<3.5", "decimal_odds": 1.70, "min_stake_k": 34.0, "max_stake_k": 500.0}]},
                ],
            },
        )
        await replace_match_predictions(
            session,
            "m_opt1",
            [
                # 1st side:A bet (highest win_prob -> gets 100% stake = 80K)
                {"signal_id": "sig_mw", "market_id": "mk_mw", "selection_id": "s_mw", "team_a": "T1", "team_b": "KT", "round_label": "Toàn trận", "market_name_vi": "Đội thắng", "market_category": "main", "market_type": "match_winner", "selection_name_vi": "T1", "decimal_odds": 1.65, "win_prob": 0.74, "ev_pct": 22.1, "data_reliability": 0.90, "kelly_stake_k": 80.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start},
                # 2nd side:A bet (same direction -> soft haircut 80 * 0.7 = 56K, NOT blocked!)
                {"signal_id": "sig_mh", "market_id": "mk_mh", "selection_id": "s_mh", "team_a": "T1", "team_b": "KT", "round_label": "Toàn trận", "market_name_vi": "Điểm chấp bản đồ", "market_category": "main", "market_type": "map_handicap", "selection_name_vi": "T1 -1.5", "decimal_odds": 1.72, "win_prob": 0.70, "ev_pct": 20.4, "data_reliability": 0.90, "kelly_stake_k": 80.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start},
                # Independent prop #1 (Total Kills -> 100% Kelly = 60K)
                {"signal_id": "sig_tk", "market_id": "mk_tk", "selection_id": "s_tk", "team_a": "T1", "team_b": "KT", "round_label": "R1", "market_name_vi": "Giết địch tổng số", "market_category": "prop", "market_type": "total_kills_ou", "selection_name_vi": "<27.5", "decimal_odds": 1.75, "win_prob": 0.69, "ev_pct": 20.75, "data_reliability": 0.90, "kelly_stake_k": 60.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start},
                # Independent prop #2 (Pre-10m -> 100% Kelly = 60K)
                {"signal_id": "sig_p10", "market_id": "mk_p10", "selection_id": "s_p10", "team_a": "T1", "team_b": "KT", "round_label": "R1", "market_name_vi": "Trước phút 10", "market_category": "prop", "market_type": "pre_10m_kills_ou", "selection_name_vi": "<3.5", "decimal_odds": 1.70, "win_prob": 0.68, "ev_pct": 15.6, "data_reliability": 0.90, "kelly_stake_k": 60.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start},
            ],
        )

    eng1 = AutoBetEngine()
    status = await eng1.evaluate_and_execute(manual_trigger=True)
    assert status["today_auto_bets_count"] == 4  # ALL 4 bets placed (never capped per match!)
    assert status["active_locks"]["correlation_haircut_enabled"] is True
    assert status["active_locks"]["correlation_haircut_factor"] == pytest.approx(0.7, abs=1e-3)

    async with get_session() as session:
        bets = {b.selection_id: b for b in (await session.execute(select(BetLedgerRecord))).scalars().all()}
        decisions = list((await session.execute(select(AutoBetDecisionRecord))).scalars().all())
        assert bets["s_mw"].stake_k == 80.0
        assert bets["s_mh"].stake_k == 56.0  # Soft haircut applied (80 * 0.7)
        assert bets["s_tk"].stake_k == 60.0  # Independent prop keeps 100% Kelly
        assert bets["s_p10"].stake_k == 60.0  # Independent prop keeps 100% Kelly
        assert all(b.source == "auto_bet" for b in bets.values())
        assert len(decisions) == 4
        assert any("Co nhẹ Kelly" in d.reason_vi for d in decisions)

    # Fresh AutoBetEngine instance (simulating restart) still loads persisted decisions from SQLite!
    eng2 = AutoBetEngine()
    st_after_restart = await eng2.get_status()
    assert len(st_after_restart["recent_decisions"]) == 4


@pytest.mark.asyncio
async def test_option1_haircut_can_be_toggled_off_and_time_window_lock(ops_db: Path) -> None:
    now = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    # Too close (< 15 mins)
    ok_close, reason_close = check_time_to_start_lock(now + timedelta(minutes=8), now_utc=now, min_mins_before_start=15, max_hours_before_start=6.0)
    assert ok_close is False and "sát giờ" in reason_close

    # Too early (> 6 hours)
    ok_early, reason_early = check_time_to_start_lock(now + timedelta(hours=8), now_utc=now, min_mins_before_start=15, max_hours_before_start=6.0)
    assert ok_early is False and "quá sớm" in reason_early

    # Inside window
    ok_in, _ = check_time_to_start_lock(now + timedelta(hours=2), now_utc=now, min_mins_before_start=15, max_hours_before_start=6.0)
    assert ok_in is True

    # Toggle correlation_haircut_enabled=False -> 2nd side bet gets 100% Kelly
    store = get_config_store()
    store.settings.auto_bet_enabled = True
    store.settings.auto_bet_mode = "dry_run"
    store.settings.max_single_stake_k = 100.0
    store.settings.daily_max_stake_k = 500.0
    store.settings.correlation_haircut_enabled = False

    start = datetime.now(timezone.utc) + timedelta(hours=2)
    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_no_hc", "tournament_name": "LCK", "status": "pre_match", "start_time": start,
                "team_home": "T1", "team_away": "KT", "data_reliability": 0.90, "is_showmatch_or_thin": False,
                "raw_markets": [
                    {"market_id": "mk1", "market_type": "match_winner", "market_category": "main", "round_label": "Toàn trận", "market_name_vi": "Đội thắng", "selections": [{"selection_id": "s1", "name_vi": "T1", "decimal_odds": 1.65, "min_stake_k": 34.0, "max_stake_k": 500.0}]},
                    {"market_id": "mk2", "market_type": "map_handicap", "market_category": "main", "round_label": "Toàn trận", "market_name_vi": "Điểm chấp bản đồ", "selections": [{"selection_id": "s2", "name_vi": "T1 -1.5", "decimal_odds": 1.72, "min_stake_k": 34.0, "max_stake_k": 500.0}]},
                ],
            },
        )
        await replace_match_predictions(
            session,
            "m_no_hc",
            [
                {"signal_id": "sg1", "market_id": "mk1", "selection_id": "s1", "team_a": "T1", "team_b": "KT", "round_label": "Toàn trận", "market_name_vi": "Đội thắng", "market_category": "main", "market_type": "match_winner", "selection_name_vi": "T1", "decimal_odds": 1.65, "win_prob": 0.74, "ev_pct": 22.0, "data_reliability": 0.90, "kelly_stake_k": 80.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start},
                {"signal_id": "sg2", "market_id": "mk2", "selection_id": "s2", "team_a": "T1", "team_b": "KT", "round_label": "Toàn trận", "market_name_vi": "Điểm chấp bản đồ", "market_category": "main", "market_type": "map_handicap", "selection_name_vi": "T1 -1.5", "decimal_odds": 1.72, "win_prob": 0.70, "ev_pct": 20.0, "data_reliability": 0.90, "kelly_stake_k": 80.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start},
            ],
        )

    await AutoBetEngine().evaluate_and_execute(manual_trigger=True)
    async with get_session() as session:
        bets = {b.selection_id: b for b in (await session.execute(select(BetLedgerRecord))).scalars().all()}
        assert bets["s1"].stake_k == 80.0
        assert bets["s2"].stake_k == 80.0


@pytest.mark.asyncio
async def test_steam_move_detection_and_adverse_steam_autobet_block(ops_db: Path) -> None:
    store = get_config_store()
    store.settings.auto_bet_enabled = True
    store.settings.auto_bet_mode = "dry_run"
    store.settings.steam_block_adverse_autobet = True
    store.settings.daily_max_stake_k = 300.0

    t0 = datetime.now(timezone.utc) - timedelta(minutes=25)
    t1 = datetime.now(timezone.utc)
    start = t1 + timedelta(hours=2)

    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_steam", "tournament_name": "LCK", "status": "pre_match", "start_time": start,
                "team_home": "T1", "team_away": "GEN", "data_reliability": 0.90, "is_showmatch_or_thin": False,
                "raw_markets": [{
                    "market_id": "mk_st", "market_type": "match_winner", "market_category": "main",
                    "round_label": "Toàn trận", "market_name_vi": "Đội thắng",
                    "selections": [{"selection_id": "sel_st", "name_vi": "T1", "decimal_odds": 1.95, "min_stake_k": 34.0, "max_stake_k": 500.0}],
                }],
            },
        )
        await add_market_snapshots(
            session,
            [
                {"match_id": "m_steam", "market_id": "mk_st", "selection_id": "sel_st", "decimal_odds": 1.65, "implied_prob_devig": 0.58, "captured_at": t0},
                {"match_id": "m_steam", "market_id": "mk_st", "selection_id": "sel_st", "decimal_odds": 1.95, "implied_prob_devig": 0.49, "captured_at": t1},
            ],
        )
        await session.flush()
        alerts = await detect_steam_moves(session, "m_steam", threshold_pct=5.0, window_min=30, match_label="T1 vs GEN")
        assert len(alerts) == 1
        assert alerts[0].direction == "against"
        assert alerts[0].delta_prob_pct == pytest.approx(-9.0, abs=0.05)
        assert has_adverse_steam("m_steam", "sel_st") is True

        await replace_match_predictions(
            session,
            "m_steam",
            [{
                "signal_id": "sig_st", "market_id": "mk_st", "selection_id": "sel_st",
                "team_a": "T1", "team_b": "GEN", "round_label": "Toàn trận", "market_name_vi": "Đội thắng",
                "market_category": "main", "market_type": "match_winner", "selection_name_vi": "T1",
                "decimal_odds": 1.95, "win_prob": 0.68, "ev_pct": 32.6, "data_reliability": 0.90,
                "kelly_stake_k": 50.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start,
            }],
        )

    st = await AutoBetEngine().evaluate_and_execute(manual_trigger=True)
    assert st["today_auto_bets_count"] == 0
    assert any("Steam Move" in d["reason_vi"] for d in st["recent_decisions"])


@pytest.mark.asyncio
async def test_steam_ghost_suppression_2way_grouping_filtering_and_labels(ops_db: Path) -> None:
    store = get_config_store()
    store.settings.telegram_enabled = True
    store.settings.telegram_bot_token = "123456:TEST_TOKEN"
    store.settings.telegram_chat_id = "777888999"

    now = datetime.now(timezone.utc)
    # 1. Ghost Steam suppression: stale latest snapshot (35 min old > 15 min max_age) is ignored
    async with get_session() as session:
        await add_market_snapshots(
            session,
            [
                {"match_id": "m_ghost", "market_id": "mk_g", "selection_id": "sel_g", "round_label": "Toàn trận", "market_name": "Đội thắng", "selection_name": "OIG", "decimal_odds": 1.88, "implied_prob_devig": 0.50, "captured_at": now - timedelta(minutes=60)},
                {"match_id": "m_ghost", "market_id": "mk_g", "selection_id": "sel_g", "round_label": "Toàn trận", "market_name": "Đội thắng", "selection_name": "OIG", "decimal_odds": 2.15, "implied_prob_devig": 0.43, "captured_at": now - timedelta(minutes=35)},
            ],
        )
        await session.flush()
        ghost_alerts = await detect_steam_moves(
            session, "m_ghost", threshold_pct=5.0, window_min=30, match_label="OIG vs WEG", now_utc=now, max_snapshot_age_min=15.0
        )
        assert ghost_alerts == []
        assert has_adverse_steam("m_ghost", "sel_g") is False

    # 2. Fresh 2-way mirror + R3 noise + showmatch filtering + snapshot_id dedup
    async with get_session() as session:
        await add_market_snapshots(
            session,
            [
                # Primary round (Toàn trận) 2-way market
                {"match_id": "m_live", "market_id": "mk_mw", "selection_id": "sel_weg", "round_label": "Toàn trận", "market_name": "Đội thắng", "selection_name": "WEG", "decimal_odds": 1.70, "implied_prob_devig": 0.55, "captured_at": now - timedelta(minutes=25)},
                {"match_id": "m_live", "market_id": "mk_mw", "selection_id": "sel_weg", "round_label": "Toàn trận", "market_name": "Đội thắng", "selection_name": "WEG", "decimal_odds": 1.54, "implied_prob_devig": 0.61, "captured_at": now - timedelta(minutes=2)},
                {"match_id": "m_live", "market_id": "mk_mw", "selection_id": "sel_oig", "round_label": "Toàn trận", "market_name": "Đội thắng", "selection_name": "OIG", "decimal_odds": 2.11, "implied_prob_devig": 0.45, "captured_at": now - timedelta(minutes=25)},
                {"match_id": "m_live", "market_id": "mk_mw", "selection_id": "sel_oig", "round_label": "Toàn trận", "market_name": "Đội thắng", "selection_name": "OIG", "decimal_odds": 2.42, "implied_prob_devig": 0.39, "captured_at": now - timedelta(minutes=2)},
                # R3 thin-liquidity prop (should be filtered out unless user has signal/pending bet)
                {"match_id": "m_live", "market_id": "mk_r3", "selection_id": "sel_r3_a", "round_label": "R3", "market_name": "Giết Baron đầu tiên", "selection_name": "OIG", "decimal_odds": 1.70, "implied_prob_devig": 0.55, "captured_at": now - timedelta(minutes=25)},
                {"match_id": "m_live", "market_id": "mk_r3", "selection_id": "sel_r3_a", "round_label": "R3", "market_name": "Giết Baron đầu tiên", "selection_name": "OIG", "decimal_odds": 1.97, "implied_prob_devig": 0.47, "captured_at": now - timedelta(minutes=2)},
            ],
        )
        await session.flush()
        alerts = await detect_steam_moves(
            session, "m_live", threshold_pct=5.0, window_min=30, match_label="OIG vs WEG", now_utc=now, max_snapshot_age_min=15.0
        )
        assert len(alerts) == 3
        assert has_adverse_steam("m_live", "sel_oig") is True
        assert has_adverse_steam("m_live", "sel_r3_a") is True  # Auto-Bet cache STILL protected!

    # 2a. Showmatch (data_reliability=0.13) with no signals/bets -> Telegram suppressed completely
    suppressed = build_telegram_steam_batch(alerts, data_reliability=0.13)
    assert suppressed == []

    # 2b. Reliable match (0.82), no user signal/bet -> keeps ONLY Toàn trận (R3 filtered), collapses 2-way into 1 item, neutral label
    batch_neutral = build_telegram_steam_batch(alerts, data_reliability=0.82)
    assert len(batch_neutral) == 1
    assert batch_neutral[0].market_id == "mk_mw"
    assert batch_neutral[0].primary_alert.selection_name == "WEG"
    assert batch_neutral[0].counter_alert is not None and batch_neutral[0].counter_alert.selection_name == "OIG"
    assert batch_neutral[0].is_adverse_to_user is False

    # Same snapshot_id is NEVER re-notified even with cooldown_sec=0!
    repeat_same_snap = build_telegram_steam_batch(alerts, data_reliability=0.82, cooldown_sec=0.0)
    assert repeat_same_snap == []

    # Send 1 consolidated Telegram message with neutral label 📊 BIẾN ĐỘNG ODDS
    notifier = TelegramNotifier()
    sent: list[str] = []

    async def fake_send(html_text: str, *, force: bool = False, chat_id_override: str | None = None):
        sent.append(html_text)
        return True, "ok"

    notifier.send_message = fake_send  # type: ignore[method-assign]
    ok = await notifier.notify_match_steam_batch(match_id="m_live", match_label="OIG vs WEG", items=batch_neutral)
    assert ok is True and len(sent) == 1
    assert "BIẾN ĐỘNG ODDS" in sent[0]
    assert "NGƯỢC CHIỀU" not in sent[0]
    assert "WEG" in sent[0] and "OIG" in sent[0] and "1.70→1.54" in sent[0] and "2.11→2.42" in sent[0]

    # 2c. Showmatch WITH a pending bet on R3 OIG -> bypasses showmatch/R3 filter AND uses ⚠️ NGƯỢC CHIỀU ĐƠN/TÍN HIỆU
    clear_steam_cache()
    batch_adverse = build_telegram_steam_batch(
        alerts,
        data_reliability=0.13,
        pending_bet_sel_ids={"sel_r3_a"},
    )
    assert len(batch_adverse) == 1
    assert batch_adverse[0].market_id == "mk_r3"
    assert batch_adverse[0].is_adverse_to_user is True
    assert batch_adverse[0].user_context_tag == "Đơn đang chờ"

    sent.clear()
    await notifier.notify_match_steam_batch(match_id="m_live", match_label="OIG vs WEG", items=batch_adverse)
    assert len(sent) == 1
    assert "NGƯỢC CHIỀU ĐƠN/TÍN HIỆU" in sent[0]
    assert "Đơn đang chờ" in sent[0]


@pytest.mark.asyncio
async def test_telegram_daily_digest_and_strict_chat_id_command_authorization(ops_db: Path) -> None:
    store = get_config_store()
    store.settings.telegram_enabled = True
    store.settings.telegram_daily_digest_enabled = True
    store.settings.telegram_commands_enabled = True
    store.settings.telegram_bot_token = "123456:TEST_TOKEN"
    store.settings.telegram_chat_id = "777888999"
    store.settings.auto_bet_enabled = True

    notifier = TelegramNotifier()
    sent_texts: list[str] = []

    async def fake_send(html_text: str, *, force: bool = False, chat_id_override: str | None = None):
        sent_texts.append(html_text)
        return True, "ok"

    notifier.send_message = fake_send  # type: ignore[method-assign]
    ok = await notifier.send_daily_digest({
        "date_vn": "2026-12-09", "mode": "dry_run", "bets_count": 5, "won_bets": 4, "lost_bets": 1,
        "pending_bets": 0, "hit_rate": 0.80, "staked_k": 180.0, "pnl_k": 85.5, "avg_clv_pct": 3.4,
        "ai_cost_usd": 0.0123, "session_valid": True, "balance_k": 291.5,
    })
    assert ok is True
    assert "TỔNG KẾT NGÀY 2026-12-09" in sent_texts[0]
    assert "+3.40%" in sent_texts[0]

    poller = TelegramCommandPoller(notifier=notifier)
    # Unauthorized chat_id MUST be rejected (returns None, does not mutate state!)
    unauth = await poller.handle_command_update({"message": {"chat": {"id": 111222333}, "text": "/pause"}})
    assert unauth is None
    assert store.settings.auto_bet_enabled is True

    # Authorized chat_id executes /pause, /resume, /status, /pnl, /bets
    r_pause = await poller.handle_command_update({"message": {"chat": {"id": 777888999}, "text": "/pause"}})
    assert r_pause is not None and "TẠM DỪNG" in r_pause
    assert store.settings.auto_bet_enabled is False

    r_resume = await poller.handle_command_update({"message": {"chat": {"id": 777888999}, "text": "/resume"}})
    assert r_resume is not None and "BẬT LẠI" in r_resume
    assert store.settings.auto_bet_enabled is True

    r_status = await poller.handle_command_update({"message": {"chat": {"id": 777888999}, "text": "/status"}})
    r_pnl = await poller.handle_command_update({"message": {"chat": {"id": 777888999}, "text": "/pnl"}})
    r_bets = await poller.handle_command_update({"message": {"chat": {"id": 777888999}, "text": "/bets"}})
    assert r_status is not None and "TRẠNG THÁI" in r_status
    assert r_pnl is not None and "BÁO CÁO" in r_pnl
    assert r_bets is not None and "ĐƠN ĐANG CHỜ" in r_bets


@pytest.mark.asyncio
async def test_socketcluster_frame_parser_bankroll_sync_and_cached_lol_service(ops_db: Path) -> None:
    # SocketCluster keepalive & settlement extraction (pure offline, zero live socket connections)
    listener = RaybetSocketListener()
    listener._trigger_settlement = AsyncMock(return_value=[])  # type: ignore[method-assign]

    assert await listener.handle_raw_message("#1") == "#2"
    ev, oid = extract_settlement_trigger({"event": "#publish", "data": {"channel": "R.123", "data": {"event": "guess.win", "order_id": "ORD_99"}}})
    assert ev == "guess.win" and oid == "ORD_99"
    await listener.handle_raw_message('{"event":"#publish","data":{"channel":"R.123","data":{"event":"guess.refund","order_id":"ORD_100"}}}')
    listener._trigger_settlement.assert_awaited_once_with(order_id="ORD_100")

    # Auto-sync bankroll clamped to [floor, cap]
    store = get_config_store()
    store.settings.auto_sync_bankroll = True
    store.settings.bankroll_min_floor_k = 100.0
    store.settings.bankroll_max_cap_k = 500.0
    bus = get_event_bus()
    bus.state.account_balance_k = 850.0
    pipe = PreMatchPipeline()
    await pipe._sync_bankroll_if_enabled()
    assert store.settings.bankroll_k == 500.0

    bus.state.account_balance_k = 40.0
    await pipe._sync_bankroll_if_enabled()
    assert store.settings.bankroll_k == 100.0

    # Cached singleton LolStatsService updates proxy_url smoothly on failover without recreating DiskCache
    clear_lol_stats_service_cache()
    s1 = get_lol_stats_service(proxy_url=None)
    s2 = get_lol_stats_service(proxy_url="")
    s3 = get_lol_stats_service(proxy_url="http://127.0.0.1:9999")
    assert s1 is not None and s1 is s2
    assert s3 is not None and s3 is s1
    assert s3.http.proxy_url == "http://127.0.0.1:9999"
    clear_lol_stats_service_cache()
