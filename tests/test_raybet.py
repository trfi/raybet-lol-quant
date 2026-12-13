from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.engine.adapters import coerce_match_input
from backend.engine.market_classifier import classify_market
from backend.providers.raybet import (
    CaptchaRequiredError,
    LiveExecutionDisabledError,
    RaybetAuthError,
    RaybetAuthManager,
    RaybetBetRejectedError,
    RaybetBettor,
    RaybetClient,
    RaybetMatchListType,
    RaybetSessionState,
    check_session_health,
    decode_jwt_claims,
    estimate_token_ttl_sec,
    fetch_bet_settlements,
    load_session_from_disk,
    normalize_match_detail,
    update_raybet_credentials,
)
from backend.providers.raybet.i18n_catalog import calc_stake_limits_k, parse_raybet_time


def _make_fake_jwt(payload: dict[str, Any]) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256","typ":"JWT"}').decode().rstrip("=")
    bdy = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{hdr}.{bdy}.fakesig"


SAMPLE_RAW_ODDS_PAYLOAD: dict[str, Any] = {
    "id": 38483527,
    "game_id": 70,
    "status": 1,
    "enable_parlay": 0,
    "round": "bo3",
    "start_time": "2026-12-09 17:00:00",
    "end_time": "2026-12-10 02:00:00",
    "tournament_id": 37523615,
    "tournament_name": "LCC解说主持杯",
    "tournament_short_name": "LOL Caster and Host Championship",
    "match_name": "OIG - VS - WE金",
    "match_short_name": "OIG - VS - WEG",
    "team": [
        {"team_id": 38283832, "team_name": "WE金", "team_short_name": "WEG", "pos": 2, "team_logo": "/file/weg.png", "score": {}},
        {"team_id": 38479838, "team_name": "OIG", "team_short_name": "OIG", "pos": 1, "team_logo": "/file/oig.png", "score": {}},
    ],
    "odds": [
        {
            "id": 77773016,
            "odds_id": 77773016,
            "odds_group_id": 18280,
            "match_stage": "final",
            "group_name": "获胜者",
            "group_short_name": "Winner",
            "tag": "win",
            "team_id": 38283832,
            "name": "WE金",
            "value": "",
            "odds": "1.69",
            "status": 1,
            "win": -1,
            "bet_limit": [10, 2000],
            "sort_index": 80000,
            "enable_parlay": 1,
        },
        {
            "id": 77773015,
            "odds_id": 77773015,
            "odds_group_id": 18280,
            "match_stage": "final",
            "group_name": "获胜者",
            "group_short_name": "Winner",
            "tag": "win",
            "team_id": 38479838,
            "name": "OIG",
            "value": "",
            "odds": "2.12",
            "status": 1,
            "win": -1,
            "bet_limit": [10, 2000],
            "sort_index": 80000,
            "enable_parlay": 1,
        },
        {
            "id": 77790376,
            "odds_id": 77790376,
            "odds_group_id": 18309,
            "match_stage": "r1",
            "group_name": "杀敌总数",
            "group_short_name": "Total Kills",
            "tag": "ou",
            "team_id": 0,
            "name": "大于>27.5",
            "value": ">27.5",
            "odds": "2.09",
            "status": 1,
            "win": -1,
            "bet_limit": [10, 1000],
            "sort_index": 75000,
            "enable_parlay": 0,
        },
        {
            "id": 77790377,
            "odds_id": 77790377,
            "odds_group_id": 18309,
            "match_stage": "r1",
            "group_name": "杀敌总数",
            "group_short_name": "Total Kills",
            "tag": "ou",
            "team_id": 0,
            "name": "小于<27.5",
            "value": "<27.5",
            "odds": "1.71",
            "status": 1,
            "win": -1,
            "bet_limit": [10, 1000],
            "sort_index": 75000,
            "enable_parlay": 0,
        },
        {
            "id": 77790378,
            "odds_id": 77790378,
            "odds_group_id": 18309,
            "match_stage": "r1",
            "group_name": "杀敌总数",
            "group_short_name": "Total Kills",
            "tag": "ou",
            "team_id": 0,
            "name": "小于<25.5",
            "value": "<25.5",
            "odds": "1.99",
            "status": 4,
            "win": -1,
            "bet_limit": [10, 1000],
            "sort_index": 75000,
            "enable_parlay": 0,
        },
        {
            "id": 77790420,
            "odds_id": 77790420,
            "odds_group_id": 18400,
            "match_stage": "r1",
            "group_name": "谁先获得五杀",
            "group_short_name": "First Team to Get 5 Kills",
            "tag": "win",
            "team_id": 38479838,
            "name": "OIG",
            "value": "",
            "odds": "1.88",
            "status": 1,
            "win": -1,
            "bet_limit": [10, 1000],
            "sort_index": 70000,
            "enable_parlay": 0,
        },
        {
            "id": 77790421,
            "odds_id": 77790421,
            "odds_group_id": 18400,
            "match_stage": "r1",
            "group_name": "谁先获得五杀",
            "group_short_name": "First Team to Get 5 Kills",
            "tag": "win",
            "team_id": 38283832,
            "name": "WE金",
            "value": "",
            "odds": "1.88",
            "status": 1,
            "win": -1,
            "bet_limit": [10, 1000],
            "sort_index": 70000,
            "enable_parlay": 0,
        },
    ],
}


