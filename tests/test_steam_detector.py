"""Unit tests for opening-to-current steam drift, cross-market side propagation, manual warnings, and odds_movement."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.app.main import create_app
from backend.app.match_serializer import _build_odds_movement
from backend.autobet.engine import AutoBetEngine
from backend.autobet.locks import check_adverse_steam_lock
from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.models import AutoBetDecisionRecord, BetLedgerRecord, MarketSnapshotRecord
from backend.db.repository import add_market_snapshots, replace_match_predictions, upsert_match
from backend.notifications.telegram import TelegramNotifier
from backend.scheduler.steam_detector import (
    SteamAlert,
    apply_adverse_steam_warnings,
    build_telegram_steam_batch,
    clear_steam_cache,
    detect_steam_moves,
    get_adverse_side_steam_flag,
    get_adverse_steam_flag,
    record_adverse_side_steam,
)


@pytest_asyncio.fixture
async def steam_db(tmp_path: Path):
    db_file = tmp_path / "steam_detector.sqlite3"
    store = get_config_store()
    old_db = store.settings.db_path
    old_vals = store.persist_dict()
    old_live = store.settings.allow_live_execution
    old_pw = store.settings.dashboard_password

    store.settings.db_path = db_file
    store.settings.allow_live_execution = False
    store.settings.telegram_enabled = False
    store.settings.dashboard_password = ""
    clear_steam_cache()

    await close_db()
    await init_db(db_file)
    yield db_file

    await close_db()
    clear_steam_cache()
    store.settings.db_path = old_db
    store.settings.allow_live_execution = old_live
    store.settings.dashboard_password = old_pw
    for k, v in old_vals.items():
        setattr(store.settings, k, v)


def _match_38489178_snapshots(base: datetime) -> list[dict]:
    wl_steps = [
        (0, 1.60, 0.588, True),
        (55, 1.56, 0.608, False),
        (115, 1.51, 0.629, False),
        (208, 1.47, 0.648, False),
        # Simulate auto-pause gap from 10:42 (+208m) to 13:22 (+368m)
        (368, 1.41, 0.675, False),
        (450, 1.37, 0.696, False),
        (531, 1.33, 0.720, False),
    ]
    ph_steps = [
        (0, 2.28, 0.412, True),
        (55, 2.38, 0.392, False),
        (115, 2.52, 0.371, False),
        (208, 2.66, 0.352, False),
        (368, 2.86, 0.325, False),
        (450, 3.04, 0.304, False),
        (531, 3.21, 0.280, False),
    ]
    rows: list[dict] = []
    for mins, odds, prob, is_open in wl_steps:
        rows.append({
            "match_id": "38489178",
            "market_id": "mkt_full_mw",
            "selection_id": "sel_wl_mw",
            "round_label": "Toàn trận",
            "market_name": "Đội thắng",
            "market_category": "main",
            "selection_name": "WLGaming Esports",
            "line": "",
            "decimal_odds": odds,
            "implied_prob_devig": prob,
            "is_opening": is_open,
            "captured_at": base + timedelta(minutes=mins),
        })
    for mins, odds, prob, is_open in ph_steps:
        rows.append({
            "match_id": "38489178",
            "market_id": "mkt_full_mw",
            "selection_id": "sel_ph_mw",
            "round_label": "Toàn trận",
            "market_name": "Đội thắng",
            "market_category": "main",
            "selection_name": "Team Phantasma",
            "line": "",
            "decimal_odds": odds,
            "implied_prob_devig": prob,
            "is_opening": is_open,
            "captured_at": base + timedelta(minutes=mins),
        })
    return rows


@pytest.mark.asyncio
async def test_opening_drift_detects_slow_multi_hour_slide_and_refreshes_cache(steam_db: Path) -> None:
    store = get_config_store()
    store.settings.telegram_enabled = True
    store.settings.telegram_bot_token = "123:TEST"
    store.settings.telegram_chat_id = "999"

    base = datetime(2026, 12, 19, 7, 14, tzinfo=timezone.utc)
    now_1 = base + timedelta(minutes=531)
    async with get_session() as session:
        await add_market_snapshots(session, _match_38489178_snapshots(base))
        await session.flush()

        alerts = await detect_steam_moves(
            session,
            "38489178",
            threshold_pct=5.0,
            window_min=30,
            match_label="WLGaming Esports vs Team Phantasma",
            team_a="WLGaming Esports",
            team_b="Team Phantasma",
            now_utc=now_1,
            max_snapshot_age_min=15.0,
        )
        assert len(alerts) == 2
        by_sel = {a.selection_id: a for a in alerts}
        ph = by_sel["sel_ph_mw"]
        assert ph.basis == "opening"
        assert ph.movement_classification == "sharp_steam"
        assert ph.direction == "against"
        assert ph.old_odds == pytest.approx(2.28, abs=1e-3)
        assert ph.new_odds == pytest.approx(3.21, abs=1e-3)
        assert ph.delta_prob_pct == pytest.approx(-13.2, abs=0.05)
        assert ph.window_min >= 530
        assert ph.to_dict()["basis"] == "opening"

        assert get_adverse_steam_flag("38489178", "sel_ph_mw") is not None
        assert get_adverse_side_steam_flag("38489178", "side:B") is not None
        assert get_adverse_side_steam_flag("38489178", "side:A") is None

        batch1 = build_telegram_steam_batch(alerts, data_reliability=0.80)
        assert len(batch1) == 1
        notifier = TelegramNotifier()
        sent: list[str] = []

        async def fake_send(html_text: str, *, force: bool = False, chat_id_override: str | None = None):
            sent.append(html_text)
            return True, "ok"

        notifier.send_message = fake_send  # type: ignore[method-assign]
        await notifier.notify_match_steam_batch(
            match_id="38489178",
            match_label="WLGaming Esports vs Team Phantasma",
            items=batch1,
        )
        assert len(sent) == 1 and "so với giá mở cửa" in sent[0]

        # Same latest snapshot does not re-spam Telegram even with 0 cooldown
        assert build_telegram_steam_batch(alerts, data_reliability=0.80, cooldown_sec=0.0) == []

        # Subsequent scan 65 minutes later still sees closing vs opening drift and refreshes the cache
        clear_steam_cache()
        now_2 = now_1 + timedelta(minutes=65)
        await add_market_snapshots(
            session,
            [{
                "match_id": "38489178",
                "market_id": "mkt_full_mw",
                "selection_id": "sel_ph_mw",
                "round_label": "Toàn trận",
                "market_name": "Đội thắng",
                "market_category": "main",
                "selection_name": "Team Phantasma",
                "line": "",
                "decimal_odds": 3.21,
                "implied_prob_devig": 0.280,
                "captured_at": now_2,
            }],
        )
        await session.flush()
        alerts_2 = await detect_steam_moves(
            session,
            "38489178",
            threshold_pct=5.0,
            window_min=30,
            match_label="WLGaming Esports vs Team Phantasma",
            team_a="WLGaming Esports",
            team_b="Team Phantasma",
            now_utc=now_2,
            max_snapshot_age_min=15.0,
        )
        assert any(a.selection_id == "sel_ph_mw" and a.basis == "opening" for a in alerts_2)
        assert get_adverse_steam_flag("38489178", "sel_ph_mw") is not None
        assert get_adverse_side_steam_flag("38489178", "side:B") is not None


@pytest.mark.asyncio
async def test_public_brand_drift_and_non_main_markets_do_not_propagate(steam_db: Path) -> None:
    now = datetime.now(timezone.utc)
    brand_alert = SteamAlert(
        match_id="m_pub",
        market_id="mk_mw",
        selection_id="sel_t1",
        match_label="T1 vs KT",
        round_label="Toàn trận",
        market_name="Đội thắng",
        selection_name="T1",
        old_odds=1.55,
        new_odds=1.70,
        old_prob=0.61,
        new_prob=0.556,
        delta_prob_pct=-5.4,
        direction="against",
        window_min=30,
        detected_at=now,
        movement_classification="public_brand_drift",
    )
    assert record_adverse_side_steam(brand_alert, "side:A") is False
    assert get_adverse_side_steam_flag("m_pub", "side:A") is None

    # Non-match-winner sharp steam must not propagate at side level
    r1_alert = SteamAlert(
        match_id="m_pub",
        market_id="mk_r1",
        selection_id="sel_r1_kt",
        match_label="T1 vs KT",
        round_label="R1",
        market_name="Đội thắng",
        selection_name="KT",
        old_odds=2.00,
        new_odds=2.45,
        old_prob=0.47,
        new_prob=0.39,
        delta_prob_pct=-8.0,
        direction="against",
        window_min=30,
        detected_at=now,
        movement_classification="sharp_steam",
    )
    assert record_adverse_side_steam(r1_alert, "side:B") is False
    handicap_alert = SteamAlert(
        match_id="m_pub",
        market_id="mk_mh",
        selection_id="sel_mh_kt",
        match_label="T1 vs KT",
        round_label="Toàn trận",
        market_name="Điểm chấp bản đồ",
        selection_name="KT +1.5",
        old_odds=1.80,
        new_odds=2.20,
        old_prob=0.52,
        new_prob=0.43,
        delta_prob_pct=-9.0,
        direction="against",
        window_min=30,
        detected_at=now,
        movement_classification="sharp_steam",
    )
    assert record_adverse_side_steam(handicap_alert, "side:B", line="+1.5") is False
    assert get_adverse_side_steam_flag("m_pub", "side:B") is None

    # Real 2-way T1 public_brand_drift: T1 +5.4% (for, public_brand_drift) & KT -5.4% (against mirror)
    async with get_session() as session:
        await add_market_snapshots(
            session,
            [
                {"match_id": "m_t1_kt", "market_id": "mk_mw", "selection_id": "s_t1", "round_label": "Toàn trận", "market_name": "Đội thắng", "market_category": "main", "selection_name": "T1", "line": "", "decimal_odds": 1.60, "implied_prob_devig": 0.60, "captured_at": now - timedelta(minutes=28)},
                {"match_id": "m_t1_kt", "market_id": "mk_mw", "selection_id": "s_t1", "round_label": "Toàn trận", "market_name": "Đội thắng", "market_category": "main", "selection_name": "T1", "line": "", "decimal_odds": 1.46, "implied_prob_devig": 0.654, "captured_at": now - timedelta(minutes=1)},
                {"match_id": "m_t1_kt", "market_id": "mk_mw", "selection_id": "s_kt", "round_label": "Toàn trận", "market_name": "Đội thắng", "market_category": "main", "selection_name": "KT", "line": "", "decimal_odds": 2.35, "implied_prob_devig": 0.40, "captured_at": now - timedelta(minutes=28)},
                {"match_id": "m_t1_kt", "market_id": "mk_mw", "selection_id": "s_kt", "round_label": "Toàn trận", "market_name": "Đội thắng", "market_category": "main", "selection_name": "KT", "line": "", "decimal_odds": 2.75, "implied_prob_devig": 0.346, "captured_at": now - timedelta(minutes=1)},
            ],
        )
        await session.flush()
        alerts = await detect_steam_moves(
            session,
            "m_t1_kt",
            threshold_pct=5.0,
            window_min=30,
            match_label="T1 vs KT",
            team_a="T1",
            team_b="KT",
            now_utc=now,
        )
        assert any(a.selection_id == "s_t1" and a.movement_classification == "public_brand_drift" for a in alerts)
        assert get_adverse_steam_flag("m_t1_kt", "s_kt") is None
        assert get_adverse_side_steam_flag("m_t1_kt", "side:B") is None
        ok_kt_mw, _ = check_adverse_steam_lock(
            "m_t1_kt",
            "s_kt",
            correlation_group="side:B",
            market_type="match_winner",
            selection_name_vi="KT",
            team_a="T1",
            team_b="KT",
        )
        assert ok_kt_mw is True
        ok_kt_hcp, _ = check_adverse_steam_lock(
            "m_t1_kt",
            "s_kt_plus15",
            correlation_group="side:B",
            market_type="map_handicap",
            selection_name_vi="KT +1.5",
            team_a="T1",
            team_b="KT",
        )
        assert ok_kt_hcp is True


@pytest.mark.asyncio
async def test_match_38489178_autobet_side_propagation_and_manual_warnings(steam_db: Path) -> None:
    store = get_config_store()
    store.settings.auto_bet_enabled = True
    store.settings.auto_bet_mode = "dry_run"
    store.settings.steam_block_adverse_autobet = True
    store.settings.daily_max_stake_k = 1000.0
    store.settings.max_single_stake_k = 100.0
    store.settings.auto_bet_allowed_tiers = ["S", "A"]
    store.settings.auto_bet_min_mins_before_start = 0
    store.settings.auto_bet_max_hours_before_start = 0.0

    now = datetime.now(timezone.utc)
    base = now - timedelta(minutes=531)
    start = now + timedelta(minutes=25)

    def _pred(sig: str, mkt: str, sel: str, mtype: str, rlbl: str, mname: str, sname: str, odds: float) -> dict:
        return {
            "signal_id": sig,
            "market_id": mkt,
            "selection_id": sel,
            "team_a": "WLGaming Esports",
            "team_b": "Team Phantasma",
            "bo_format": "BO5",
            "round_label": rlbl,
            "market_name_vi": mname,
            "market_category": "main" if mtype in {"match_winner", "map_handicap", "total_maps_ou"} else "prop",
            "market_type": mtype,
            "selection_name_vi": sname,
            "decimal_odds": odds,
            "win_prob": 0.68,
            "ev_pct": 14.0,
            "data_reliability": 0.85,
            "kelly_stake_k": 50.0,
            "min_stake_k": 34.0,
            "max_stake_k": 500.0,
            "tier": "S",
            "start_time": start,
            "warnings": [],
        }

    preds = [
        _pred("sg_ph_mw", "mkt_full_mw", "sel_ph_mw", "match_winner", "Toàn trận", "Đội thắng", "Team Phantasma", 3.21),
        _pred("sg_ph_p25", "mkt_mh_25", "sel_ph_p25", "map_handicap", "Toàn trận", "Điểm chấp bản đồ", "Team Phantasma +2.5", 1.55),
        _pred("sg_ph_p15", "mkt_mh_15", "sel_ph_p15", "map_handicap", "Toàn trận", "Điểm chấp bản đồ", "Team Phantasma +1.5", 2.05),
        _pred("sg_ph_k65", "mkt_r1_kh", "sel_ph_k65", "kill_handicap", "R1", "Điểm chấp mạng", "Team Phantasma +6.5", 1.85),
        _pred("sg_ph_r10", "mkt_r1_rc10", "sel_ph_r10", "race_to_10_kills_handicap", "R1", "Điểm chấp 10 mạng", "Team Phantasma +2.5", 1.80),
        _pred("sg_ph_r5h", "mkt_r1_rc5h", "sel_ph_r5h", "race_to_5_kills_handicap", "R1", "Điểm chấp 5 mạng", "Team Phantasma +1.5", 1.78),
        _pred("sg_ph_r5w", "mkt_r1_rc5w", "sel_ph_r5w", "race_to_5_kills_winner", "R1", "Đội đầu tiên 5 mạng", "Team Phantasma", 2.35),
        _pred("sg_ph_r10w", "mkt_r1_rc10w", "sel_ph_r10w", "race_to_10_kills_winner", "R1", "Đội đầu tiên 10 mạng", "Team Phantasma", 2.40),
        _pred("sg_ph_ft", "mkt_r1_ft", "sel_ph_ft", "first_tower", "R1", "Trụ đầu tiên", "Team Phantasma", 2.15),
        _pred("sg_o35", "mkt_tm_35", "sel_o35", "total_maps_ou", "Toàn trận", "Tổng số bản đồ", ">3.5", 1.52),
        # Non-blocked bets: WLGaming side, race total O/U, and Under 3.5 maps
        _pred("sg_wl_mw", "mkt_wl_mw", "sel_wl_mw", "match_winner", "Toàn trận", "Đội thắng", "WLGaming Esports", 1.33),
        _pred("sg_wl_m15", "mkt_wl_15", "sel_wl_m15", "map_handicap", "Toàn trận", "Điểm chấp bản đồ", "WLGaming Esports -1.5", 1.72),
        _pred("sg_wl_k65", "mkt_wl_kh", "sel_wl_k65", "kill_handicap", "R1", "Điểm chấp mạng", "WLGaming Esports -6.5", 1.90),
        _pred("sg_r10_tot", "mkt_r1_rc10t", "sel_r10_tot", "race_to_10_kills_total_ou", "R1", "Giết địch tổng số khi đội đầu tiên 10 mạng", "<16.5", 1.85),
        _pred("sg_u35", "mkt_u_35", "sel_u35", "total_maps_ou", "Toàn trận", "Tổng số bản đồ", "<3.5", 2.35),
    ]

    raw_markets = [
        {
            "market_id": p["market_id"],
            "market_type": p["market_type"],
            "market_category": p["market_category"],
            "round_label": p["round_label"],
            "market_name_vi": p["market_name_vi"],
            "selections": [{
                "selection_id": p["selection_id"],
                "name_vi": p["selection_name_vi"],
                "decimal_odds": p["decimal_odds"],
                "min_stake_k": 34.0,
                "max_stake_k": 500.0,
            }],
        }
        for p in preds
    ]

    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "38489178",
                "tournament_name": "HLL Super Cup",
                "bo_type": 5,
                "status": "pre_match",
                "start_time": start,
                "team_home": "WLGaming Esports",
                "team_away": "Team Phantasma",
                "data_reliability": 0.85,
                "is_showmatch_or_thin": False,
                "raw_markets": raw_markets,
            },
        )
        await add_market_snapshots(session, _match_38489178_snapshots(base))
        await session.flush()
        await detect_steam_moves(
            session,
            "38489178",
            threshold_pct=5.0,
            window_min=30,
            match_label="WLGaming Esports vs Team Phantasma",
            team_a="WLGaming Esports",
            team_b="Team Phantasma",
            now_utc=now,
            max_snapshot_age_min=15.0,
        )
        flagged = apply_adverse_steam_warnings(
            preds, "38489178", team_a="WLGaming Esports", team_b="Team Phantasma"
        )
        assert flagged == 10
        # Re-applying does not duplicate warnings
        apply_adverse_steam_warnings(
            preds, "38489178", team_a="WLGaming Esports", team_b="Team Phantasma"
        )
        blocked_ids = (
            "sel_ph_mw", "sel_ph_p25", "sel_ph_p15", "sel_ph_k65",
            "sel_ph_r10", "sel_ph_r5h", "sel_ph_r5w", "sel_ph_r10w", "sel_ph_ft", "sel_o35",
        )
        allowed_ids = ("sel_wl_mw", "sel_wl_m15", "sel_wl_k65", "sel_r10_tot", "sel_u35")
        by_sel_pred = {p["selection_id"]: p for p in preds}
        for sid in blocked_ids:
            assert len(by_sel_pred[sid]["warnings"]) == 1
            assert "Team Phantasma" in by_sel_pred[sid]["warnings"][0]
            assert "so với giá mở cửa" in by_sel_pred[sid]["warnings"][0]
        for sid in allowed_ids:
            assert by_sel_pred[sid]["warnings"] == []

        await replace_match_predictions(session, "38489178", preds)

    await AutoBetEngine().evaluate_and_execute(manual_trigger=True)

    async with get_session() as session:
        placed = {b.selection_id for b in (await session.execute(select(BetLedgerRecord))).scalars().all()}
        decisions = {
            d.selection_id: d for d in (await session.execute(select(AutoBetDecisionRecord))).scalars().all()
        }
        assert placed == set(allowed_ids)
        for sid in blocked_ids:
            assert decisions[sid].outcome == "skipped"
            assert decisions[sid].reason_code == "adverse_steam"
            assert "so với giá mở cửa" in decisions[sid].reason_vi
        assert "kèo chính" not in decisions["sel_ph_mw"].reason_vi
        assert "kèo chính" in decisions["sel_ph_p25"].reason_vi
        assert "kèo chính" in decisions["sel_ph_r10"].reason_vi
        assert "quét trắng" in decisions["sel_o35"].reason_vi


def test_total_maps_over_not_blocked_when_new_prob_above_sweep_threshold() -> None:
    clear_steam_cache()
    alert = SteamAlert(
        match_id="m_mod",
        market_id="mk_mw",
        selection_id="s_b",
        match_label="Team A vs Team B",
        round_label="Toàn trận",
        market_name="Đội thắng",
        selection_name="Team B",
        old_odds=2.00,
        new_odds=2.45,
        old_prob=0.47,
        new_prob=0.38,
        delta_prob_pct=-9.0,
        direction="against",
        window_min=180,
        detected_at=datetime.now(timezone.utc),
        movement_classification="sharp_steam",
        basis="opening",
    )
    assert record_adverse_side_steam(alert, "side:B") is True
    ok_hcp, _ = check_adverse_steam_lock(
        "m_mod", "s_b_hcp", market_type="map_handicap", selection_name_vi="Team B +1.5", team_a="Team A", team_b="Team B"
    )
    ok_over, _ = check_adverse_steam_lock(
        "m_mod", "s_o35", market_type="total_maps_ou", selection_name_vi=">3.5", team_a="Team A", team_b="Team B"
    )
    assert ok_hcp is False
    assert ok_over is True
    clear_steam_cache()


@pytest.mark.asyncio
async def test_odds_movement_api_returns_full_timeline_through_closing(steam_db: Path) -> None:
    base = datetime(2026, 12, 19, 7, 14, tzinfo=timezone.utc)
    start = base + timedelta(minutes=540)

    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "38489178",
                "tournament_name": "HLL Super Cup",
                "bo_type": 5,
                "status": "finished",
                "start_time": start,
                "team_home": "WLGaming Esports",
                "team_away": "Team Phantasma",
                "data_reliability": 0.85,
                "raw_markets": [],
            },
        )
        snaps = _match_38489178_snapshots(base)
        # Add >350 prop/handicap rows (exceeding the old global LIMIT 300) including team names in selection_name
        for step_idx in range(10):
            ts = base + timedelta(minutes=step_idx * 40)
            for prop_idx in range(38):
                snaps.append({
                    "match_id": "38489178",
                    "market_id": f"mkt_r1_p{prop_idx}",
                    "selection_id": f"sel_r1_p{prop_idx}",
                    "round_label": "R1" if prop_idx % 2 == 0 else "Toàn trận",
                    "market_name": "Điểm chấp bản đồ" if prop_idx % 2 else "Điểm chấp mạng",
                    "market_category": "main" if prop_idx % 2 else "prop",
                    "selection_name": "Team Phantasma +2.5",
                    "line": "+2.5",
                    "decimal_odds": 1.15,
                    "implied_prob_devig": 0.82,
                    "captured_at": ts,
                })
        # Add R1 2-team total kills + other "Tổng..." distractors at closing timestamp to verify no overwrite
        closing_ts = base + timedelta(minutes=531)
        snaps.extend([
            {"match_id": "38489178", "market_id": "mkt_tk_r1", "selection_id": "sel_tk_r1_u", "round_label": "R1", "market_name": "Giết địch tổng số", "market_category": "prop", "selection_name": "<28.5", "line": "28.5", "decimal_odds": 1.82, "implied_prob_devig": 0.52, "captured_at": closing_ts},
            {"match_id": "38489178", "market_id": "mkt_tm", "selection_id": "sel_tm_u", "round_label": "Toàn trận", "market_name": "Tổng số bản đồ lớn nhỏ", "market_category": "main", "selection_name": "<3.5", "line": "3.5", "decimal_odds": 2.35, "implied_prob_devig": 0.40, "captured_at": closing_ts},
            {"match_id": "38489178", "market_id": "mkt_tt", "selection_id": "sel_tt_u", "round_label": "R1", "market_name": "Tổng số trụ bị phá hủy", "market_category": "prop", "selection_name": "<11.5", "line": "11.5", "decimal_odds": 1.90, "implied_prob_devig": 0.50, "captured_at": closing_ts},
            {"match_id": "38489178", "market_id": "mkt_wl_tk", "selection_id": "sel_wl_tk_u", "round_label": "R1", "market_name": "WLGaming Esports Giết địch tổng số", "market_category": "prop", "selection_name": "<21.5", "line": "21.5", "decimal_odds": 1.75, "implied_prob_devig": 0.54, "captured_at": closing_ts},
            {"match_id": "38489178", "market_id": "mkt_p10", "selection_id": "sel_p10_u", "round_label": "R1", "market_name": "Giết địch tổng số trước phút 10", "market_category": "prop", "selection_name": "<3.5", "line": "3.5", "decimal_odds": 1.68, "implied_prob_devig": 0.56, "captured_at": closing_ts},
            {"match_id": "38489178", "market_id": "mkt_tk_r2", "selection_id": "sel_tk_r2_u", "round_label": "R2", "market_name": "Giết địch tổng số", "market_category": "prop", "selection_name": "<31.5", "line": "31.5", "decimal_odds": 1.65, "implied_prob_devig": 0.57, "captured_at": closing_ts},
        ])
        await add_market_snapshots(session, snaps)

    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/matches/38489178")
        assert resp.status_code == 200
        movement = resp.json()["odds_movement"]
        assert len(movement) == 7
        assert movement[0]["timestamp"] == "2026-12-19T07:14:00Z"
        assert movement[0]["team_a_odds"] == pytest.approx(1.60, abs=1e-3)
        assert movement[0]["team_b_odds"] == pytest.approx(2.28, abs=1e-3)
        assert movement[-1]["timestamp"] == "2026-12-19T16:05:00Z"
        assert movement[-1]["team_a_odds"] == pytest.approx(1.33, abs=1e-3)
        assert movement[-1]["team_b_odds"] == pytest.approx(3.21, abs=1e-3)
        assert movement[-1]["total_kills_line"] == pytest.approx(28.5, abs=1e-3)
        assert movement[-1]["total_kills_under_odds"] == pytest.approx(1.82, abs=1e-3)

    # More than 50 timestamp points still retains both opening (index 0) and closing (last)
    many = [
        MarketSnapshotRecord(
            match_id="m_many",
            market_id="mw",
            selection_id="sa",
            round_label="Toàn trận",
            market_name="Đội thắng",
            market_category="main",
            selection_name="Team A",
            line="",
            decimal_odds=round(1.60 - i * 0.004, 3),
            captured_at=base + timedelta(minutes=i * 5),
        )
        for i in range(60)
    ]
    pts = _build_odds_movement(many, "Team A", "Team B")
    assert len(pts) == 50
    assert pts[0]["team_a_odds"] == pytest.approx(1.60, abs=1e-3)
    assert pts[-1]["team_a_odds"] == pytest.approx(round(1.60 - 59 * 0.004, 3), abs=1e-3)
