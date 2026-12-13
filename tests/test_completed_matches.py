"""Tests for completed matches API, archived predictions, result parsing, and background sync."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from backend.app.main import create_app
from backend.app.services import match_result_service
from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.models import BetLedgerRecord, MatchRecord
from backend.db.repository import archive_stale_matches, replace_match_predictions, upsert_match
from backend.providers.raybet.results import parse_raw_match_result


@pytest_asyncio.fixture
async def isolated_api(tmp_path: Path):
    db_file = tmp_path / "completed_matches_test.sqlite3"
    store = get_config_store()
    old_db = store.settings.db_path
    old_sched = store.settings.scheduler_enabled
    old_live = store.settings.allow_live_execution
    old_vals = store.persist_dict()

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


def test_parse_raw_match_result_scores_and_outcomes() -> None:
    raw = {
        "id": "99001",
        "status": 3,
        "team": [
            {"team_id": 1, "pos": 1, "team_short_name": "T1", "score": {"total": 2, "r1": 1, "r2": 0, "r3": 1}},
            {"team_id": 2, "pos": 2, "team_short_name": "BLG", "score": {"total": 1, "r1": 0, "r2": 1, "r3": 0}},
        ],
        "odds": [
            {"odds_id": 1001, "status": 5, "win": 1},
            {"odds_id": 1002, "status": 5, "win": 0},
            {"odds_id": 1003, "status": 99, "win": 2},
        ],
    }
    parsed = parse_raw_match_result(raw)
    assert parsed["status"] == "finished"
    assert parsed["home_score"] == 2
    assert parsed["away_score"] == 1
    assert parsed["round_scores"] == {"r1": [1, 0], "r2": [0, 1], "r3": [1, 0]}
    assert parsed["selection_outcomes"] == {"1001": "won", "1002": "lost", "1003": "void"}

    cancelled = parse_raw_match_result({"id": "99002", "status": 5, "odds": [{"odds_id": 2001, "status": 1, "win": -1}]})
    assert cancelled["status"] == "cancelled"
    assert cancelled["selection_outcomes"] == {"2001": "void"}


@pytest.mark.asyncio
async def test_archive_preserves_predictions_sync_result_and_filters(
    isolated_api, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = isolated_api
    now = datetime.now(timezone.utc)

    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_done_1",
                "tournament_name": "LCK Cup",
                "bo_type": 3,
                "status": "pre_match",
                "start_time": now - timedelta(hours=4),
                "team_home": "T1",
                "team_away": "Gen.G",
                "market_count": 2,
                "data_reliability": 0.85,
                "raw_markets": [
                    {
                        "market_id": "mkt_1",
                        "market_type": "match_winner",
                        "market_category": "main",
                        "round_label": "Toàn trận",
                        "market_name_vi": "Đội thắng",
                        "overround_pct": 5.5,
                        "selections": [
                            {"selection_id": "sel_101", "name_vi": "T1", "decimal_odds": 1.85},
                            {"selection_id": "sel_102", "name_vi": "Gen.G", "decimal_odds": 1.95},
                        ],
                    },
                    {
                        "market_id": "mkt_2",
                        "market_type": "total_kills_ou",
                        "market_category": "prop",
                        "round_label": "R1",
                        "market_name_vi": "Giết địch tổng số",
                        "overround_pct": 6.0,
                        "selections": [
                            {"selection_id": "sel_201", "name_vi": "<27.5", "decimal_odds": 1.78, "line": 27.5},
                            {"selection_id": "sel_202", "name_vi": ">27.5", "decimal_odds": 2.02, "line": 27.5},
                        ],
                    },
                ],
            },
        )
        await replace_match_predictions(
            session,
            "m_done_1",
            [
                {
                    "signal_id": "sig_m1_t1",
                    "market_id": "mkt_1",
                    "selection_id": "sel_101",
                    "team_a": "T1",
                    "team_b": "Gen.G",
                    "round_label": "Toàn trận",
                    "market_name_vi": "Đội thắng",
                    "selection_name_vi": "T1",
                    "decimal_odds": 1.85,
                    "implied_prob_devig": 0.51,
                    "stat_prob": 0.64,
                    "jev_prob": 0.66,
                    "llm_prob": 0.65,
                    "win_prob": 0.65,
                    "edge_pct": 14.0,
                    "ev_pct": 20.25,
                    "tier": "S",
                    "kelly_stake_k": 40.0,
                    "data_reliability": 0.85,
                    "reasoning_vi": "T1 kiểm soát mục tiêu tốt hơn trong chuỗi BO3.",
                },
                {
                    "signal_id": "sig_m1_u27",
                    "market_id": "mkt_2",
                    "selection_id": "sel_201",
                    "team_a": "T1",
                    "team_b": "Gen.G",
                    "round_label": "R1",
                    "market_name_vi": "Giết địch tổng số",
                    "selection_name_vi": "<27.5",
                    "decimal_odds": 1.78,
                    "implied_prob_devig": 0.53,
                    "stat_prob": 0.61,
                    "win_prob": 0.61,
                    "edge_pct": 8.0,
                    "ev_pct": 8.58,
                    "tier": "A",
                    "kelly_stake_k": 34.0,
                    "data_reliability": 0.85,
                    "reasoning_vi": "Hai đội đánh macro chậm ở ván 1.",
                },
            ],
        )
        await upsert_match(
            session,
            {
                "match_id": "m_done_2",
                "tournament_name": "LPL Split",
                "bo_type": 3,
                "status": "finished",
                "start_time": now - timedelta(hours=12),
                "team_home": "BLG",
                "team_away": "TES",
                "home_score": 2,
                "away_score": 0,
                "market_count": 1,
            },
        )
        await upsert_match(
            session,
            {
                "match_id": "m_upcoming_1",
                "tournament_name": "LEC",
                "bo_type": 3,
                "status": "pre_match",
                "start_time": now + timedelta(hours=3),
                "team_home": "G2",
                "team_away": "FNC",
                "market_count": 1,
            },
        )
        session.add(
            BetLedgerRecord(
                bet_id="bet_m1_1",
                match_id="m_done_1",
                market_id="mkt_1",
                selection_id="sel_101",
                match_label="T1 vs Gen.G",
                tournament="LCK Cup",
                round_label="Toàn trận",
                market_name_vi="Đội thắng",
                selection_name_vi="T1",
                mode="dry_run",
                source="manual",
                stake_k=40.0,
                expected_odds=1.85,
                executed_odds=1.85,
                closing_odds=1.75,
                clv_pct=3.2,
                potential_payout_k=74.0,
                profit_k=34.0,
                win_prob_at_bet=0.65,
                ev_pct_at_bet=20.25,
                tier="S",
                status="won",
            )
        )

    async with get_session() as session:
        archived_n = await archive_stale_matches(session, {"m_upcoming_1"})
        assert archived_n == 1

    sig_resp = await client.get("/api/signals?tiers=S,A,B")
    assert sig_resp.status_code == 200
    assert sig_resp.json()["total"] == 0

    async def _fake_fetch(match_ids, **kwargs):
        return {
            "m_done_1": {
                "status": "finished",
                "raw_status": 3,
                "home_score": 2,
                "away_score": 1,
                "round_scores": {"r1": [1, 0], "r2": [0, 1], "r3": [1, 0]},
                "selection_outcomes": {"101": "won", "102": "lost", "201": "lost", "202": "won"},
            }
        }

    monkeypatch.setattr("backend.providers.raybet.fetch_match_results", _fake_fetch)

    sync_resp = await client.post("/api/matches/m_done_1/sync-result")
    assert sync_resp.status_code == 200
    sync_body = sync_resp.json()
    assert sync_body["ok"] is True
    assert sync_body["status"] == "finished"

    detail = sync_body["detail"]
    assert detail["match"]["home_score"] == 2
    assert detail["match"]["away_score"] == 1
    assert detail["match"]["round_scores"] == {"r1": [1, 0], "r2": [0, 1], "r3": [1, 0]}
    assert detail["match"]["bet_count"] == 1
    assert detail["match"]["bet_profit_k"] == 34.0
    assert detail["match"]["prediction_summary"]["total_signals"] == 2
    assert detail["match"]["prediction_summary"]["won"] == 1
    assert detail["match"]["prediction_summary"]["lost"] == 1
    assert detail["match"]["prediction_summary"]["hit_rate"] == 0.5
    assert len(detail["placed_bets"]) == 1
    assert detail["placed_bets"][0]["selection_id"] == "sel_101"

    full_sels = detail["rounds"][0]["markets"][0]["selections"]
    t1_sel = next(s for s in full_sels if s["selection_id"] == "sel_101")
    assert t1_sel["outcome"] == "won"
    assert t1_sel["win_prob"] == 0.65
    assert t1_sel["jev_prob"] == 0.66
    assert t1_sel["tier"] == "S"
    assert "T1 kiểm soát mục tiêu" in (t1_sel["reasoning_vi"] or "")

    up_resp = await client.get("/api/matches")
    assert up_resp.status_code == 200
    assert [m["match_id"] for m in up_resp.json()["items"]] == ["m_upcoming_1"]

    comp_resp = await client.get("/api/matches?status=completed&limit=1&offset=0")
    assert comp_resp.status_code == 200
    comp_body = comp_resp.json()
    assert comp_body["total"] == 2
    assert comp_body["has_more"] is True
    assert [m["match_id"] for m in comp_body["items"]] == ["m_done_1"]

    page2 = (await client.get("/api/matches?status=completed&limit=1&offset=1")).json()
    assert page2["has_more"] is False
    assert [m["match_id"] for m in page2["items"]] == ["m_done_2"]

    search_res = (await client.get("/api/matches?status=completed&search=BLG")).json()
    assert [m["match_id"] for m in search_res["items"]] == ["m_done_2"]

    bets_res = (await client.get("/api/matches?status=completed&has_bets=true")).json()
    assert [m["match_id"] for m in bets_res["items"]] == ["m_done_1"]


@pytest.mark.asyncio
async def test_background_sync_recent_started_matches_respects_lookback_and_cooldown(
    isolated_api, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _ = isolated_api
    now = datetime(2026, 12, 13, 12, 0, 0, tzinfo=timezone.utc)

    async with get_session() as session:
        await upsert_match(
            session,
            {
                "match_id": "m_recent_due",
                "status": "started",
                "start_time": now - timedelta(hours=3),
                "team_home": "HLE",
                "team_away": "DK",
            },
        )
        await upsert_match(
            session,
            {
                "match_id": "m_old_skip",
                "status": "started",
                "start_time": now - timedelta(days=10),
                "team_home": "OLD1",
                "team_away": "OLD2",
            },
        )
        await upsert_match(
            session,
            {
                "match_id": "m_cooldown_skip",
                "status": "started",
                "start_time": now - timedelta(hours=2),
                "result_synced_at": now - timedelta(minutes=3),
                "team_home": "COOL1",
                "team_away": "COOL2",
            },
        )

    called_ids: list[str] = []

    async def _fake_fetch(match_ids, **kwargs):
        called_ids.extend(match_ids)
        return {
            "m_recent_due": {
                "status": "finished",
                "home_score": 2,
                "away_score": 0,
                "round_scores": {"r1": [1, 0], "r2": [1, 0]},
                "selection_outcomes": {"501": "won"},
            }
        }

    monkeypatch.setattr("backend.providers.raybet.fetch_match_results", _fake_fetch)

    res = await match_result_service.sync_recent_started_matches(now_utc=now)
    assert called_ids == ["m_recent_due"]
    assert res == {"checked": 1, "updated": 1, "finished": 1}

    async with get_session() as session:
        rec = await session.get(MatchRecord, "m_recent_due")
        assert rec is not None
        assert rec.status == "finished"
        assert rec.home_score == 2
        assert rec.away_score == 0