def test_time_and_stake_limit_conversion() -> None:
    dt_vn = parse_raybet_time("2026-12-09 17:00:00")
    assert dt_vn is not None
    assert dt_vn.hour == 16
    assert dt_vn.utcoffset() is not None and dt_vn.utcoffset().total_seconds() == 7 * 3600

    min_k, max_k, raw_lim = calc_stake_limits_k([10, 1000], exrate=0.30, decimal_odds=1.71, is_live=False)
    assert min_k == 34.0
    assert max_k == 3333.0
    assert raw_lim == (10, 1000)

    _, live_high_odds_max, _ = calc_stake_limits_k([10, 1000], exrate=0.30, decimal_odds=7.5, is_live=True)
    assert live_high_odds_max == 1999.0


def test_normalize_match_detail_and_engine_compatibility() -> None:
    detail = normalize_match_detail(SAMPLE_RAW_ODDS_PAYLOAD, i18n_vi={}, exrate=0.30, include_props=True)
    assert detail.team_a == "OIG"
    assert detail.team_b == "WEG"
    assert detail.bo_type == 3
    assert detail.bo_format == "BO3"
    assert detail.market_count == 3

    winner_mkt = next(m for m in detail.markets if m.market_type == "match_winner")
    assert winner_mkt.selections[0].name_vi == "OIG"
    assert winner_mkt.selections[0].decimal_odds == 2.12
    assert winner_mkt.selections[1].name_vi == "WEG"
    assert winner_mkt.selections[1].decimal_odds == 1.69
    assert abs(sum(s.implied_prob_devig for s in winner_mkt.selections) - 1.0) < 1e-5

    kills_mkt = next(m for m in detail.markets if m.market_type == "total_kills_ou")
    assert len(kills_mkt.selections) == 2
    assert kills_mkt.selections[0].name_vi == ">27.5"
    assert kills_mkt.selections[1].name_vi == "<27.5"
    assert kills_mkt.selections[1].max_stake_k == 3333.0

    race_mkt = next(m for m in detail.markets if "race_to_5" in m.market_type)
    parsed_spec = classify_market(
        race_mkt.market_name_vi, race_mkt.round_label, detail.team_a, detail.team_b, race_mkt.raw_market_type
    )
    assert parsed_spec.market_type == "race_to_kills_winner"
    assert parsed_spec.race_target == 5

    eng_input = coerce_match_input(detail)
    assert len(eng_input.markets) == detail.market_count == 3

    main_only = normalize_match_detail(SAMPLE_RAW_ODDS_PAYLOAD, i18n_vi={}, exrate=0.30, include_props=False)
    assert main_only.market_count == 1
    assert main_only.markets[0].market_category == "main"


