"""Regression tests for zombie prediction cleanup, settled signal badges, round-scoped market IDs, and Auto-Bet locks."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from backend.app.main import create_app
from backend.app.services.match_result_service import sync_single_match_result
from backend.autobet.engine import AutoBetEngine
from backend.autobet.locks import check_time_to_start_lock, has_duplicate_market_or_selection
from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.models import AutoBetDecisionRecord, BetLedgerRecord, MatchRecord, PredictionRecord
from backend.db.repository import (
    add_market_snapshots,
    archive_stale_matches,
    insert_auto_bet_decision,
    prune_non_prematch_predictions,
    replace_match_predictions,
    upsert_match,
)
from backend.providers.raybet import normalize_match_detail


def _sample_pred(
    match_id: str,
    signal_id: str,
    market_id: str,
    selection_id: str,
    start_time: datetime,
    *,
    win_prob: float = 0.72,
    ev_pct: float = 12.0,
    tier: str = "S",
) -> dict:
    return {
        "signal_id": signal_id,
        "market_id": market_id,
        "selection_id": selection_id,
        "tournament": "Prime League",
        "bo_format": "BO5",
        "team_a": "Kanji",
        "team_b": "BvP",
        "round_label": "Toàn trận",
        "market_name_vi": "Đội thắng",
        "market_category": "main",
        "market_type": "match_winner",
        "selection_name_vi": "BvP",
        "decimal_odds": 1.55,
        "implied_prob_raw": 0.645,
        "implied_prob_devig": 0.62,
        "overround_pct": 5.0,
        "win_prob": win_prob,
        "edge_pct": 10.0,
        "ev_pct": ev_pct,
        "confidence": 0.80,
        "data_reliability": 0.85,
        "data_reliability_label": "high",
        "kelly_stake_k": 100.0,
        "min_stake_k": 34.0,
        "max_stake_k": 500.0,
        "tier": tier,
        "start_time": start_time,
    }


@pytest.mark.asyncio
async def test_result_sync_and_pruner_archive_zombie_predictions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "zombie_preds.sqlite3"
    await close_db()
    await init_db(db_file)
    try:
        now = datetime.now(timezone.utc)
        past = now - timedelta(hours=3)
        async with get_session() as session:
            await upsert_match(
                session,
                {
                    "match_id": "m_sync_fin",
                    "tournament_name": "Prime League",
                    "bo_type": 5,
                    "status": "pre_match",
                    "start_time": past,
                    "team_home": "Kanji",
                    "team_away": "BvP",
                    "data_reliability": 0.85,
                    "raw_markets": [],
                },
            )
            await replace_match_predictions(
                session,
                "m_sync_fin",
                [_sample_pred("m_sync_fin", "sig_sync_1", "mkt_full_18280", "sel_1", past)],
            )
            await add_market_snapshots(
                session,
                [
                    {
                        "match_id": "m_sync_fin",
                        "market_id": "mkt_full_18280",
                        "selection_id": "sel_1",
                        "round_label": "Toàn trận",
                        "market_name": "Đội thắng",
                        "selection_name": "BvP",
                        "decimal_odds": 1.48,
                        "implied_prob_devig": 0.65,
                        "captured_at": past - timedelta(minutes=5),
                    }
                ],
            )
            session.add(
                BetLedgerRecord(
                    bet_id="bet_sync_1",
                    match_id="m_sync_fin",
                    market_id="mkt_full_18280",
                    selection_id="sel_1",
                    match_label="Kanji vs BvP",
                    round_label="Toàn trận",
                    market_name_vi="Đội thắng",
                    selection_name_vi="BvP",
                    mode="dry_run",
                    stake_k=100.0,
                    expected_odds=1.55,
                    executed_odds=1.55,
                    implied_prob_devig_at_bet=0.62,
                    status="pending",
                    placed_at=past - timedelta(hours=1),
                )
            )
            # Also seed an already-finished match with orphaned PredictionRecord rows
            await upsert_match(
                session,
                {
                    "match_id": "m_orphan_fin",
                    "tournament_name": "Prime League",
                    "bo_type": 5,
                    "status": "finished",
                    "start_time": past,
                    "team_home": "OldA",
                    "team_away": "OldB",
                    "data_reliability": 0.80,
                    "raw_markets": [],
                },
            )
            await replace_match_predictions(
                session,
                "m_orphan_fin",
                [_sample_pred("m_orphan_fin", "sig_orphan_1", "mkt_full_18280", "sel_o1", past)],
            )

        async def _fake_fetch_results(match_ids, **kwargs):
            return {
                "m_sync_fin": {
                    "status": "finished",
                    "raw_status": 3,
                    "home_score": 1,
                    "away_score": 3,
                    "round_scores": {"r1": [0, 1], "r2": [1, 0], "r3": [0, 1], "r4": [0, 1]},
                    "selection_outcomes": {"sel_1": "won"},
                }
            }

        async def _fake_fetch_settlements(bets, **kwargs):
            return {}

        monkeypatch.setattr("backend.providers.raybet.fetch_match_results", _fake_fetch_results)
        monkeypatch.setattr("backend.providers.raybet.fetch_bet_settlements", _fake_fetch_settlements)

        res = await sync_single_match_result("m_sync_fin")
        assert res is not None and res["status"] == "finished"

        async with get_session() as session:
            remaining_sync = list(
                (await session.execute(select(PredictionRecord).where(PredictionRecord.match_id == "m_sync_fin")))
                .scalars()
                .all()
            )
            assert remaining_sync == []
            m_sync = await session.get(MatchRecord, "m_sync_fin")
            assert m_sync is not None
            archived = json.loads(m_sync.archived_predictions_json or "[]")
            assert len(archived) == 1
            assert archived[0]["signal_id"] == "sig_sync_1"
            bet = await session.get(BetLedgerRecord, "bet_sync_1")
            assert bet is not None and bet.closing_odds == pytest.approx(1.48, abs=1e-3)

            # archive_stale_matches also prunes orphaned predictions on already-finished matches
            await archive_stale_matches(session, set())
            remaining_orphan = list(
                (await session.execute(select(PredictionRecord).where(PredictionRecord.match_id == "m_orphan_fin")))
                .scalars()
                .all()
            )
            assert remaining_orphan == []
            m_orphan = await session.get(MatchRecord, "m_orphan_fin")
            assert m_orphan is not None
            assert len(json.loads(m_orphan.archived_predictions_json or "[]")) == 1

            # Calling prune_non_prematch_predictions directly is idempotent
            assert await prune_non_prematch_predictions(session) == 0
    finally:
        await close_db()


@pytest.mark.asyncio
async def test_signals_keep_already_placed_badge_for_settled_bets(tmp_path: Path) -> None:
    db_file = tmp_path / "settled_badge.sqlite3"
    await close_db()
    await init_db(db_file)
    store = get_config_store()
    old_pw = store.settings.dashboard_password
    store.settings.dashboard_password = ""
    try:
        future = datetime.now(timezone.utc) + timedelta(hours=2)
        async with get_session() as session:
            await upsert_match(
                session,
                {
                    "match_id": "m_badge",
                    "tournament_name": "LCK",
                    "bo_type": 3,
                    "status": "pre_match",
                    "start_time": future,
                    "team_home": "T1",
                    "team_away": "KT",
                    "data_reliability": 0.90,
                    "raw_markets": [],
                },
            )
            await replace_match_predictions(
                session,
                "m_badge",
                [
                    _sample_pred("m_badge", "sig_won", "mkt_full_1", "sel_won", future),
                    _sample_pred("m_badge", "sig_cancel", "mkt_full_2", "sel_cancel", future),
                ],
            )
            session.add_all(
                [
                    BetLedgerRecord(
                        bet_id="bet_settled_won",
                        match_id="m_badge",
                        market_id="mkt_full_1",
                        selection_id="sel_won",
                        match_label="T1 vs KT",
                        round_label="Toàn trận",
                        market_name_vi="Đội thắng",
                        selection_name_vi="BvP",
                        mode="dry_run",
                        stake_k=100.0,
                        expected_odds=1.55,
                        executed_odds=1.55,
                        status="won",
                        profit_k=55.0,
                    ),
                    BetLedgerRecord(
                        bet_id="bet_cancelled_1",
                        match_id="m_badge",
                        market_id="mkt_full_2",
                        selection_id="sel_cancel",
                        match_label="T1 vs KT",
                        round_label="Toàn trận",
                        market_name_vi="Đội thắng",
                        selection_name_vi="BvP",
                        mode="dry_run",
                        stake_k=100.0,
                        expected_odds=1.55,
                        executed_odds=1.55,
                        status="cancelled",
                        profit_k=0.0,
                    ),
                ]
            )

        app = create_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/api/signals", params={"min_win_prob": 0.55})
            assert resp.status_code == 200
            by_sig = {item["signal_id"]: item for item in resp.json()["items"]}
            assert by_sig["sig_won"]["already_placed"] is True
            assert by_sig["sig_won"]["placed_modes"] == ["dry_run"]
            assert by_sig["sig_cancel"]["already_placed"] is False
            assert by_sig["sig_cancel"]["placed_modes"] == []
    finally:
        store.settings.dashboard_password = old_pw
        await close_db()


def test_round_scoped_market_id_avoids_cross_round_duplicate_collision() -> None:
    raw_payload = {
        "id": 99001,
        "game_id": 70,
        "status": 1,
        "round": "bo5",
        "start_time": "2026-12-14 20:00:00",
        "tournament_short_name": "Prime League",
        "team": [
            {"team_id": 1, "team_short_name": "Kanji", "pos": 1},
            {"team_id": 2, "team_short_name": "BvP", "pos": 2},
        ],
        "odds": [
            {"id": 1001, "odds_group_id": 18280, "match_stage": "final", "group_short_name": "Winner", "tag": "win", "team_id": 1, "odds": "3.10", "status": 1},
            {"id": 1002, "odds_group_id": 18280, "match_stage": "final", "group_short_name": "Winner", "tag": "win", "team_id": 2, "odds": "1.33", "status": 1},
            {"id": 2001, "odds_group_id": 18280, "match_stage": "r1", "group_short_name": "Winner", "tag": "win", "team_id": 1, "odds": "2.60", "status": 1},
            {"id": 2002, "odds_group_id": 18280, "match_stage": "r1", "group_short_name": "Winner", "tag": "win", "team_id": 2, "odds": "1.46", "status": 1},
            {"id": 3001, "odds_group_id": 18280, "match_stage": "r2", "group_short_name": "Winner", "tag": "win", "team_id": 1, "odds": "2.50", "status": 1},
            {"id": 3002, "odds_group_id": 18280, "match_stage": "r2", "group_short_name": "Winner", "tag": "win", "team_id": 2, "odds": "1.50", "status": 1},
        ],
    }
    detail = normalize_match_detail(raw_payload, i18n_vi={}, exrate=0.30, include_props=True)
    market_ids = [m.market_id for m in detail.markets]
    assert market_ids == ["mkt_full_18280", "mkt_r1_18280", "mkt_r2_18280"]

    existing = [
        BetLedgerRecord(
            bet_id="b_full",
            match_id="99001",
            market_id="mkt_full_18280",
            selection_id="1002",
            status="pending",
        )
    ]
    assert has_duplicate_market_or_selection(existing, "99001", "mkt_full_18280", "1001") is True
    assert has_duplicate_market_or_selection(existing, "99001", "mkt_r1_18280", "2002") is False
    assert has_duplicate_market_or_selection(existing, "99001", "mkt_r2_18280", "3002") is False


def test_time_window_lock_delayed_prematch_grace_and_non_prematch_block() -> None:
    now = datetime(2026, 12, 14, 13, 15, tzinfo=timezone.utc)

    # Delayed pre-match within 30m grace is allowed when min_mins_before_start=0
    ok_grace, _ = check_time_to_start_lock(
        now - timedelta(minutes=15),
        now_utc=now,
        min_mins_before_start=0,
        max_hours_before_start=3.0,
        match_status="pre_match",
    )
    assert ok_grace is True

    # Past 30m grace is still blocked
    ok_too_late, _ = check_time_to_start_lock(
        now - timedelta(minutes=45),
        now_utc=now,
        min_mins_before_start=0,
        max_hours_before_start=3.0,
        match_status="pre_match",
    )
    assert ok_too_late is False

    # Explicit min_mins_before_start > 0 still blocks past-start consistently
    ok_strict, _ = check_time_to_start_lock(
        now - timedelta(minutes=10),
        now_utc=now,
        min_mins_before_start=10,
        max_hours_before_start=3.0,
        match_status="pre_match",
    )
    assert ok_strict is False

    # Non-pre_match status is ALWAYS blocked even when time window is disabled (0/0)
    ok_live, reason_live = check_time_to_start_lock(
        now + timedelta(minutes=30),
        now_utc=now,
        min_mins_before_start=0,
        max_hours_before_start=0.0,
        match_status="live",
    )
    assert ok_live is False
    assert "trước trận" in reason_live


@pytest.mark.asyncio
async def test_autobet_ignores_finished_match_and_preserves_substantive_skip_reason(tmp_path: Path) -> None:
    db_file = tmp_path / "skip_preserve.sqlite3"
    await close_db()
    await init_db(db_file)
    store = get_config_store()
    old_vals = store.persist_dict()
    try:
        now = datetime.now(timezone.utc)
        async with get_session() as session:
            # 1) Substantive pre-match skip reason is preserved when late time_window skip arrives
            await insert_auto_bet_decision(
                session,
                {
                    "timestamp": now - timedelta(hours=1),
                    "match_id": "m_reason",
                    "market_id": "mkt_r1_1",
                    "selection_id": "sel_r1_1",
                    "match_name": "A vs B",
                    "selection_label": "R1 • Đội thắng: A",
                    "tier": "B",
                    "odds": 1.90,
                    "stake_k": 80.0,
                    "win_prob": 0.58,
                    "ev_pct": 10.2,
                    "mode": "dry_run",
                    "outcome": "skipped",
                    "reason_code": "low_win_prob",
                    "reason_vi": "Tỉ lệ thắng 58.0% thấp hơn ngưỡng 60.0%",
                },
            )
            await insert_auto_bet_decision(
                session,
                {
                    "timestamp": now,
                    "match_id": "m_reason",
                    "market_id": "mkt_r1_1",
                    "selection_id": "sel_r1_1",
                    "match_name": "A vs B",
                    "selection_label": "R1 • Đội thắng: A",
                    "tier": "B",
                    "odds": 1.95,
                    "stake_k": 80.0,
                    "win_prob": 0.58,
                    "ev_pct": 13.1,
                    "mode": "dry_run",
                    "outcome": "skipped",
                    "reason_code": "time_window",
                    "reason_vi": "Quá sát giờ thi đấu (còn 5 phút < tối thiểu 10 phút)",
                },
            )

            # 2) Conversely, early time_window skip IS updated once a substantive skip occurs in-window
            await insert_auto_bet_decision(
                session,
                {
                    "timestamp": now - timedelta(hours=4),
                    "match_id": "m_reason",
                    "market_id": "mkt_r1_2",
                    "selection_id": "sel_r1_2",
                    "match_name": "A vs B",
                    "selection_label": "R1 • Đội thắng: B",
                    "tier": "B",
                    "odds": 1.85,
                    "stake_k": 60.0,
                    "win_prob": 0.57,
                    "ev_pct": 5.45,
                    "mode": "dry_run",
                    "outcome": "skipped",
                    "reason_code": "time_window",
                    "reason_vi": "Còn quá sớm trước giờ thi đấu (còn 4.0 giờ > tối đa 3 giờ)",
                },
            )
            await insert_auto_bet_decision(
                session,
                {
                    "timestamp": now - timedelta(hours=2),
                    "match_id": "m_reason",
                    "market_id": "mkt_r1_2",
                    "selection_id": "sel_r1_2",
                    "match_name": "A vs B",
                    "selection_label": "R1 • Đội thắng: B",
                    "tier": "B",
                    "odds": 1.85,
                    "stake_k": 60.0,
                    "win_prob": 0.57,
                    "ev_pct": 5.45,
                    "mode": "dry_run",
                    "outcome": "skipped",
                    "reason_code": "low_win_prob",
                    "reason_vi": "Tỉ lệ thắng 57.0% thấp hơn ngưỡng 60.0%",
                },
            )

            # 3) Finished match with zombie prediction is silently ignored by AutoBetEngine
            await upsert_match(
                session,
                {
                    "match_id": "m_zombie_fin",
                    "tournament_name": "Prime League",
                    "bo_type": 3,
                    "status": "finished",
                    "start_time": now - timedelta(hours=2),
                    "team_home": "Z1",
                    "team_away": "Z2",
                    "data_reliability": 0.90,
                    "raw_markets": [],
                },
            )
            await replace_match_predictions(
                session,
                "m_zombie_fin",
                [_sample_pred("m_zombie_fin", "sig_z1", "mkt_full_99", "sel_z1", now - timedelta(hours=2))],
            )

        store.settings.auto_bet_enabled = True
        store.settings.auto_bet_mode = "dry_run"
        await AutoBetEngine().evaluate_and_execute(manual_trigger=True)

        async with get_session() as session:
            rows = list(
                (await session.execute(select(AutoBetDecisionRecord).order_by(AutoBetDecisionRecord.id.asc())))
                .scalars()
                .all()
            )
            by_sid = {r.selection_id: r for r in rows}
            assert by_sid["sel_r1_1"].reason_code == "low_win_prob"
            assert "58.0%" in by_sid["sel_r1_1"].reason_vi
            assert by_sid["sel_r1_2"].reason_code == "low_win_prob"
            assert "sel_z1" not in by_sid
    finally:
        for k, v in old_vals.items():
            if hasattr(store.settings, k):
                setattr(store.settings, k, v)
        await close_db()
