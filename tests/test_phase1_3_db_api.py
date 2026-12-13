"""Phase 1-3 unit & integration tests for DB migrations, delta snapshots, CLV, backup, session_valid, signals, and ledger."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from backend.app.main import create_app
from backend.config import get_config_store
from backend.db.engine import backup_sqlite_db, close_db, get_session, init_db
from backend.db.models import BetLedgerRecord, MarketSnapshotRecord, MatchRecord, PredictionRecord
from backend.db.repository import (
    add_market_snapshots,
    archive_stale_matches,
    compute_clv_pct,
    prune_old_snapshots,
    replace_match_predictions,
    stamp_closing_lines_for_match,
    upsert_match,
)
from backend.scheduler.events import get_event_bus


@pytest_asyncio.fixture
async def isolated_api(tmp_path: Path):
    db_file = tmp_path / "phase_db_api.sqlite3"
    store = get_config_store()
    old_db = store.settings.db_path
    old_sched = store.settings.scheduler_enabled
    old_live = store.settings.allow_live_execution
    old_vals = store.persist_dict()
    bus = get_event_bus()
    old_sess_valid = bus.state.account_session_valid
    old_bal = bus.state.account_balance_k

    store.settings.db_path = db_file
    store.settings.scheduler_enabled = False
    store.settings.allow_live_execution = False

    await close_db()
    await init_db(db_file)
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client, db_file

    await close_db()
    store.settings.db_path = old_db
    store.settings.scheduler_enabled = old_sched
    store.settings.allow_live_execution = old_live
    for k, v in old_vals.items():
        setattr(store.settings, k, v)
    bus.state.account_session_valid = old_sess_valid
    bus.state.account_balance_k = old_bal


@pytest.mark.asyncio
async def test_session_valid_false_not_masked_by_configured_creds(isolated_api) -> None:
    client, _ = isolated_api
    bus = get_event_bus()
    bus.state.account_session_valid = False

    resp = await client.get("/api/system/status")
    assert resp.status_code == 200
    assert resp.json()["account"]["session_valid"] is False

    bus.state.account_session_valid = True
    resp2 = await client.get("/api/system/status")
    assert resp2.status_code == 200
    assert resp2.json()["account"]["session_valid"] is True


@pytest.mark.asyncio
async def test_idempotent_sqlite_alter_table_migration_and_online_backup(tmp_path: Path) -> None:
    legacy_db = tmp_path / "legacy.sqlite3"
    conn = sqlite3.connect(str(legacy_db))
    try:
        conn.execute(
            """
            CREATE TABLE market_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                match_id VARCHAR(64),
                market_id VARCHAR(64),
                selection_id VARCHAR(64),
                round_label VARCHAR(32),
                market_name VARCHAR(256),
                market_category VARCHAR(32),
                selection_name VARCHAR(256),
                line VARCHAR(32),
                decimal_odds FLOAT,
                implied_prob_devig FLOAT,
                overround FLOAT,
                captured_at DATETIME
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE bet_ledger (
                bet_id VARCHAR(64) PRIMARY KEY,
                signal_id VARCHAR(128),
                match_id VARCHAR(64),
                market_id VARCHAR(64),
                selection_id VARCHAR(64),
                match_label VARCHAR(256),
                tournament VARCHAR(256),
                round_label VARCHAR(32),
                market_name_vi VARCHAR(256),
                selection_name_vi VARCHAR(256),
                mode VARCHAR(16),
                stake_k FLOAT,
                expected_odds FLOAT,
                executed_odds FLOAT,
                potential_payout_k FLOAT,
                win_prob_at_bet FLOAT,
                ev_pct_at_bet FLOAT,
                tier VARCHAR(16),
                status VARCHAR(32),
                profit_k FLOAT,
                raybet_order_id VARCHAR(128),
                raw_response_json TEXT,
                placed_at DATETIME,
                settled_at DATETIME
            )
            """
        )
        conn.commit()
    finally:
        conn.close()

    await close_db()
    await init_db(legacy_db)
    # Run a second time to guarantee idempotency
    await init_db(legacy_db)

    conn = sqlite3.connect(str(legacy_db))
    try:
        snap_cols = {row[1] for row in conn.execute("PRAGMA table_info(market_snapshots)").fetchall()}
        bet_cols = {row[1] for row in conn.execute("PRAGMA table_info(bet_ledger)").fetchall()}
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    finally:
        conn.close()

    assert {"is_opening", "is_closing"}.issubset(snap_cols)
    assert {"market_type", "market_category", "source", "closing_odds", "closing_devig_prob", "clv_pct", "implied_prob_devig_at_bet"}.issubset(bet_cols)
    assert "auto_bet_decisions" in tables

    # Online backup & old backup pruning
    backups_dir = tmp_path / "backups"
    backups_dir.mkdir()
    stale_file = backups_dir / "raybet_backup_20200101_000000.sqlite3"
    stale_file.write_bytes(b"old")
    old_mtime = (datetime.now(timezone.utc) - timedelta(days=30)).timestamp()
    import os
    os.utime(stale_file, (old_mtime, old_mtime))

    info = backup_sqlite_db(legacy_db, backups_dir=backups_dir, keep_days=7)
    assert info["ok"] is True
    assert Path(info["backup_path"]).exists()
    assert info["size_bytes"] > 0
    assert info["pruned_count"] == 1
    assert not stale_file.exists()
    await close_db()


@pytest.mark.asyncio
async def test_backup_api_endpoint(isolated_api) -> None:
    client, db_file = isolated_api
    resp = await client.post("/api/system/backup")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert Path(body["backup_path"]).exists()
    assert Path(body["backup_path"]).parent == (db_file.parent / "backups").resolve()


@pytest.mark.asyncio
async def test_delta_snapshotting_and_retention_keeps_opening_closing(isolated_api) -> None:
    _, _ = isolated_api
    base_ts = datetime.now(timezone.utc) - timedelta(days=30)

    async with get_session() as session:
        # 1. Opening snapshot inserted with is_opening=True
        n1 = await add_market_snapshots(
            session,
            [{
                "match_id": "m_snap", "market_id": "mk1", "selection_id": "s1",
                "decimal_odds": 1.80, "implied_prob_devig": 0.52, "captured_at": base_ts,
            }],
        )
        assert n1 == 1

        # 2. Unchanged odds 10 mins later -> skipped!
        n2 = await add_market_snapshots(
            session,
            [{
                "match_id": "m_snap", "market_id": "mk1", "selection_id": "s1",
                "decimal_odds": 1.80, "implied_prob_devig": 0.52, "captured_at": base_ts + timedelta(minutes=10),
            }],
        )
        assert n2 == 0

        # 3. Changed odds 15 mins later -> inserted!
        n3 = await add_market_snapshots(
            session,
            [{
                "match_id": "m_snap", "market_id": "mk1", "selection_id": "s1",
                "decimal_odds": 1.72, "implied_prob_devig": 0.55, "captured_at": base_ts + timedelta(minutes=15),
            }],
        )
        assert n3 == 1

        # 4. Same odds >60 mins later -> inserted as heartbeat snapshot (and marked closing)
        n4 = await add_market_snapshots(
            session,
            [{
                "match_id": "m_snap", "market_id": "mk1", "selection_id": "s1",
                "decimal_odds": 1.72, "implied_prob_devig": 0.55, "is_closing": True,
                "captured_at": base_ts + timedelta(minutes=80),
            }],
        )
        assert n4 == 1

    async with get_session() as session:
        pruned = await prune_old_snapshots(session, retention_days=21)
        assert pruned == 1  # Only the intermediate non-opening/non-closing row removed

    async with get_session() as session:
        remaining = list(
            (await session.execute(select(MarketSnapshotRecord).where(MarketSnapshotRecord.match_id == "m_snap")))
            .scalars()
            .all()
        )
        assert len(remaining) == 2
        assert any(r.is_opening for r in remaining)
        assert any(r.is_closing for r in remaining)


@pytest.mark.asyncio
async def test_archive_stale_matches_and_clv_stamping(isolated_api) -> None:
    _, _ = isolated_api
    now = datetime.now(timezone.utc)
    async with get_session() as session:
        await upsert_match(session, {"match_id": "m_old", "tournament_name": "LCK", "status": "pre_match", "team_home": "T1", "team_away": "KT"})
        await upsert_match(session, {"match_id": "m_live_keep", "tournament_name": "LCK", "status": "pre_match", "team_home": "GEN", "team_away": "HLE"})
        await replace_match_predictions(
            session,
            "m_old",
            [{
                "signal_id": "sig_old_1", "market_id": "mk_old", "selection_id": "sel_old",
                "team_a": "T1", "team_b": "KT", "decimal_odds": 1.85, "implied_prob_devig": 0.51,
                "win_prob": 0.66, "ev_pct": 12.0, "tier": "S", "data_reliability": 0.85,
            }],
        )
        await add_market_snapshots(
            session,
            [{
                "match_id": "m_old", "market_id": "mk_old", "selection_id": "sel_old",
                "decimal_odds": 1.65, "implied_prob_devig": 0.58, "captured_at": now,
            }],
        )
        session.add(
            BetLedgerRecord(
                bet_id="bet_clv_1", match_id="m_old", market_id="mk_old", selection_id="sel_old",
                mode="dry_run", stake_k=40.0, expected_odds=1.85, executed_odds=1.85,
                implied_prob_devig_at_bet=0.51, potential_payout_k=74.0, status="pending",
            )
        )

    async with get_session() as session:
        archived = await archive_stale_matches(session, {"m_live_keep"})
        assert archived == 1

    async with get_session() as session:
        m_old = await session.get(MatchRecord, "m_old")
        m_keep = await session.get(MatchRecord, "m_live_keep")
        preds = list((await session.execute(select(PredictionRecord).where(PredictionRecord.match_id == "m_old"))).scalars().all())
        bet = await session.get(BetLedgerRecord, "bet_clv_1")
        snap = (await session.execute(select(MarketSnapshotRecord).where(MarketSnapshotRecord.match_id == "m_old"))).scalar_one()

        assert m_old is not None and m_old.status == "started"
        assert m_keep is not None and m_keep.status == "pre_match"
        assert preds == []
        assert snap.is_closing is True
        assert bet is not None
        assert bet.closing_odds == pytest.approx(1.65, abs=1e-4)
        assert bet.closing_devig_prob == pytest.approx(0.58, abs=1e-4)
        assert bet.clv_pct == pytest.approx(7.0, abs=0.01)
        assert compute_clv_pct(0.51, 0.58) == 7.0
        assert compute_clv_pct(None, 0.58) is None


@pytest.mark.asyncio
async def test_signals_filtering_already_placed_and_ledger_utcp7_csv_replay(isolated_api) -> None:
    client, _ = isolated_api
    # 18:30 UTC on Dec 9 == 01:30 UTC+7 on Dec 10!
    utc_late = datetime(2026, 12, 9, 18, 30, 0, tzinfo=timezone.utc)
    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_f1", "tournament_name": "LCK Cup", "status": "pre_match",
                "team_home": "T1", "team_away": "DK", "start_time": utc_late + timedelta(hours=3),
                "raw_markets": [{
                    "market_id": "mk_f1", "market_type": "total_kills_ou", "market_category": "prop",
                    "round_label": "R1", "market_name_vi": "Giết địch tổng số",
                    "selections": [{"selection_id": "sel_f1", "name_vi": "<27.5", "decimal_odds": 1.75, "min_stake_k": 34.0, "max_stake_k": 500.0}],
                }],
            },
        )
        await replace_match_predictions(
            session,
            "m_f1",
            [
                {
                    "signal_id": "sig_f1", "market_id": "mk_f1", "selection_id": "sel_f1",
                    "tournament": "LCK Cup", "team_a": "T1", "team_b": "DK",
                    "round_label": "R1", "market_name_vi": "Giết địch tổng số", "market_category": "prop",
                    "market_type": "total_kills_ou", "selection_name_vi": "<27.5",
                    "decimal_odds": 1.75, "implied_prob_devig": 0.54, "win_prob": 0.69, "ev_pct": 20.75,
                    "data_reliability": 0.85, "data_reliability_label": "high",
                    "kelly_stake_k": 36.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S",
                    "start_time": utc_late + timedelta(hours=3),
                },
                {
                    "signal_id": "sig_low", "market_id": "mk_low", "selection_id": "sel_low",
                    "tournament": "Caster Cup", "team_a": "OIG", "team_b": "WEG",
                    "round_label": "Toàn trận", "market_name_vi": "Đội thắng", "market_category": "main",
                    "market_type": "match_winner", "selection_name_vi": "WEG",
                    "decimal_odds": 1.70, "implied_prob_devig": 0.56, "win_prob": 0.64, "ev_pct": 8.8,
                    "data_reliability": 0.20, "data_reliability_label": "low",
                    "kelly_stake_k": 34.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "B",
                    "start_time": utc_late + timedelta(hours=1),
                },
            ],
        )

    # Filter hide_low_data, search, tournament
    r_all = await client.get("/api/signals", params={"min_win_prob": 0.55, "hide_low_data": True, "search": "T1", "tournament": "LCK"})
    assert r_all.status_code == 200
    items = r_all.json()["items"]
    assert len(items) == 1
    assert items[0]["signal_id"] == "sig_f1"
    assert items[0]["already_placed"] is False
    assert items[0]["placed_modes"] == []

    # Place a dry-run bet on sig_f1 -> already_placed becomes True with ["dry_run"]
    placed = await client.post(
        "/api/bets/place",
        json={
            "match_id": "m_f1", "market_id": "mk_f1", "selection_id": "sel_f1", "signal_id": "sig_f1",
            "stake_k": 36.0, "expected_odds": 1.75, "mode": "dry_run", "dry_run": True, "confirm_live": False,
        },
    )
    assert placed.status_code == 200

    r_after = await client.get("/api/signals", params={"min_win_prob": 0.55, "hide_low_data": True})
    assert r_after.json()["items"][0]["already_placed"] is True
    assert r_after.json()["items"][0]["placed_modes"] == ["dry_run"]

    # Insert settled bets at 18:30 UTC Dec 9 (= Dec 10 UTC+7) with CLV & source metadata
    async with get_session() as session:
        session.add(
            BetLedgerRecord(
                bet_id="bet_vn_tz_1", match_id="m_f1", market_id="mk_f1", selection_id="sel_f1",
                match_label="T1 vs DK", tournament="LCK Cup", round_label="R1",
                market_type="total_kills_ou", market_category="prop", source="auto_bet",
                market_name_vi="Giết địch tổng số", selection_name_vi="<27.5",
                mode="dry_run", stake_k=40.0, expected_odds=1.80, executed_odds=1.80,
                potential_payout_k=72.0, win_prob_at_bet=0.68, ev_pct_at_bet=22.4,
                implied_prob_devig_at_bet=0.53, closing_odds=1.70, closing_devig_prob=0.57, clv_pct=4.0,
                tier="S", status="won", profit_k=32.0, placed_at=utc_late, settled_at=utc_late + timedelta(hours=1),
            )
        )

    ledger_resp = await client.get("/api/bets", params={"mode": "dry_run"})
    assert ledger_resp.status_code == 200
    led = ledger_resp.json()
    assert led["summary"]["avg_clv_pct"] == pytest.approx(4.0, abs=0.01)
    assert led["summary"]["clv_sample_count"] == 1
    assert any(pt["date"] == "2026-12-10" for pt in led["equity_curve"])
    assert set(led["breakdowns"].keys()) == {"by_tier", "by_category", "by_market_type", "by_tournament", "by_source"}
    assert any(row["key"] == "auto_bet" for row in led["breakdowns"]["by_source"])

    # CSV export with UTF-8 BOM
    csv_resp = await client.get("/api/bets/export.csv", params={"mode": "dry_run"})
    assert csv_resp.status_code == 200
    assert csv_resp.content.startswith(b"\xef\xbb\xbf")
    csv_text = csv_resp.content.decode("utf-8-sig")
    assert "bet_vn_tz_1" in csv_text
    assert "clv_pct" in csv_text

    # Replay backtest endpoint
    bt_resp = await client.post("/api/backtest/run", json={"mode": "replay"})
    assert bt_resp.status_code == 200
    bt = bt_resp.json()
    assert bt["mode"] == "replay"
    assert bt["sample_bets"] == 1
    assert bt["avg_clv_pct"] == pytest.approx(4.0, abs=0.01)


@pytest.mark.asyncio
async def test_auto_bet_source_enforces_integer_stake_flooring_in_bet_service(isolated_api) -> None:
    from backend.app.schemas import BetPlaceRequest
    from backend.app.services.bet_service import place_bet

    _, _ = isolated_api
    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_int", "tournament_name": "LCK", "status": "pre_match",
                "team_home": "T1", "team_away": "GEN",
                "raw_markets": [{
                    "market_id": "mk_int", "market_type": "map_winner", "market_category": "main",
                    "round_label": "R1", "market_name_vi": "Đội thắng R1",
                    "selections": [{"selection_id": "sel_int", "name_vi": "T1", "decimal_odds": 1.75, "min_stake_k": 34.0, "max_stake_k": 500.0}],
                }],
            },
        )
        res = await place_bet(
            session,
            BetPlaceRequest(
                match_id="m_int", market_id="mk_int", selection_id="sel_int",
                stake_k=41.85, expected_odds=1.75, mode="dry_run", dry_run=True, confirm_live=False,
            ),
            source="auto_bet",
        )
        assert res["stake_k"] == 41.0
        assert res["source"] == "auto_bet"
        rec = await session.get(BetLedgerRecord, res["bet_id"])
        assert rec is not None and rec.stake_k == 41.0 and rec.source == "auto_bet"


@pytest.mark.asyncio
async def test_dual_live_and_dry_run_dedupe_replay_match_stats_and_mode_counts(isolated_api) -> None:
    client, _ = isolated_api
    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_dual", "tournament_name": "LCK", "status": "finished",
                "team_home": "T1", "team_away": "GEN", "start_time": now - timedelta(hours=2),
                "home_score": 2, "away_score": 1,
                "raw_markets": [],
            },
        )
        # Same selection bet in both LIVE and Dry-Run, plus an extra Dry-Run-only selection
        session.add_all([
            BetLedgerRecord(
                bet_id="bet_dual_dry", match_id="m_dual", market_id="mk_1", selection_id="sel_1",
                match_label="T1 vs GEN", tournament="LCK", round_label="Toàn trận",
                market_type="match_winner", market_category="main", source="manual",
                market_name_vi="Đội thắng", selection_name_vi="T1", mode="dry_run",
                stake_k=50.0, expected_odds=1.80, executed_odds=1.80, potential_payout_k=90.0,
                win_prob_at_bet=0.62, ev_pct_at_bet=11.6, tier="A",
                status="won", profit_k=40.0, placed_at=now - timedelta(hours=3), settled_at=now,
            ),
            BetLedgerRecord(
                bet_id="bet_dual_live", match_id="m_dual", market_id="mk_1", selection_id="sel_1",
                match_label="T1 vs GEN", tournament="LCK", round_label="Toàn trận",
                market_type="match_winner", market_category="main", source="manual",
                market_name_vi="Đội thắng", selection_name_vi="T1", mode="live",
                stake_k=100.0, expected_odds=1.85, executed_odds=1.85, potential_payout_k=185.0,
                win_prob_at_bet=0.62, ev_pct_at_bet=14.7, tier="A",
                status="won", profit_k=85.0, placed_at=now - timedelta(hours=2, minutes=30), settled_at=now,
            ),
            BetLedgerRecord(
                bet_id="bet_dual_dry_only", match_id="m_dual", market_id="mk_2", selection_id="sel_2",
                match_label="T1 vs GEN", tournament="LCK", round_label="R1",
                market_type="total_kills_ou", market_category="prop", source="auto_bet",
                market_name_vi="Tổng mạng", selection_name_vi=">26.5", mode="dry_run",
                stake_k=40.0, expected_odds=1.90, executed_odds=1.90, potential_payout_k=76.0,
                win_prob_at_bet=0.60, ev_pct_at_bet=14.0, tier="S",
                status="lost", profit_k=-40.0, placed_at=now - timedelta(hours=2), settled_at=now,
            ),
        ])

    # 1. Ledger mode_counts reflects global live/dry_run totals regardless of active mode filter
    led_live = (await client.get("/api/bets", params={"mode": "live"})).json()
    assert led_live["mode_counts"] == {"all": 3, "live": 1, "dry_run": 2}
    assert led_live["summary"]["total_bets"] == 1

    # 2. Match summary keeps LIVE and Dry-Run P&L separated (bet_profit_k uses LIVE when present)
    comp = (await client.get("/api/matches", params={"status": "completed"})).json()
    m = next(item for item in comp["items"] if item["match_id"] == "m_dual")
    assert m["bet_count"] == 3
    assert m["live_bet_count"] == 1
    assert m["dry_run_bet_count"] == 2
    assert m["live_bet_profit_k"] == 85.0
    assert m["dry_run_bet_profit_k"] == 0.0
    assert m["bet_profit_k"] == 85.0

    # 3. Replay backtest deduplicates (m_dual, sel_1) preferring LIVE under bet_mode=all, and filters cleanly by mode
    bt_all = (await client.post("/api/backtest/run", json={"mode": "replay", "bet_mode": "all"})).json()
    assert bt_all["mode"] == "replay"
    assert bt_all["bet_mode"] == "all"
    assert bt_all["sample_bets"] == 2  # sel_1 (live) + sel_2 (dry_run), not 3
    tier_a = next(row for row in bt_all["tier_breakdown"] if row["tier"] == "A")
    assert tier_a["bets"] == 1
    assert tier_a["profit_k"] == 85.0  # LIVE bet kept instead of Dry-Run (40.0)

    bt_live = (await client.post("/api/backtest/run", json={"mode": "replay", "bet_mode": "live"})).json()
    assert bt_live["bet_mode"] == "live"
    assert bt_live["sample_bets"] == 1

    bt_dry = (await client.post("/api/backtest/run", json={"mode": "replay", "bet_mode": "dry_run"})).json()
    assert bt_dry["bet_mode"] == "dry_run"
    assert bt_dry["sample_bets"] == 2