def test_multiline_ou_group_splitting() -> None:
    raw = json.loads(json.dumps(SAMPLE_RAW_ODDS_PAYLOAD))
    raw["odds"].append(
        {
            "id": 77790379,
            "odds_id": 77790379,
            "odds_group_id": 18309,
            "match_stage": "r1",
            "group_short_name": "Total Kills",
            "tag": "ou",
            "team_id": 0,
            "name": "大于>25.5",
            "value": ">25.5",
            "odds": "1.78",
            "status": 1,
            "bet_limit": [10, 1000],
            "sort_index": 75000,
        }
    )
    for o in raw["odds"]:
        if o["id"] == 77790378:
            o["status"] = 1

    detail = normalize_match_detail(raw, exrate=0.30)
    ou_mkts = [m for m in detail.markets if m.market_type == "total_kills_ou"]
    assert len(ou_mkts) == 2
    assert all(len(m.selections) == 2 for m in ou_mkts)


def test_jwt_decode_and_ttl() -> None:
    tok = _make_fake_jwt({"user_id": 115401012, "exp": 2_000_000_500})
    claims = decode_jwt_claims(tok)
    assert claims["user_id"] == 115401012
    ttl = estimate_token_ttl_sec(RaybetSessionState(socket_auth_token=tok), now_ts=2_000_000_000)
    assert ttl == 500


def test_dokploy_env_fallback_and_disk_priority(tmp_path: Path) -> None:
    env_ls = json.dumps(
        {
            "rb.deviceId": "env_dev_111",
            "userToken": json.dumps({"token": "env_utok_1", "JWT": "env_jwt_1", "userInfo": {"username": "envuser"}}),
        }
    )
    state_from_ls_env = load_session_from_disk(data_dir=tmp_path, environ={"RAYBET_LOCALSTORAGE_JSON": env_ls})
    assert state_from_ls_env.merchant_token == "env_utok_1"
    assert state_from_ls_env.jwt == "env_jwt_1"
    assert state_from_ls_env.device_id == "env_dev_111"
    assert state_from_ls_env.source == "env:RAYBET_LOCALSTORAGE_JSON"

    state_from_split_env = load_session_from_disk(
        data_dir=tmp_path,
        environ={"RAYBET_USER_TOKEN": "split_utok", "RAYBET_JWT": "split_jwt", "RAYBET_DEVICE_ID": "split_dev"},
    )
    assert state_from_split_env.merchant_token == "split_utok"
    assert state_from_split_env.jwt == "split_jwt"
    assert state_from_split_env.device_id == "split_dev"

    # Once localStorage.json is persisted at runtime, disk MUST override stale startup env vars
    (tmp_path / "localStorage.json").write_text(
        json.dumps(
            {
                "rb.deviceId": "disk_dev_999",
                "userToken": json.dumps({"token": "disk_utok_fresh", "JWT": "disk_jwt_fresh"}),
            }
        ),
        encoding="utf-8",
    )
    state_merged = load_session_from_disk(
        data_dir=tmp_path,
        environ={"RAYBET_USER_TOKEN": "split_utok", "RAYBET_JWT": "split_jwt", "RAYBET_DEVICE_ID": "split_dev"},
    )
    assert state_merged.merchant_token == "disk_utok_fresh"
    assert state_merged.jwt == "disk_jwt_fresh"
    assert state_merged.device_id == "disk_dev_999"
    assert state_merged.source == "disk:localStorage.json"


