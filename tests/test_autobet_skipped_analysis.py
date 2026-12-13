"""Tests for Auto-Bet skipped/blocked counterfactual analysis, dedup, and extended result sync."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator

from httpx import ASGITransport, AsyncClient
import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.app.main import app
from backend.autobet.engine import AutoBetEngine
from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.models import AutoBetDecisionRecord, BetLedgerRecord, MatchRecord
from backend.db.repository import replace_match_predictions, upsert_match


@pytest_asyncio.fixture
async def skipped_client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
    db_file = tmp_path / "skipped_analysis.sqlite3"
    await close_db()
    await init_db(db_file)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    await close_db()


@pytest.mark.asyncio
async def test_skipped_analysis_outcomes_dedup_exclusions_stake_modes_and_buckets(
    skipped_client: AsyncClient,
) -> None:
    store = get_config_store()
    old_vals = store.persist_dict()
    now = datetime.now(timezone.utc)
    try:
        store.settings.auto_bet_min_win_prob = 0.60
        store.settings.auto_bet_min_ev_pct = 2.0

        async with get_session() as session:
            # Match 1: finished with settled outcomes for 4 selections
            await upsert_match(
                session,
                {
                    "match_id": "m_fin_1",
                    "tournament_name": "Prime League",
                    "bo_type": 3,
                    "status": "finished",
                    "start_time": now - timedelta(days=2),
                    "team_home": "Locked In",
                    "team_away": "404 Multigaming e.V.",
                    "data_reliability": 0.85,
                    "archived_predictions": [
                        {
                            "selection_id": "sel_wp_win",
                            "market_id": "mkt_1",
                            "round_label": "Toàn trận",
                            "market_name_vi": "Đội thắng",
                            "selection_name_vi": "404 Multigaming e.V.",
                            "win_prob": 0.563,
                            "ev_pct": 3.4,
                        },
                        {
                            "selection_id": "sel_ev_lost",
                            "market_id": "mkt_2",
                            "round_label": "Toàn trận",
                            "market_name_vi": "Điểm chấp bản đồ",
                            "selection_name_vi": "BvP +1.5",
                            "win_prob": 0.64,
                            "ev_pct": 1.5,
                        },
                        {
                            "selection_id": "sel_blk_win",
                            "market_id": "mkt_3",
                            "round_label": "R1",
                            "market_name_vi": "Thời gian",
                            "selection_name_vi": ">31",
                            "win_prob": 0.62,
                            "ev_pct": 4.2,
                        },
                        {
                            "selection_id": "sel_later_placed",
                            "market_id": "mkt_4",
                            "round_label": "R1",
                            "market_name_vi": "Điểm chấp 10 kills",
                            "selection_name_vi": "BvP +2.5",
                            "win_prob": 0.66,
                            "ev_pct": 6.0,
                        },
                    ],
                    "settlement_results": {
                        "sel_wp_win": "won",
                        "sel_ev_lost": "lost",
                        "sel_blk_win": "won",
                        "sel_later_placed": "lost",
                    },
                },
            )
            # Match 2: older match (15 days ago) with void outcome for time-range filter test
            await upsert_match(
                session,
                {
                    "match_id": "m_old_15d",
                    "tournament_name": "Old Cup",
                    "bo_type": 3,
                    "status": "finished",
                    "start_time": now - timedelta(days=15),
                    "team_home": "Alpha",
                    "team_away": "Beta",
                    "data_reliability": 0.80,
                    "settlement_results": {"sel_old_lost": "lost"},
                },
            )
            # Match 3: started match with no outcome yet -> pending + unresolved_matches_count
            await upsert_match(
                session,
                {
                    "match_id": "m_pend_1",
                    "tournament_name": "Live League",
                    "bo_type": 3,
                    "status": "started",
                    "start_time": now - timedelta(hours=2),
                    "team_home": "Team X",
                    "team_away": "Team Y",
                    "data_reliability": 0.75,
                    "settlement_results": {},
                },
            )

            # Actually placed bet on sel_later_placed (must exclude its skipped record!)
            session.add(
                BetLedgerRecord(
                    bet_id="bet_dry_placed_1",
                    match_id="m_fin_1",
                    market_id="mkt_4",
                    selection_id="sel_later_placed",
                    match_label="Locked In vs 404 Multigaming e.V.",
                    round_label="R1",
                    market_name_vi="Điểm chấp 10 kills",
                    selection_name_vi="BvP +2.5",
                    mode="dry_run",
                    stake_k=100.0,
                    executed_odds=1.87,
                    status="lost",
                    profit_k=-100.0,
                    placed_at=now - timedelta(days=2),
                )
            )

            # Seed decisions (including legacy row without selection_id/win_prob, duplicate blocked rows, duplicate skip, and later-placed skip)
            session.add_all(
                [
                    # 1) Legacy row: no selection_id, no reason_code, no win_prob stored -> resolved from archived_predictions + reason_vi!
                    # Won: Kelly stake 200 @ 2.40 => +280.0 K; Flat 100 @ 2.40 => +140.0 K
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(days=2, hours=1),
                        match_id="m_fin_1",
                        match_name="Locked In vs 404 Multigaming e.V.",
                        selection_label="Toàn trận • Đội thắng: 404 Multigaming e.V.",
                        tier="B",
                        odds=2.40,
                        stake_k=200.0,
                        mode="dry_run",
                        outcome="skipped",
                        reason_vi="Tỉ lệ thắng 56.3% thấp hơn ngưỡng 60.0%",
                    ),
                    # 2) EV low skip -> Lost: Kelly stake 50 @ 1.43 => -50.0 K; Flat 100 => -100.0 K
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(days=2),
                        match_id="m_fin_1",
                        market_id="mkt_2",
                        selection_id="sel_ev_lost",
                        match_name="Locked In vs 404 Multigaming e.V.",
                        selection_label="Toàn trận • Điểm chấp bản đồ: BvP +1.5",
                        tier="B",
                        odds=1.43,
                        stake_k=50.0,
                        win_prob=0.64,
                        ev_pct=1.50,
                        mode="dry_run",
                        outcome="skipped",
                        reason_code="low_ev",
                        reason_vi="EV +1.50% thấp hơn ngưỡng +2.00%",
                    ),
                    # 3) TWO legacy blocked rows for the same selection -> must deduplicate to the newest (stake 80 @ 1.90 => +72.0 K Kelly; +90.0 K Flat)
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(days=2, minutes=30),
                        match_id="m_fin_1",
                        market_id="mkt_3",
                        selection_id="sel_blk_win",
                        match_name="Locked In vs 404 Multigaming e.V.",
                        selection_label="R1 • Thời gian: >31",
                        tier="A",
                        odds=1.80,
                        stake_k=60.0,
                        win_prob=0.62,
                        ev_pct=4.2,
                        mode="dry_run",
                        outcome="blocked",
                        reason_code="blocked_risk",
                        reason_vi="Vượt trần vốn ngày (old)",
                    ),
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(days=2, minutes=10),
                        match_id="m_fin_1",
                        market_id="mkt_3",
                        selection_id="sel_blk_win",
                        match_name="Locked In vs 404 Multigaming e.V.",
                        selection_label="R1 • Thời gian: >31",
                        tier="A",
                        odds=1.90,
                        stake_k=80.0,
                        win_prob=0.62,
                        ev_pct=4.2,
                        mode="dry_run",
                        outcome="blocked",
                        reason_code="blocked_risk",
                        reason_vi="Vượt trần vốn ngày (newest)",
                    ),
                    # 4) Excluded: later placed in bet_ledger
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(days=2, hours=4),
                        match_id="m_fin_1",
                        market_id="mkt_4",
                        selection_id="sel_later_placed",
                        match_name="Locked In vs 404 Multigaming e.V.",
                        selection_label="R1 • Điểm chấp 10 kills: BvP +2.5",
                        tier="A",
                        odds=1.87,
                        stake_k=100.0,
                        mode="dry_run",
                        outcome="skipped",
                        reason_code="time_window",
                        reason_vi="Còn quá sớm trước giờ thi đấu (còn 4.0 giờ > tối đa 3 giờ)",
                    ),
                    # 5) Excluded: anti-duplicate skip
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(days=2),
                        match_id="m_fin_1",
                        market_id="mkt_4",
                        selection_id="sel_later_placed",
                        match_name="Locked In vs 404 Multigaming e.V.",
                        selection_label="R1 • Điểm chấp 10 kills: BvP +2.5",
                        tier="A",
                        odds=1.87,
                        stake_k=100.0,
                        mode="dry_run",
                        outcome="skipped",
                        reason_code="duplicate",
                        reason_vi="Đã vào kèo/lựa chọn này trước đó (Khóa chống vào trùng)",
                    ),
                    # 6) Pending decision on started match
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(hours=3),
                        match_id="m_pend_1",
                        market_id="mkt_p1",
                        selection_id="sel_pend_1",
                        match_name="Team X vs Team Y",
                        selection_label="R1 • Đội thắng: Team X",
                        tier="B",
                        odds=1.85,
                        stake_k=70.0,
                        win_prob=0.54,
                        ev_pct=-0.10,
                        mode="dry_run",
                        outcome="skipped",
                        reason_code="low_win_prob",
                        reason_vi="Tỉ lệ thắng 54.0% thấp hơn ngưỡng 60.0%",
                    ),
                    # 7) 15-day-old live skipped decision -> excluded from days=7, included in days=30
                    AutoBetDecisionRecord(
                        timestamp=now - timedelta(days=15),
                        match_id="m_old_15d",
                        market_id="mkt_old",
                        selection_id="sel_old_lost",
                        match_name="Alpha vs Beta",
                        selection_label="Toàn trận • Đội thắng: Alpha",
                        tier="B",
                        odds=2.00,
                        stake_k=120.0,
                        win_prob=0.585,
                        ev_pct=0.5,
                        mode="live",
                        outcome="skipped",
                        reason_code="low_win_prob",
                        reason_vi="Tỉ lệ thắng 58.5% thấp hơn ngưỡng 60.0%",
                    ),
                ]
            )

        # Query days=7, stake_mode=kelly
        resp_7 = await skipped_client.get(
            "/api/autobet/skipped-analysis",
            params={"days": "7", "mode": "all", "stake_mode": "kelly"},
        )
        assert resp_7.status_code == 200
        body7 = resp_7.json()

        # Included in 7d: sel_wp_win (won +280), sel_ev_lost (lost -50), sel_blk_win deduped (won +72), sel_pend_1 (pending)
        s7 = body7["summary"]
        assert s7["total_decisions"] == 4
        assert s7["decided_count"] == 3
        assert s7["won_count"] == 2
        assert s7["lost_count"] == 1
        assert s7["pending_count"] == 1
        assert s7["hit_rate"] == pytest.approx(2 / 3, abs=1e-4)
        assert s7["total_staked_k"] == pytest.approx(330.0, abs=0.01)  # 200 + 50 + 80
        assert s7["net_profit_k"] == pytest.approx(302.0, abs=0.01)    # 280 - 50 + 72
        assert s7["roi_pct"] == pytest.approx((302.0 / 330.0) * 100.0, abs=0.02)
        assert s7["unresolved_matches_count"] == 1

        # Verify newest blocked record won dedup
        blk_item = next(it for it in body7["items"] if it["reason_code"] == "blocked_risk")
        assert blk_item["reason_vi"] == "Vượt trần vốn ngày (newest)"
        assert blk_item["effective_stake_k"] == 80.0
        assert blk_item["hypothetical_profit_k"] == pytest.approx(72.0, abs=0.01)

        # Verify threshold bucket highlighting (min_win_prob=0.60, min_ev_pct=2.0)
        wp_55_58 = next(b for b in body7["win_prob_buckets"] if b["key"] == "55_58")
        assert wp_55_58["below_threshold"] is True
        assert wp_55_58["decided"] == 1
        assert wp_55_58["won"] == 1
        wp_ge_60 = next(b for b in body7["win_prob_buckets"] if b["key"] == "ge_60")
        assert wp_ge_60["below_threshold"] is False
        assert wp_ge_60["decided"] == 2

        ev_1_2 = next(b for b in body7["ev_buckets"] if b["key"] == "1_2")
        assert ev_1_2["below_threshold"] is True
        assert ev_1_2["decided"] == 1
        assert ev_1_2["lost"] == 1
        ev_2_5 = next(b for b in body7["ev_buckets"] if b["key"] == "2_5")
        assert ev_2_5["below_threshold"] is False

        # Switch to Flat 100K stake mode on same 7d window
        resp_flat = await skipped_client.get(
            "/api/autobet/skipped-analysis",
            params={"days": "7", "mode": "all", "stake_mode": "flat"},
        )
        assert resp_flat.status_code == 200
        s_flat = resp_flat.json()["summary"]
        assert s_flat["total_staked_k"] == pytest.approx(300.0, abs=0.01)
        assert s_flat["net_profit_k"] == pytest.approx(130.0, abs=0.01)  # +140 - 100 + 90
        assert s_flat["roi_pct"] == pytest.approx((130.0 / 300.0) * 100.0, abs=0.02)

        # Switch to days=30 -> picks up the 15-day-old live decision too; filter mode=live isolates it
        resp_30_live = await skipped_client.get(
            "/api/autobet/skipped-analysis",
            params={"days": "30", "mode": "live", "stake_mode": "kelly"},
        )
        assert resp_30_live.status_code == 200
        b_live = resp_30_live.json()
        assert b_live["summary"]["total_decisions"] == 1
        assert b_live["summary"]["lost_count"] == 1
        assert b_live["summary"]["net_profit_k"] == pytest.approx(-120.0, abs=0.01)

        # Local filter reason=low_win_prob + result=won keeps global summary intact while filtering items & result_counts
        resp_local = await skipped_client.get(
            "/api/autobet/skipped-analysis",
            params={"days": "7", "reason": "low_win_prob", "result": "won"},
        )
        assert resp_local.status_code == 200
        b_local = resp_local.json()
        assert b_local["summary"]["total_decisions"] == 4  # Layer 1 global untouched
        assert b_local["result_counts"] == {"all": 2, "settled": 1, "won": 1, "lost": 0, "void": 0, "pending": 1}
        assert b_local["total"] == 1
        assert b_local["items"][0]["actual_result"] == "won"
    finally:
        for k, v in old_vals.items():
            setattr(store.settings, k, v)


@pytest.mark.asyncio
async def test_skipped_sync_results_covers_overdue_pre_match_and_missing_finished_outcomes(
    skipped_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.services import match_result_service as mrs

    now = datetime.now(timezone.utc)
    async with get_session() as session:
        # 1) Overdue pre_match (start_time < now, e.g. auto-scan was paused)
        await upsert_match(
            session,
            {
                "match_id": "m_overdue_pre",
                "tournament_name": "LCK",
                "bo_type": 3,
                "status": "pre_match",
                "start_time": now - timedelta(days=12),
                "team_home": "T1",
                "team_away": "KT",
                "settlement_results": {},
            },
        )
        # 2) Finished match that lacks settlement_results_json
        await upsert_match(
            session,
            {
                "match_id": "m_fin_empty",
                "tournament_name": "LPL",
                "bo_type": 3,
                "status": "finished",
                "start_time": now - timedelta(days=10),
                "team_home": "BLG",
                "team_away": "TES",
                "settlement_results": {},
            },
        )
        session.add_all(
            [
                AutoBetDecisionRecord(
                    timestamp=now - timedelta(days=12),
                    match_id="m_overdue_pre",
                    selection_id="sel_pre_1",
                    match_name="T1 vs KT",
                    selection_label="Toàn trận • Đội thắng: T1",
                    tier="B",
                    odds=1.80,
                    stake_k=100.0,
                    win_prob=0.57,
                    ev_pct=2.6,
                    mode="dry_run",
                    outcome="skipped",
                    reason_code="low_win_prob",
                    reason_vi="Tỉ lệ thắng 57.0% thấp hơn ngưỡng 60.0%",
                ),
                AutoBetDecisionRecord(
                    timestamp=now - timedelta(days=10),
                    match_id="m_fin_empty",
                    selection_id="sel_fin_1",
                    match_name="BLG vs TES",
                    selection_label="R1 • Thời gian: >31",
                    tier="B",
                    odds=1.95,
                    stake_k=100.0,
                    win_prob=0.61,
                    ev_pct=1.4,
                    mode="dry_run",
                    outcome="skipped",
                    reason_code="low_ev",
                    reason_vi="EV +1.40% thấp hơn ngưỡng +2.00%",
                ),
            ]
        )

    captured_ids: list[str] = []

    async def fake_fetch(match_ids: list[str], date_hints: dict[str, str]) -> dict[str, dict]:
        captured_ids.extend(match_ids)
        return {
            "m_overdue_pre": {
                "status": "finished",
                "home_score": 2,
                "away_score": 0,
                "round_scores": {},
                "selection_outcomes": {"sel_pre_1": "won"},
            },
            "m_fin_empty": {
                "status": "finished",
                "home_score": 2,
                "away_score": 1,
                "round_scores": {},
                "selection_outcomes": {"sel_fin_1": "lost"},
            },
        }

    monkeypatch.setattr(mrs, "_fetch_upstream_results", fake_fetch)

    sync_resp = await skipped_client.post(
        "/api/autobet/skipped-analysis/sync-results", params={"days": "all"}
    )
    assert sync_resp.status_code == 200
    sync_body = sync_resp.json()
    assert sync_body["ok"] is True
    assert set(captured_ids) == {"m_overdue_pre", "m_fin_empty"}
    assert sync_body["updated"] == 2
    assert sync_body["finished"] == 2

    # Now skipped-analysis reflects both settled outcomes!
    ana_resp = await skipped_client.get("/api/autobet/skipped-analysis", params={"days": "all"})
    assert ana_resp.status_code == 200
    summary = ana_resp.json()["summary"]
    assert summary["won_count"] == 1
    assert summary["lost_count"] == 1
    assert summary["pending_count"] == 0
    assert summary["unresolved_matches_count"] == 0


@pytest.mark.asyncio
async def test_already_placed_bet_does_not_log_time_window_skip(tmp_path: Path) -> None:
    db_file = tmp_path / "dup_order.sqlite3"
    await close_db()
    await init_db(db_file)
    store = get_config_store()
    old_vals = store.persist_dict()
    try:
        store.settings.auto_bet_enabled = True
        store.settings.auto_bet_mode = "dry_run"
        store.settings.auto_bet_allowed_tiers = ["S", "A", "B"]
        store.settings.auto_bet_min_win_prob = 0.60
        store.settings.auto_bet_min_ev_pct = 2.0
        store.settings.auto_bet_min_mins_before_start = 10
        store.settings.auto_bet_max_hours_before_start = 3.0

        now = datetime.now(timezone.utc)
        soon = now + timedelta(minutes=2)  # Inside <10m time window!
        async with get_session() as session:
            await upsert_match(
                session,
                {
                    "match_id": "m_dup_time",
                    "tournament_name": "LEC",
                    "bo_type": 3,
                    "status": "pre_match",
                    "start_time": soon,
                    "team_home": "G2",
                    "team_away": "FNC",
                    "data_reliability": 0.90,
                    "raw_markets": [
                        {
                            "market_id": "mkt_dt",
                            "market_type": "match_winner",
                            "round_label": "Toàn trận",
                            "market_name_vi": "Đội thắng",
                            "selections": [
                                {"selection_id": "sel_dt", "name_vi": "G2", "decimal_odds": 1.85}
                            ],
                        }
                    ],
                },
            )
            await replace_match_predictions(
                session,
                "m_dup_time",
                [
                    {
                        "signal_id": "sig_dt",
                        "market_id": "mkt_dt",
                        "selection_id": "sel_dt",
                        "tournament": "LEC",
                        "bo_format": "BO3",
                        "team_a": "G2",
                        "team_b": "FNC",
                        "round_label": "Toàn trận",
                        "market_name_vi": "Đội thắng",
                        "market_category": "main",
                        "market_type": "match_winner",
                        "selection_name_vi": "G2",
                        "decimal_odds": 1.85,
                        "win_prob": 0.65,
                        "ev_pct": 20.25,
                        "data_reliability": 0.90,
                        "kelly_stake_k": 100.0,
                        "min_stake_k": 34.0,
                        "max_stake_k": 500.0,
                        "tier": "A",
                        "start_time": soon,
                    }
                ],
            )
            # Simulate bet already placed earlier when time window was open
            session.add(
                BetLedgerRecord(
                    bet_id="bet_dry_existing",
                    match_id="m_dup_time",
                    market_id="mkt_dt",
                    selection_id="sel_dt",
                    match_label="G2 vs FNC",
                    round_label="Toàn trận",
                    market_name_vi="Đội thắng",
                    selection_name_vi="G2",
                    mode="dry_run",
                    stake_k=100.0,
                    executed_odds=1.85,
                    status="pending",
                    placed_at=now - timedelta(minutes=30),
                )
            )

        eng = AutoBetEngine()
        await eng.evaluate_and_execute(manual_trigger=True)

        async with get_session() as session:
            decs = list(
                (
                    await session.execute(
                        select(AutoBetDecisionRecord).where(AutoBetDecisionRecord.match_id == "m_dup_time")
                    )
                )
                .scalars()
                .all()
            )
            assert len(decs) == 1
            assert decs[0].reason_code == "duplicate"
            assert "Quá sát giờ" not in decs[0].reason_vi
            assert decs[0].selection_id == "sel_dt"
            assert decs[0].win_prob == pytest.approx(0.65, abs=1e-4)
            assert decs[0].ev_pct == pytest.approx(20.25, abs=1e-2)
    finally:
        for k, v in old_vals.items():
            setattr(store.settings, k, v)
        await close_db()
