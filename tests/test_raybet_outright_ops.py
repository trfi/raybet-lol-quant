from __future__ import annotations

import base64
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from backend.autobet.engine import AutoBetEngine
from backend.config import get_config_store
from backend.db.engine import close_db, get_session, init_db
from backend.db.models import AutoBetDecisionRecord, BetLedgerRecord
from backend.db.repository import add_market_snapshots, replace_match_predictions, upsert_match
from backend.providers.raybet import RaybetClient, check_session_health, normalize_match_detail
from backend.providers.raybet.i18n_catalog import map_stage_to_round, resolve_market_type_and_category
from backend.scheduler.normalizer import extract_historical_api_payload, extract_match_fields
from backend.scheduler.steam_detector import build_telegram_steam_batch, classify_steam_movement, clear_steam_cache, detect_steam_moves


@pytest_asyncio.fixture
async def isolated_db(tmp_path: Path):
    db_file = tmp_path / "outright_ops.sqlite3"
    store = get_config_store()
    old_db, old_vals, old_live = store.settings.db_path, store.persist_dict(), store.settings.allow_live_execution
    store.settings.db_path, store.settings.allow_live_execution, store.settings.telegram_enabled = db_file, False, False
    clear_steam_cache()
    await close_db()
    await init_db(db_file)
    yield db_file
    await close_db()
    clear_steam_cache()
    store.settings.db_path, store.settings.allow_live_execution = old_db, old_live
    for k, v in old_vals.items():
        setattr(store.settings, k, v)


def test_objective_champion_and_outright_market_normalization() -> None:
    expected = [
        ("Slain the First Dragon", "r1", "win", "first_dragon"), ("Total Dragons Slain", "r1", "ou", "total_dragons_ou"),
        ("Obtain Dragon Soul", "r1", "ab", "dragon_soul"), ("Slain the First Baron", "r1", "win", "first_baron"),
        ("Total Barons Slain", "r1", "ou", "total_barons_ou"), ("Tower Destroyed Handicap", "r1", "hdp", "tower_handicap"),
        ("Total Towers Destroyed", "r1", "ou", "total_towers_ou"), ("Total Inhibitors Destroy", "r1", "ou", "total_inhibitors_ou"),
        ("Duration (Minutes)", "r1", "ou", "game_duration_ou"), ("Draw First Blood", "r1", "win", "first_blood"),
        ("Most Picked Champion", "outright", "o.select", "most_picked_champion"),
        ("Tướng bị cấm nhiều nhất", "outright", "o.select", "most_banned_champion"),
        ("Champion Picks", "outright", "ou", "champion_pick_ou"), ("Tổng số lần tướng bị cấm", "outright", "ou", "champion_ban_ou"),
        ("Unique Champions Picked", "outright", "ou", "unique_champions_ou"),
        ("Winner", "outright", "o.select", "outright_winner"), ("Đội vô địch giải đấu", "full", "o.select", "outright_winner"),
    ]
    for tpl, rk, tag, slug in expected:
        assert resolve_market_type_and_category(tpl, rk, tag) == (slug, "prop")
    assert map_stage_to_round("final", is_outright=True) == ("outright", "Chung cuộc")
    assert map_stage_to_round("outright") == ("outright", "Chung cuộc")

    raw_outright: dict[str, Any] = {
        "id": 990001, "game_id": 70, "status": 1, "match_type": 5, "tournament_id": 555, "tournament_short_name": "Worlds 2026", "start_time": "2026-10-15 18:00:00",
        "team": [{"team_id": 101, "team_short_name": "T1", "pos": 1}, {"team_id": 102, "team_short_name": "Gen.G", "pos": 2}, {"team_id": 103, "team_short_name": "BLG", "pos": 3}],
        "odds": [
            {"id": 1, "odds_group_id": 901, "match_stage": "final", "group_short_name": "Tournament Winner", "tag": "o.select", "team_id": 101, "name": "T1", "value": "", "odds": "3.10", "status": 1, "bet_limit": [10, 500]},
            {"id": 2, "odds_group_id": 901, "match_stage": "final", "group_short_name": "Tournament Winner", "tag": "o.select", "team_id": 102, "name": "Gen.G", "value": "", "odds": "2.80", "status": 1, "bet_limit": [10, 500]},
            {"id": 3, "odds_group_id": 902, "match_stage": "final", "group_short_name": "Most Picked Champion", "tag": "o.mselect", "team_id": 0, "name": "Azir", "value": "Azir", "odds": "4.50", "status": 1, "bet_limit": [10, 300]},
        ],
    }
    detail = normalize_match_detail(raw_outright, exrate=0.30)
    assert (detail.bo_type, detail.bo_format, detail.team_a, detail.team_b) == (0, "OUTRIGHT", "Worlds 2026", "Chung cuộc")
    assert {m.market_type for m in detail.markets} == {"outright_winner", "most_picked_champion"} and all((m.round_key, m.round_label) == ("outright", "Chung cuộc") for m in detail.markets)
    assert {s.name_vi for s in next(m for m in detail.markets if m.market_type == "outright_winner").selections} == {"T1", "Gen.G"}