@pytest.mark.asyncio
async def test_auth_refresh_hot_update_and_expiry_status(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/user":
            auth_hdr = req.headers.get("Authorization", "")
            if "fresh_jwt_token" in auth_hdr or "hot_jwt_999" in auth_hdr:
                return httpx.Response(
                    200,
                    json={"code": 200, "result": {"id": 115401012, "username": "truongfiu", "balance": "206.00"}},
                )
            return httpx.Response(200, json={"code": 401, "desc": "invalid signature"})
        if req.url.path == "/user/gameUrl":
            if req.url.params.get("token") in ("valid_m_tok", "hot_utok_only"):
                return httpx.Response(
                    200,
                    json={"result": 0, "data": {"url": "https://www.rbvn6.com/?payload=fresh_jwt_token"}},
                )
            return httpx.Response(200, json={"result": 401, "desc": "expired"})
        if req.url.path == "/register/info":
            return httpx.Response(200, json={"result": 0, "enable": True, "siteKey": "0x4AAA"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        mgr = RaybetAuthManager(
            data_dir=tmp_path,
            session=RaybetSessionState(jwt="stale_jwt", merchant_token="valid_m_tok", device_id="abc"),
        )
        prof = await mgr.ensure_authenticated(http)
        assert prof.balance_k == 206.0
        assert mgr.session.jwt == "fresh_jwt_token"

        # Invalid hot token update MUST fail and NOT create/overwrite localStorage.json
        with pytest.raises(CaptchaRequiredError):
            await update_raybet_credentials(
                user_token="bad_expired_utok",
                jwt="bad_jwt",
                data_dir=tmp_path,
                http_client=http,
            )
        assert not (tmp_path / "localStorage.json").exists()

        # Valid hot token update via pasted localStorage.json persists atomically and never echoes secrets
        pasted_ls = json.dumps(
            {
                "rb.deviceId": "dev_hot_1",
                "userToken": json.dumps({"token": "hot_utok_only", "JWT": "hot_jwt_999"}),
            }
        )
        res = await update_raybet_credentials(
            local_storage_json=pasted_ls,
            data_dir=tmp_path,
            http_client=http,
        )
        assert res["ok"] is True
        assert res["session_valid"] is True
        assert res["user_token_expired"] is False
        assert res["balance_k"] == 206.0
        assert "hot_jwt_999" not in json.dumps(res)
        assert "hot_utok_only" not in json.dumps(res)
        assert (tmp_path / "localStorage.json").exists()

        # When persisted token later expires & hits CAPTCHA, check_session_health reports expiry cleanly
        (tmp_path / "localStorage.json").write_text(
            json.dumps({"rb.deviceId": "dev_hot_1", "userToken": json.dumps({"token": "expired_m", "JWT": "expired_j"})}),
            encoding="utf-8",
        )
        expired_health = await check_session_health(data_dir=tmp_path, http_client=http)
        assert expired_health["session_valid"] is False
        assert expired_health["user_token_expired"] is True
        assert expired_health["captcha_required"] is True


@pytest.mark.asyncio
async def test_fetch_bet_settlements_live_and_dry_run(tmp_path: Path) -> None:
    (tmp_path / "localStorage.json").write_text(
        json.dumps({"rb.deviceId": "dev1", "userToken": json.dumps({"token": "t1", "JWT": "valid_jwt"})}),
        encoding="utf-8",
    )

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/user":
            return httpx.Response(200, json={"code": 200, "result": {"id": 1, "username": "truongfiu", "balance": "206.00"}})
        if req.url.path == "/v2/order":
            st = int(req.url.params.get("status") or 0)
            if st == 1:
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": [
                            {
                                "id": 99001,
                                "order_number": "ORD99001",
                                "status": 1,
                                "win": 1,
                                "total_stake": "50.00",
                                "total_bonus": "95.00",
                                "detail": [{"match_id": 38483518, "odds_id": 77771972, "odds": "1.90", "win": 1}],
                            }
                        ],
                    },
                )
            if st == 4:
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": [
                            {
                                "id": 99002,
                                "status": 4,
                                "win": 99,
                                "total_stake": "34.00",
                                "total_bonus": "0.00",
                                "detail": [{"match_id": 38483518, "odds_id": 77771999, "odds": "1.85", "win": 99}],
                            }
                        ],
                    },
                )
        if req.url.path == "/v2/odds":
            mid = req.url.params.get("match_id")
            if mid == "38483518":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": {
                            "id": 38483518,
                            "status": 3,
                            "odds": [
                                {"id": 77778220, "odds_id": 77778220, "status": 5, "win": 1, "odds": "1.00"},
                                {"id": 77778221, "odds_id": 77778221, "status": 5, "win": 0, "odds": "2.70"},
                                {"id": 77778222, "odds_id": 77778222, "status": 1, "win": -1, "odds": "1.90"},
                            ],
                        },
                    },
                )
            if mid == "38489999":
                return httpx.Response(200, json={"code": 200, "result": {"id": 38489999, "status": 5, "odds": []}})
        return httpx.Response(200, json={"code": 200, "result": []})

    pending = [
        {"bet_id": "b_live_won", "mode": "live", "raybet_order_id": "99001", "match_id": "38483518", "selection_id": "77771972"},
        {"bet_id": "b_live_void", "mode": "live", "raybet_order_id": "99002", "match_id": "38483518", "selection_id": "77771999"},
        {"bet_id": "b_dry_won", "mode": "dry_run", "match_id": "38483518", "selection_id": "77778220"},
        {"bet_id": "b_dry_lost", "mode": "dry_run", "match_id": "38483518", "selection_id": "77778221"},
        {"bet_id": "b_dry_open", "mode": "dry_run", "match_id": "38483518", "selection_id": "77778222"},
        {"bet_id": "b_dry_cancelled_match", "mode": "dry_run", "match_id": "38489999", "selection_id": "12345"},
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        settlements = await fetch_bet_settlements(pending, data_dir=tmp_path, http_client=http)

    assert settlements["b_live_won"]["status"] == "won"
    assert settlements["b_live_won"]["settled_odds"] == 1.9
    assert settlements["b_live_void"]["status"] == "void"
    assert settlements["b_dry_won"] == {
        "status": "won",
        "settled_odds": None,
        "reason": settlements["b_dry_won"]["reason"],
    }
    assert settlements["b_dry_lost"]["status"] == "lost"
    assert settlements["b_dry_cancelled_match"]["status"] == "void"
    assert "b_dry_open" not in settlements


@pytest.mark.asyncio
async def test_fetch_bet_settlements_voids_unplayed_maps_only_on_finished_series(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/odds":
            mid = req.url.params.get("match_id")
            if mid == "38486947":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": {
                            "id": 38486947,
                            "status": 3,
                            "round": "bo5",
                            "team": [
                                {"team_id": 1, "pos": 1, "team_short_name": "Kanji", "score": {"total": 0, "r1": 0, "r2": 0, "r3": 0}},
                                {"team_id": 2, "pos": 2, "team_short_name": "BvP", "score": {"total": 3, "r1": 1, "r2": 1, "r3": 1}},
                            ],
                            "odds": [
                                {"id": 77885242, "odds_id": 77885242, "match_stage": "r4", "status": 4, "win": -1, "odds": "1.55"},
                                {"id": 77887190, "odds_id": 77887190, "match_stage": "r4", "status": 4, "win": -1, "odds": "1.60"},
                                {"id": 77887260, "odds_id": 77887260, "match_stage": "r5", "status": 4, "win": -1, "odds": "1.65"},
                                {"id": 77887120, "odds_id": 77887120, "match_stage": "r3", "status": 4, "win": -1, "odds": "1.55"},
                            ],
                        },
                    },
                )
            if mid == "38486306":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": {
                            "id": 38486306,
                            "status": 2,
                            "round": "bo5",
                            "team": [
                                {"team_id": 3, "pos": 1, "team_short_name": "VfB", "score": {"total": 1, "r1": 1, "r2": 0}},
                                {"team_id": 4, "pos": 2, "team_short_name": "Bandits", "score": {"total": 1, "r1": 0, "r2": 1}},
                            ],
                            "odds": [
                                {"id": 88001, "odds_id": 88001, "match_stage": "r4", "status": 4, "win": -1, "odds": "1.70"},
                            ],
                        },
                    },
                )
        return httpx.Response(200, json={"code": 200, "result": []})

    pending = [
        {"bet_id": "b_r4_win", "mode": "dry_run", "match_id": "38486947", "selection_id": "77885242", "round_label": "R4"},
        {"bet_id": "b_r4_baron", "mode": "dry_run", "match_id": "38486947", "selection_id": "77887190", "round_label": "R4"},
        {"bet_id": "b_r5_baron", "mode": "dry_run", "match_id": "38486947", "selection_id": "77887260", "round_label": "R5"},
        {"bet_id": "b_r5_pruned", "mode": "dry_run", "match_id": "38486947", "selection_id": "99999999", "round_label": "R5"},
        {"bet_id": "b_r3_pending", "mode": "dry_run", "match_id": "38486947", "selection_id": "77887120", "round_label": "R3"},
        {"bet_id": "b_live_r4", "mode": "dry_run", "match_id": "38486306", "selection_id": "88001", "round_label": "R4"},
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        settlements = await fetch_bet_settlements(pending, data_dir=tmp_path, http_client=http)

    assert settlements["b_r4_win"]["status"] == "void"
    assert settlements["b_r4_baron"]["status"] == "void"
    assert settlements["b_r5_baron"]["status"] == "void"
    assert settlements["b_r5_pruned"]["status"] == "void"
    assert "b_r3_pending" not in settlements
    assert "b_live_r4" not in settlements


@pytest.mark.asyncio
async def test_fetch_bet_settlements_edge_cases_and_date_hint_fallback(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v2/odds":
            mid = req.url.params.get("match_id")
            if mid == "m_zero_padded":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": {
                            "id": "m_zero_padded",
                            "status": 3,
                            "round": "bo3",
                            "team": [
                                {"team_id": 1, "pos": 1, "team_short_name": "A", "score": {"total": 2, "r1": 1, "r2": 1, "r3": 0}},
                                {"team_id": 2, "pos": 2, "team_short_name": "B", "score": {"total": 0, "r1": 0, "r2": 0, "r3": 0}},
                            ],
                            "odds": [
                                {"id": 101, "match_stage": "r3", "status": 4, "win": -1},
                                {"id": 102, "match_stage": "final", "status": 4, "win": -1},
                            ],
                        },
                    },
                )
            if mid == "m_lagging_score":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": {
                            "id": "m_lagging_score",
                            "status": 3,
                            "round": "bo5",
                            "team": [
                                {"team_id": 1, "pos": 1, "team_short_name": "A", "score": {"total": 2, "r1": 1, "r2": 1, "r3": 0}},
                                {"team_id": 2, "pos": 2, "team_short_name": "B", "score": {"total": 1, "r1": 0, "r2": 0, "r3": 1}},
                            ],
                            "odds": [
                                {"id": 201, "match_stage": "r4", "status": 5, "win": 1},
                                {"id": 202, "match_stage": "r4", "status": 4, "win": -1},
                                {"id": 203, "match_stage": "r5", "status": 4, "win": -1},
                            ],
                        },
                    },
                )
            if mid == "m_bo2_draw":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": {
                            "id": "m_bo2_draw",
                            "status": 3,
                            "round": "bo2",
                            "team": [
                                {"team_id": 1, "pos": 1, "team_short_name": "A", "score": {"total": 1, "r1": 1, "r2": 0}},
                                {"team_id": 2, "pos": 2, "team_short_name": "B", "score": {"total": 1, "r1": 0, "r2": 1}},
                            ],
                            "odds": [{"id": 301, "match_stage": "r2", "status": 4, "win": -1}],
                        },
                    },
                )
            if mid == "m_zero_score":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": {
                            "id": "m_zero_score",
                            "status": 3,
                            "team": [
                                {"team_id": 1, "pos": 1, "team_short_name": "A", "score": {"total": 0}},
                                {"team_id": 2, "pos": 2, "team_short_name": "B", "score": {"total": 0}},
                            ],
                            "odds": [{"id": 401, "match_stage": "r1", "status": 4, "win": -1}],
                        },
                    },
                )
            if mid == "m_old_finished":
                return httpx.Response(200, json={"code": 200, "result": None})
        if req.url.path == "/v2/match" and req.url.params.get("match_type") == "4":
            if req.url.params.get("date") == "2026-12-01":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "result": [
                            {
                                "id": "m_old_finished",
                                "status": 3,
                                "round": "bo5",
                                "team": [
                                    {"team_id": 1, "pos": 1, "team_short_name": "A", "score": {"total": 3, "r1": 1, "r2": 1, "r3": 0, "r4": 1}},
                                    {"team_id": 2, "pos": 2, "team_short_name": "B", "score": {"total": 1, "r1": 0, "r2": 0, "r3": 1, "r4": 0}},
                                ],
                                "odds": [],
                            }
                        ],
                    },
                )
        return httpx.Response(200, json={"code": 200, "result": []})

    pending = [
        {"bet_id": "b_bo3_r3", "mode": "dry_run", "match_id": "m_zero_padded", "selection_id": "101", "round_label": "R3"},
        {"bet_id": "b_final_mismatch", "mode": "dry_run", "match_id": "m_zero_padded", "selection_id": "102", "round_label": "R4"},
        {"bet_id": "b_lag_r4_prop", "mode": "dry_run", "match_id": "m_lagging_score", "selection_id": "202", "round_label": "R4"},
        {"bet_id": "b_lag_r5", "mode": "dry_run", "match_id": "m_lagging_score", "selection_id": "203", "round_label": "R5"},
        {"bet_id": "b_bo2_r2", "mode": "dry_run", "match_id": "m_bo2_draw", "selection_id": "301", "round_label": "R2"},
        {"bet_id": "b_zero_r1", "mode": "dry_run", "match_id": "m_zero_score", "selection_id": "401", "round_label": "R1"},
        {"bet_id": "b_old_bo5_r5", "mode": "dry_run", "match_id": "m_old_finished", "selection_id": "501", "round_label": "R5"},
        {"bet_id": "b_old_bo5_r4", "mode": "dry_run", "match_id": "m_old_finished", "selection_id": "502", "round_label": "R4"},
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        settlements = await fetch_bet_settlements(
            pending,
            data_dir=tmp_path,
            http_client=http,
            date_hints={"m_old_finished": "2026-12-01"},
        )

    assert settlements["b_bo3_r3"]["status"] == "void"
    assert "b_final_mismatch" not in settlements
    assert "b_lag_r4_prop" not in settlements
    assert settlements["b_lag_r5"]["status"] == "void"
    assert "b_bo2_r2" not in settlements
    assert "b_zero_r1" not in settlements
    assert settlements["b_old_bo5_r5"]["status"] == "void"
    assert "b_old_bo5_r4" not in settlements


@pytest.mark.asyncio
async def test_bettor_dry_run_and_live_safety_guards(tmp_path: Path) -> None:
    post_order_attempts = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal post_order_attempts
        if req.method == "POST" and req.url.path == "/v2/order":
            post_order_attempts += 1
            return httpx.Response(200, json={"code": 200, "result": "172.00"})
        if req.url.path == "/v2/odds":
            return httpx.Response(200, json={"code": 200, "result": SAMPLE_RAW_ODDS_PAYLOAD})
        if req.url.path == "/v2/i18n":
            return httpx.Response(200, json={"code": 200, "result": {"Total Kills": "Giết địch tổng số"}})
        if req.url.path == "/v2/currency":
            return httpx.Response(200, json={"code": 200, "result": {"VND(K)": {"exrate": "0.30"}}})
        if req.url.path == "/v2/user":
            return httpx.Response(
                200, json={"code": 200, "result": {"id": 115401012, "username": "truongfiu", "balance": "206.00"}}
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        bettor = RaybetBettor(data_dir=tmp_path, http_client=http)

        res = await bettor.place_bet(
            match_id="38483527",
            market_id="mkt_18309",
            selection_id="77790377",
            stake_k=34,
            expected_odds=1.71,
        )
        assert res.dry_run is True
        assert res.executed is False
        assert post_order_attempts == 0

        with pytest.raises(LiveExecutionDisabledError):
            await bettor.place_bet(
                match_id="38483527",
                market_id="mkt_18309",
                selection_id="77790377",
                stake_k=34,
                expected_odds=1.71,
                dry_run=False,
                allow_live_execution=False,
            )
        assert post_order_attempts == 0

        with pytest.raises(RaybetBetRejectedError):
            await bettor.place_bet(
                match_id="38483527",
                market_id="mkt_18309",
                selection_id="77790377",
                stake_k=10,
                expected_odds=1.71,
                dry_run=True,
            )
        assert post_order_attempts == 0


@pytest.mark.asyncio
async def test_client_mirror_failover(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "365raylines.com" in str(req.url):
            raise httpx.ConnectError("primary mirror down")
        if req.url.path == "/v2/match":
            return httpx.Response(200, json={"code": 200, "result": [SAMPLE_RAW_ODDS_PAYLOAD]})
        return httpx.Response(200, json={"code": 200, "result": {}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = RaybetClient(data_dir=tmp_path, http_client=http)
        matches = await client.get_matches(RaybetMatchListType.TODAY, date_str="2026-12-09")
        assert len(matches) == 1
        assert matches[0]["id"] == 38483527