@pytest.mark.asyncio
async def test_client_outright_fetch_merge_and_graceful_fallback(tmp_path: Path) -> None:
    regular = {"id": 1001, "game_id": 70, "status": 1, "round": "bo3", "tournament_short_name": "LCK", "start_time": "2026-12-09 17:00:00", "team": [{"team_id": 1, "team_short_name": "T1", "pos": 1}, {"team_id": 2, "team_short_name": "KT", "pos": 2}], "odds": [{"id": 11, "odds_group_id": 1, "match_stage": "final", "group_short_name": "Winner", "tag": "win", "team_id": 1, "odds": "1.60", "status": 1}]}
    outright = {"id": 2001, "game_id": 70, "status": 1, "tournament_short_name": "Worlds 2026", "team": [], "odds": [{"id": 21, "odds_group_id": 2, "match_stage": "final", "group_short_name": "Outright Winner", "tag": "o.select", "team_id": 0, "name": "T1", "value": "T1", "odds": "3.20", "status": 1}]}
    fail_outright = False
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/match":
            mt = int(req.url.params.get("match_type") or 0)
            if mt == 2:
                return httpx.Response(200, json={"code": 200, "result": [regular]})
            return httpx.Response(200, json=({"code": 500, "desc": "unsupported"} if fail_outright else {"code": 200, "result": [outright]}) if mt == 5 else {"code": 200, "result": []})
        if req.url.path == "/v2/odds":
            return httpx.Response(200, json={"code": 200, "result": regular if req.url.params.get("match_id") == "1001" else outright})
        return httpx.Response(200, json={"code": 200, "result": {"VND(K)": {"exrate": "0.30"}} if req.url.path == "/v2/currency" else {}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = RaybetClient(data_dir=tmp_path, http_client=http)
        merged = await client.get_prematch_lol_matches(include_outrights=True)
        assert [m.match_id for m in merged] == ["1001", "2001"] and (merged[1].bo_type, merged[1].bo_format) == (0, "OUTRIGHT")
        assert [m.match_id for m in await client.get_prematch_lol_matches(include_outrights=False)] == ["1001"]
        fail_outright = True
        assert [m.match_id for m in await client.get_prematch_lol_matches(include_outrights=True)] == ["1001"]


def test_scheduler_normalizer_outright_bo_type_and_meta_passthrough() -> None:
    assert extract_match_fields({"match_id": "o1", "bo_type": 0, "bo_format": "OUTRIGHT"})["bo_type"] == 0
    assert extract_match_fields({"match_id": "o2", "bo_format": "OUTRIGHT"})["bo_type"] == 0
    assert extract_match_fields({"match_id": "m1", "bo_type": 5, "bo_format": "BO5"})["bo_type"] == 5
    fake_ctx = SimpleNamespace(
        data_reliability=0.88, is_low_data_warning=False, prop_reliability=0.52,
        tournament_meta={"patch_version": "16.18", "stage": "early_swiss_group"}, champion_meta={"sample_games": 14, "top_picks": [{"champion": "Azir"}]},
        team_a={"name": "T1"}, team_b={"name": "BLG"}, to_api_historical_stats=lambda: {"data_reliability": 0.88},
    )
    payload, rel, low = extract_historical_api_payload(fake_ctx)
    assert rel == pytest.approx(0.88) and low is False and payload["prop_reliability"] == pytest.approx(0.52)
    assert payload["tournament_meta"]["patch_version"] == "16.18" and payload["champion_meta"]["sample_games"] == 14


@pytest.mark.asyncio
async def test_autobet_prop_reliability_min_gate_and_outright_skip(isolated_db: Path) -> None:
    store = get_config_store()
    store.settings.auto_bet_enabled, store.settings.auto_bet_mode = True, "dry_run"
    store.settings.auto_bet_allowed_tiers = ["S", "A"]
    store.settings.auto_bet_min_reliability, store.settings.auto_bet_skip_low_reliability = 0.65, True
    store.settings.daily_max_stake_k, store.settings.max_single_stake_k = 500.0, 100.0
    start = datetime.now(timezone.utc) + timedelta(hours=2)

    async with get_session() as session:
        await upsert_match(session, {
            "match_id": "m_main", "tournament_name": "Worlds", "bo_type": 3, "status": "pre_match",
            "start_time": start, "team_home": "T1", "team_away": "BLG", "data_reliability": 0.92, "is_showmatch_or_thin": False,
            "raw_markets": [
                {"market_id": "mk_mw", "market_type": "match_winner", "round_label": "Toàn trận", "market_name_vi": "Đội thắng", "selections": [{"selection_id": "s_mw", "name_vi": "T1", "decimal_odds": 1.70, "min_stake_k": 34.0, "max_stake_k": 500.0}]},
                {"market_id": "mk_dr", "market_type": "total_dragons_ou", "round_label": "R1", "market_name_vi": "Tổng rồng", "selections": [{"selection_id": "s_dr", "name_vi": ">4.5", "decimal_odds": 1.85, "min_stake_k": 34.0, "max_stake_k": 500.0}]},
            ],
        })
        await replace_match_predictions(session, "m_main", [
            {"signal_id": "sg_mw", "market_id": "mk_mw", "selection_id": "s_mw", "bo_format": "BO3", "team_a": "T1", "team_b": "BLG", "round_label": "Toàn trận", "market_name_vi": "Đội thắng", "market_category": "main", "market_type": "match_winner", "selection_name_vi": "T1", "decimal_odds": 1.70, "win_prob": 0.72, "ev_pct": 22.4, "data_reliability": 0.92, "kelly_stake_k": 60.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start},
            {"signal_id": "sg_dr", "market_id": "mk_dr", "selection_id": "s_dr", "bo_format": "BO3", "team_a": "T1", "team_b": "BLG", "round_label": "R1", "market_name_vi": "Tổng rồng", "market_category": "prop", "market_type": "total_dragons_ou", "selection_name_vi": ">4.5", "decimal_odds": 1.85, "win_prob": 0.70, "ev_pct": 29.5, "data_reliability": 0.48, "kelly_stake_k": 50.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start},
            {"signal_id": "sg_out", "market_id": "mk_out", "selection_id": "s_out", "bo_format": "OUTRIGHT", "team_a": "Worlds", "team_b": "Chung cuộc", "round_label": "Chung cuộc", "market_name_vi": "Đội vô địch", "market_category": "prop", "market_type": "outright_winner", "selection_name_vi": "T1", "decimal_odds": 3.00, "win_prob": 0.85, "ev_pct": 55.0, "data_reliability": 0.95, "kelly_stake_k": 60.0, "min_stake_k": 34.0, "max_stake_k": 500.0, "tier": "S", "start_time": start},
        ])

    st = await AutoBetEngine().evaluate_and_execute(manual_trigger=True)
    assert st["today_auto_bets_count"] == 1
    async with get_session() as session:
        bets = list((await session.execute(select(BetLedgerRecord))).scalars().all())
        decisions = list((await session.execute(select(AutoBetDecisionRecord))).scalars().all())
        assert [b.selection_id for b in bets] == ["s_mw"]
        assert any(d.outcome == "skipped" and "48%" in d.reason_vi for d in decisions)
        assert any(d.outcome == "skipped" and "bảo toàn vòng quay vốn ngày" in d.reason_vi for d in decisions)


@pytest.mark.asyncio
async def test_steam_sharp_vs_public_brand_drift_classification(isolated_db: Path) -> None:
    assert classify_steam_movement(selection_name="T1", old_prob=0.60, delta_prob_pct=5.4, window_min=30) == "public_brand_drift"
    assert classify_steam_movement(selection_name="Gen.G -1.5", old_prob=0.55, delta_prob_pct=6.4, window_min=20) == "public_brand_drift"
    for name, prob, dp, wm in [("T1", 0.60, 6.5, 30), ("T1", 0.60, 5.4, 15), ("T1", 0.40, 5.4, 30), ("T1", 0.65, -5.4, 30), ("OIG", 0.60, 5.4, 30)]:
        assert classify_steam_movement(selection_name=name, old_prob=prob, delta_prob_pct=dp, window_min=wm) == "sharp_steam"
    now = datetime.now(timezone.utc)
    async with get_session() as session:
        await add_market_snapshots(session, [
            {"match_id": "m_brand", "market_id": "mk1", "selection_id": "sel_t1", "round_label": "Toàn trận", "market_name": "Đội thắng", "selection_name": "T1", "decimal_odds": 1.60, "implied_prob_devig": 0.60, "captured_at": now - timedelta(minutes=28)},
            {"match_id": "m_brand", "market_id": "mk1", "selection_id": "sel_t1", "round_label": "Toàn trận", "market_name": "Đội thắng", "selection_name": "T1", "decimal_odds": 1.46, "implied_prob_devig": 0.654, "captured_at": now - timedelta(minutes=1)},
        ])
        await session.flush()
        alerts = await detect_steam_moves(session, "m_brand", threshold_pct=5.0, window_min=30, match_label="T1 vs KT", now_utc=now)
        assert len(alerts) == 1 and alerts[0].movement_classification == "public_brand_drift" and alerts[0].to_dict()["movement_classification"] == "public_brand_drift"
        batch = build_telegram_steam_batch(alerts, data_reliability=0.85)
        assert len(batch) == 1 and "Brand Tax" in batch[0].user_context_tag


@pytest.mark.asyncio
async def test_session_health_ttl_never_zero_when_live_auth_valid(tmp_path: Path) -> None:
    def _jwt(exp_ts: int) -> str:
        b = base64.urlsafe_b64encode(json.dumps({"exp": exp_ts}).encode()).decode().rstrip("=")
        return f"eyJhbGciOiJIUzI1NiJ9.{b}.sig"

    expired_jwt, fresh_jwt = _jwt(int(time.time()) - 600), _jwt(int(time.time()) + 3600)
    (tmp_path / "localStorage.json").write_text(json.dumps({"rb.deviceId": "d1", "socketCluster.authToken": expired_jwt, "userToken": json.dumps({"token": "m_tok", "JWT": "opaque_valid_jwt"})}), encoding="utf-8")
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/user":
            if expired_jwt in req.headers.get("Authorization", ""):
                return httpx.Response(200, json={"code": 401, "desc": "expired"})
            return httpx.Response(200, json={"code": 200, "result": {"id": 1, "username": "u1", "balance": "150.00"}})
        if req.url.path == "/user/gameUrl":
            return httpx.Response(200, json={"result": 0, "data": {"url": f"https://www.rbvn6.com/?payload={fresh_jwt}"}})
        return httpx.Response(404)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        h_opaque = await check_session_health(data_dir=tmp_path, http_client=http)
        assert h_opaque["session_valid"] is True and h_opaque["token_expires_in_sec"] is None
        (tmp_path / "localStorage.json").write_text(json.dumps({"rb.deviceId": "d1", "socketCluster.authToken": expired_jwt, "userToken": json.dumps({"token": "m_tok", "JWT": expired_jwt})}), encoding="utf-8")
        h_refreshed = await check_session_health(data_dir=tmp_path, http_client=http)
        assert h_refreshed["session_valid"] is True and (h_refreshed["token_expires_in_sec"] or 0) > 3000


def test_real_wire_exotic_props_and_blue_red_side_fixture() -> None:
    from backend.engine.market_classifier import classify_market

    raw_match: dict[str, Any] = {
        "id": 38484878, "game_id": 70, "status": 1, "round": "bo5", "tournament_id": 100,
        "tournament_short_name": "LOL Caster and Host Championship", "start_time": "2026-12-12 18:00:00",
        "team": [
            {"team_id": 101, "team_short_name": "WEG", "pos": 1},
            {"team_id": 102, "team_short_name": "OIG", "pos": 2},
        ],
        "odds": [
            {"id": 1, "odds_group_id": 38131497, "match_stage": "r1", "group_short_name": "Slain the First Dragon", "tag": "ab", "team_id": 0, "name": "蓝方", "value": "Blue Side", "odds": "2.68", "status": 1, "bet_limit": [10, 500]},
            {"id": 2, "odds_group_id": 38131497, "match_stage": "r1", "group_short_name": "Slain the First Dragon", "tag": "ab", "team_id": 0, "name": "红方", "value": "Red Side", "odds": "1.45", "status": 1, "bet_limit": [10, 500]},
            {"id": 3, "odds_group_id": 37904878, "match_stage": "r1", "group_short_name": "First Baron's Form", "tag": "select", "team_id": 0, "name": "狩猎男爵", "value": "Hunting Baron", "odds": "2.60", "status": 1, "bet_limit": [10, 500]},
            {"id": 4, "odds_group_id": 37904878, "match_stage": "r1", "group_short_name": "First Baron's Form", "tag": "select", "team_id": 0, "name": "盘踞男爵", "value": "Territorial Baron", "odds": "2.60", "status": 1, "bet_limit": [10, 500]},
            {"id": 5, "odds_group_id": 37904878, "match_stage": "r1", "group_short_name": "First Baron's Form", "tag": "select", "team_id": 0, "name": "全知男爵", "value": "All-Seeing Baron", "odds": "2.60", "status": 1, "bet_limit": [10, 500]},
            {"id": 6, "odds_group_id": 197800, "match_stage": "r1", "group_short_name": "First Elemental Dragon Attribute", "tag": "ab", "team_id": 0, "name": "水 / 土 / 海克斯", "value": "Ocean / Mountain / Hextech", "odds": "1.87", "status": 1, "bet_limit": [10, 500]},
            {"id": 7, "odds_group_id": 2066718, "match_stage": "r1", "group_short_name": "Total Members to Gain Hand of Baron Buff upon Slaying the First Baron", "tag": "ou", "team_id": 0, "name": "大于>4.5", "value": ">4.5", "odds": "1.25", "status": 1, "bet_limit": [10, 500]},
            {"id": 8, "odds_group_id": 37939386, "match_stage": "r1", "group_short_name": "Nexus Destroyed within Baron Buff Duration", "tag": "ab", "team_id": 0, "name": "是", "value": "Yes", "odds": "2.28", "status": 1, "bet_limit": [10, 500]},
            {"id": 9, "odds_group_id": 1033366, "match_stage": "r1", "group_short_name": "Which Role to Draw First Blood", "tag": "ab", "team_id": 0, "name": "中路/打野", "value": "Mid /Jungle", "odds": "1.80", "status": 1, "bet_limit": [10, 500]},
            {"id": 10, "odds_group_id": 1033214, "match_stage": "r1", "group_short_name": "Which Role Will be Killed First", "tag": "ab", "team_id": 0, "name": "其他", "value": "Others", "odds": "1.55", "status": 1, "bet_limit": [10, 500]},
            {"id": 11, "odds_group_id": 37607871, "match_stage": "r1", "group_short_name": "First Blood Total Assists", "tag": "ou", "team_id": 0, "name": "大于>1.5", "value": ">1.5", "odds": "1.87", "status": 1, "bet_limit": [10, 500]},
            {"id": 12, "odds_group_id": 37268081, "match_stage": "r1", "group_short_name": "TRIPLE KILL! Occur", "tag": "ab", "team_id": 0, "name": "是", "value": "Yes", "odds": "1.65", "status": 1, "bet_limit": [10, 500]},
        ],
    }
    detail = normalize_match_detail(raw_match, exrate=0.30)
    by_ogid = {m.odds_group_id: m for m in detail.markets}
    assert by_ogid[38131497].market_type == "first_dragon"
    assert [(s.name_vi, s.side) for s in by_ogid[38131497].selections] == [("Blue Side", "blue"), ("Red Side", "red")]
    expected_non_modelable = {
        37904878: "baron_form_rng",
        197800: "dragon_attribute_rng",
        2066718: "baron_buff_prop",
        37939386: "baron_buff_prop",
        1033366: "first_blood_role_prop",
        1033214: "first_blood_role_prop",
        37607871: "first_blood_assists_prop",
        37268081: "triple_kill_occur",
    }
    for ogid, expected_type in expected_non_modelable.items():
        mkt = by_ogid[ogid]
        assert mkt.market_type == expected_type
        spec = classify_market(mkt.market_name_vi, mkt.round_label, "WEG", "OIG", mkt.market_type)
        assert spec.market_type == expected_type and spec.is_modelable is False


def test_newly_discovered_lol_i18n_templates_and_exotic_props() -> None:
    from backend.engine.market_classifier import classify_market

    new_templates = [
        ("1st Elemental Dragon Attribute", "r1", "ab", "dragon_attribute_rng"),
        ("Destroy First Tower", "r1", "win", "first_tower"),
        ("Destroyed the First Tower", "r1", "win", "first_tower"),
        ("Destroyed the First Inhibitor", "r1", "win", "first_inhibitor"),
        ("Baron Nashor to Be Stolen", "r1", "ab", "baron_stolen_prop"),
        ("Both Team Destroyed First 2 Tower", "r1", "ab", "both_teams_first_2_towers"),
        ("Both Team Killed First 2 Dragon", "r1", "ab", "both_teams_first_2_dragons"),
        ("Both Team Kills the Rift Herald", "r1", "ab", "both_teams_rift_herald"),
        ("Destroy First Barrack", "r1", "win", "first_inhibitor"),
        ("Destroyed the First Tower (Fight for Side)", "r1", "ab", "first_tower"),
        ("Dragons Slain Handicap", "r1", "hdp", "dragon_handicap"),
        ("Atakhan's Form", "r1", "select", "atakhan_form_rng"),
        ("Atakhan Spawn Location", "r1", "ab", "atakhan_location_rng"),
        ("Atakhan Slain Time (minutes)", "r1", "ou", "atakhan_slain_time_prop"),
        ("Elder Dragon Spawned", "r1", "ab", "elder_dragon_prop"),
        ("Elder Dragon To Be Slayed", "r1", "ab", "elder_dragon_prop"),
        ("Drake to Be Stolen", "r1", "ab", "dragon_stolen_prop"),
        ("Baron Nashor NashorNashorNashor to Be Stolen", "r1", "ab", "baron_stolen_prop"),
        ("First Dragon Slain Time (Minutes)", "r1", "ou", "first_dragon_time_prop"),
        ("First High Ground Tower Destroy Location", "r1", "select", "first_high_ground_tower_location_prop"),
        ("First High GRound Tower Destroy Location", "r1", "select", "first_high_ground_tower_location_prop"),
        ("First Inhibitor Destroy Location", "r1", "select", "first_inhibitor_location_prop"),
    ]
    oe_modelable_slugs = {"first_tower", "first_inhibitor", "dragon_handicap", "elder_dragon_prop"}
    for tpl, rk, tag, expected_slug in new_templates:
        assert resolve_market_type_and_category(tpl, rk, tag) == (expected_slug, "prop")
        exp_mod = (expected_slug in oe_modelable_slugs) and ("spawned" not in tpl.lower())
        spec_en = classify_market(tpl, "R1", "Team A", "Team B", expected_slug)
        assert spec_en.market_type == expected_slug and spec_en.is_modelable is exp_mod
        spec_no_rt = classify_market(tpl, "R1", "Team A", "Team B", "")
        assert spec_no_rt.market_type == expected_slug and spec_no_rt.is_modelable is exp_mod

    raw_wire: dict[str, Any] = {
        "id": 38486291, "game_id": 70, "status": 1, "round": "bo3", "tournament_id": 200,
        "tournament_short_name": "Prime League 2nd Division Fall Relegation", "start_time": "2026-12-13 18:00:00",
        "team": [
            {"team_id": 1, "team_short_name": "PvB", "pos": 1},
            {"team_id": 2, "team_short_name": "Kanji Esports AKA", "pos": 2},
        ],
        "odds": [
            {"id": 101, "odds_group_id": 7001, "match_stage": "r1", "group_short_name": "1st Elemental Dragon Attribute", "tag": "ab", "team_id": 0, "name": "Hỏa / Nước / Đất", "value": "Infernal / Ocean / Mountain", "odds": "1.87", "status": 1, "bet_limit": [10, 500]},
            {"id": 102, "odds_group_id": 7002, "match_stage": "r1", "group_short_name": "Destroy First Tower", "tag": "win", "team_id": 1, "name": "PvB", "value": "", "odds": "1.85", "status": 1, "bet_limit": [10, 500]},
            {"id": 103, "odds_group_id": 7003, "match_stage": "r1", "group_short_name": "Destroyed the First Tower", "tag": "win", "team_id": 2, "name": "Kanji Esports AKA", "value": "", "odds": "1.85", "status": 1, "bet_limit": [10, 500]},
            {"id": 104, "odds_group_id": 7004, "match_stage": "r1", "group_short_name": "Destroyed the First Inhibitor", "tag": "win", "team_id": 1, "name": "PvB", "value": "", "odds": "1.90", "status": 1, "bet_limit": [10, 500]},
            {"id": 105, "odds_group_id": 7005, "match_stage": "r1", "group_short_name": "Baron Nashor to Be Stolen", "tag": "ab", "team_id": 0, "name": "Có", "value": "Yes", "odds": "5.50", "status": 1, "bet_limit": [10, 300]},
            {"id": 106, "odds_group_id": 7006, "match_stage": "r1", "group_short_name": "Both Team Destroyed First 2 Tower", "tag": "ab", "team_id": 0, "name": "Có", "value": "Yes", "odds": "1.75", "status": 1, "bet_limit": [10, 500]},
            {"id": 107, "odds_group_id": 7007, "match_stage": "r1", "group_short_name": "Both Team Killed First 2 Dragon", "tag": "ab", "team_id": 0, "name": "Có", "value": "Yes", "odds": "1.80", "status": 1, "bet_limit": [10, 500]},
            {"id": 108, "odds_group_id": 7008, "match_stage": "r1", "group_short_name": "Both Team Kills the Rift Herald", "tag": "ab", "team_id": 0, "name": "Có", "value": "Yes", "odds": "2.40", "status": 1, "bet_limit": [10, 500]},
            {"id": 109, "odds_group_id": 7009, "match_stage": "r1", "group_short_name": "Destroy First Barrack", "tag": "win", "team_id": 1, "name": "PvB", "value": "", "odds": "1.85", "status": 1, "bet_limit": [10, 500]},
            {"id": 110, "odds_group_id": 7010, "match_stage": "r1", "group_short_name": "Destroyed the First Tower (Fight for Side)", "tag": "ab", "team_id": 0, "name": "Blue Side", "value": "Blue Side", "odds": "1.85", "status": 1, "bet_limit": [10, 500]},
            {"id": 111, "odds_group_id": 7011, "match_stage": "r1", "group_short_name": "Dragons Slain Handicap", "tag": "hdp", "team_id": 1, "name": "PvB", "value": "-1.5", "odds": "1.95", "status": 1, "bet_limit": [10, 500]},
            {"id": 112, "odds_group_id": 7012, "match_stage": "r1", "group_short_name": "Atakhan's Form", "tag": "select", "team_id": 0, "name": "Voracious", "value": "Voracious", "odds": "1.90", "status": 1, "bet_limit": [10, 500]},
            {"id": 113, "odds_group_id": 7013, "match_stage": "r1", "group_short_name": "Atakhan Spawn Location", "tag": "ab", "team_id": 0, "name": "Top", "value": "Top", "odds": "1.90", "status": 1, "bet_limit": [10, 500]},
            {"id": 114, "odds_group_id": 7014, "match_stage": "r1", "group_short_name": "Atakhan Slain Time (minutes)", "tag": "ou", "team_id": 0, "name": ">21.5", "value": ">21.5", "odds": "1.85", "status": 1, "bet_limit": [10, 500]},
            {"id": 115, "odds_group_id": 7015, "match_stage": "r1", "group_short_name": "Elder Dragon Spawned", "tag": "ab", "team_id": 0, "name": "Yes", "value": "Yes", "odds": "3.20", "status": 1, "bet_limit": [10, 500]},
            {"id": 116, "odds_group_id": 7016, "match_stage": "r1", "group_short_name": "Elder Dragon To Be Slayed", "tag": "ab", "team_id": 0, "name": "Yes", "value": "Yes", "odds": "3.60", "status": 1, "bet_limit": [10, 500]},
            {"id": 117, "odds_group_id": 7017, "match_stage": "r1", "group_short_name": "Drake to Be Stolen", "tag": "ab", "team_id": 0, "name": "Yes", "value": "Yes", "odds": "4.20", "status": 1, "bet_limit": [10, 500]},
            {"id": 118, "odds_group_id": 7018, "match_stage": "r1", "group_short_name": "Baron Nashor NashorNashorNashor to Be Stolen", "tag": "ab", "team_id": 0, "name": "Yes", "value": "Yes", "odds": "5.50", "status": 1, "bet_limit": [10, 500]},
            {"id": 119, "odds_group_id": 7019, "match_stage": "r1", "group_short_name": "First Dragon Slain Time (Minutes)", "tag": "ou", "team_id": 0, "name": ">6.5", "value": ">6.5", "odds": "1.85", "status": 1, "bet_limit": [10, 500]},
            {"id": 120, "odds_group_id": 7020, "match_stage": "r1", "group_short_name": "First High Ground Tower Destroy Location", "tag": "select", "team_id": 0, "name": "Mid", "value": "Mid", "odds": "2.40", "status": 1, "bet_limit": [10, 500]},
            {"id": 121, "odds_group_id": 7021, "match_stage": "r1", "group_short_name": "First High GRound Tower Destroy Location", "tag": "select", "team_id": 0, "name": "Bot", "value": "Bot", "odds": "2.60", "status": 1, "bet_limit": [10, 500]},
            {"id": 122, "odds_group_id": 7022, "match_stage": "r1", "group_short_name": "First Inhibitor Destroy Location", "tag": "select", "team_id": 0, "name": "Mid", "value": "Mid", "odds": "2.30", "status": 1, "bet_limit": [10, 500]},
        ],
    }
    detail = normalize_match_detail(raw_wire, exrate=0.30)
    by_ogid = {m.odds_group_id: m for m in detail.markets}
    expected_by_ogid = {
        7001: "dragon_attribute_rng",
        7002: "first_tower",
        7003: "first_tower",
        7004: "first_inhibitor",
        7005: "baron_stolen_prop",
        7006: "both_teams_first_2_towers",
        7007: "both_teams_first_2_dragons",
        7008: "both_teams_rift_herald",
        7009: "first_inhibitor",
        7010: "first_tower",
        7011: "dragon_handicap",
        7012: "atakhan_form_rng",
        7013: "atakhan_location_rng",
        7014: "atakhan_slain_time_prop",
        7015: "elder_dragon_prop",
        7016: "elder_dragon_prop",
        7017: "dragon_stolen_prop",
        7018: "baron_stolen_prop",
        7019: "first_dragon_time_prop",
        7020: "first_high_ground_tower_location_prop",
        7021: "first_high_ground_tower_location_prop",
        7022: "first_inhibitor_location_prop",
    }
    for ogid, slug in expected_by_ogid.items():
        mkt = by_ogid[ogid]
        assert mkt.market_type == slug
        spec_vi = classify_market(mkt.market_name_vi, mkt.round_label, "PvB", "Kanji Esports AKA", "")
        assert spec_vi.market_type == slug and spec_vi.is_modelable is ((slug in oe_modelable_slugs) and ogid != 7015)


def test_real_wire_moutright_lec_winter_fixture_and_20261220_i18n_templates() -> None:
    from backend.engine.market_classifier import classify_market
    from backend.engine.objective_models import first_herald_prob_a
    from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats
    from backend.providers.raybet.i18n_catalog import is_mapped_i18n_template

    raw_lec_winter: dict[str, Any] = {
        "id": 38489053,
        "game_id": 70,
        "status": 1,
        "match_type": 5,
        "tournament_id": 18283,
        "tournament_short_name": "LEC Winter",
        "start_time": "2027-01-17 17:00:00",
        "team": [
            {"team_id": 37321156, "team_short_name": "KC", "team_name": "Karmine Corp", "pos": 1},
            {"team_id": 15788, "team_short_name": "G2", "team_name": "G2 Esports", "pos": 2},
            {"team_id": 37902030, "team_short_name": "MKOI", "team_name": "Movistar KOI", "pos": 3},
            {"team_id": 16002, "team_short_name": "FNC", "team_name": "Fnatic", "pos": 4},
            {"team_id": 38222533, "team_short_name": "NAVI", "team_name": "Natus Vincere", "pos": 5},
        ],
        "odds": [
            {"id": 1, "odds_group_id": 18283, "match_stage": "final", "group_short_name": "Winner", "tag": "moutright", "team_id": 37321156, "name": "KC", "value": "", "odds": "3.0", "status": 1, "bet_limit": [10, 500]},
            {"id": 2, "odds_group_id": 18283, "match_stage": "final", "group_short_name": "Winner", "tag": "moutright", "team_id": 15788, "name": "G2", "value": "", "odds": "5.5", "status": 1, "bet_limit": [10, 500]},
            {"id": 3, "odds_group_id": 18283, "match_stage": "final", "group_short_name": "Winner", "tag": "moutright", "team_id": 37902030, "name": "MKOI", "value": "", "odds": "5.0", "status": 1, "bet_limit": [10, 500]},
            {"id": 4, "odds_group_id": 18283, "match_stage": "final", "group_short_name": "Winner", "tag": "moutright", "team_id": 16002, "name": "FNC", "value": "", "odds": "7.0", "status": 1, "bet_limit": [10, 500]},
            {"id": 5, "odds_group_id": 18283, "match_stage": "final", "group_short_name": "Winner", "tag": "moutright", "team_id": 38222533, "name": "NAVI", "value": "", "odds": "7.0", "status": 1, "bet_limit": [10, 500]},
        ],
    }
    detail = normalize_match_detail(raw_lec_winter, exrate=0.30)
    assert (detail.bo_type, detail.bo_format, detail.team_a, detail.team_b) == (0, "OUTRIGHT", "LEC Winter", "Chung cuộc")
    assert len(detail.markets) == 1
    mkt = detail.markets[0]
    assert (mkt.tag, mkt.round_key, mkt.round_label, mkt.market_type) == ("moutright", "outright", "Chung cuộc", "outright_winner")
    assert [s.name_vi for s in mkt.selections] == ["KC", "G2", "MKOI", "FNC", "NAVI"]
    assert resolve_market_type_and_category("Winner", "full", "moutright") == ("outright_winner", "prop")

    # Also verify a raw payload lacking match_type=5 still detects outright strictly via tag="moutright"
    bare_moutright = {**raw_lec_winter, "match_type": 2, "team": raw_lec_winter["team"][:2], "odds": raw_lec_winter["odds"][:2]}
    bare_detail = normalize_match_detail(bare_moutright, exrate=0.30)
    assert (bare_detail.bo_type, bare_detail.bo_format, bare_detail.markets[0].market_type) == (0, "OUTRIGHT", "outright_winner")

    templates = [
        ("Kill the First Rift Herald", "r1", "win", "first_herald", True),
        ("Kill the Second Rift Herald", "r1", "win", "second_herald", False),
        ("First dragon Slain time (minute)", "r1", "ou", "first_dragon_time_prop", False),
        ("Elemental Dragon", "r1", "ab", "elemental_dragon_prop", False),
        ("$T1 Top Role Champion Used", "r1", "select", "role_champion_used_prop", False),
        ("$T2 Support Role Champion Used", "r1", "select", "role_champion_used_prop", False),
        ("First Tower Destroy Location", "r1", "select", "first_tower_location_prop", False),
        ("First Tower Destroyed Location", "r1", "select", "first_tower_location_prop", False),
        ("First Tower Destroyed Time (Minutes)", "r1", "ou", "first_tower_time_prop", False),
        ("First Tower Destroyed Within 13 Minutes", "r1", "ab", "first_tower_time_prop", False),
        ("First Rift Herald Summoned Location", "r1", "select", "first_herald_location_prop", False),
        ("First Tier 3 Tower Destroy Location", "r1", "select", "first_high_ground_tower_location_prop", False),
        ("First Voidborn Scuttler Spawn Location", "r1", "ab", "first_scuttler_location_prop", False),
        ("Inhibitor Respawn Occur", "r1", "ab", "inhibitor_respawn_prop", False),
        ("Last Killed Champion Role", "r1", "select", "last_killed_role_prop", False),
        ("Last Killed Champion Role upon Slaying the First Baron", "r1", "select", "last_killed_role_baron_prop", False),
        ("Map With Fastest Atakhan Slain", "full", "select", "fastest_atakhan_map_prop", False),
        ("Group Alpha Winner", "outright", "select", "group_winner_prop", False),
        ("Group Omega Winner", "outright", "select", "group_winner_prop", False),
        ("Blue Side Support Role Brought Summoner Skills", "r1", "select", "summoner_spells_prop", False),
        ("Elder Dragon Spawned", "r1", "ab", "elder_dragon_prop", False),
        ("Elder Dragon To Be Slayed", "r1", "ab", "elder_dragon_prop", True),
    ]
    for tpl, rk, tag, expected_slug, expected_modelable in templates:
        assert is_mapped_i18n_template(tpl) is True
        assert resolve_market_type_and_category(tpl, rk, tag) == (expected_slug, "prop")
        spec_with_rt = classify_market(tpl, "R1" if rk == "r1" else "Chung cuộc", "T1", "GEN", expected_slug)
        assert spec_with_rt.market_type == expected_slug and spec_with_rt.is_modelable is expected_modelable
        spec_raw = classify_market(tpl, "R1" if rk == "r1" else "Chung cuộc", "T1", "GEN", "")
        assert spec_raw.market_type == expected_slug and spec_raw.is_modelable is expected_modelable

    vi_raybet_fallbacks = [
        ("Vị trí xuất hiện Cua kì cục đầu tiên", "R1", "first_scuttler_location_prop"),
        ("Nhà lính phục hồi", "R1", "inhibitor_respawn_prop"),
        ("Vị trí tướng bị giết cuối cùng", "R1", "last_killed_role_prop"),
        ("Vị trí tướng bị giết cuối cùng khi giết Baron đầu tiên", "R1", "last_killed_role_baron_prop"),
        ("Đội thắng Nhóm Alpha", "Chung cuộc", "group_winner_prop"),
        ("Đội thắng Nhóm Omega", "Chung cuộc", "group_winner_prop"),
        ("T1 Hỗ trợ sử dụng tướng", "R1", "role_champion_used_prop"),
    ]
    for vi_name, rlbl, expected_slug in vi_raybet_fallbacks:
        spec_vi = classify_market(vi_name, rlbl, "T1", "GEN", "")
        assert spec_vi.market_type == expected_slug and spec_vi.is_modelable is False

    ctx_no_fh = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="T1", sample_games=20, first_herald_rate=None),
        team_b=TeamQuantitativeStats(team_name="GEN", sample_games=20, first_herald_rate=0.55),
    )
    assert first_herald_prob_a(ctx_no_fh, 0.5) is None
    ctx_fh = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="T1", sample_games=30, first_herald_rate=0.70),
        team_b=TeamQuantitativeStats(team_name="GEN", sample_games=30, first_herald_rate=0.35),
    )
    assert (first_herald_prob_a(ctx_fh, 0.5) or 0.0) > 0.60
