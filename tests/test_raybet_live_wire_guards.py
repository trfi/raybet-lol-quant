"""Unit tests for live Raybet production wire guards (RNG Dragon/Baron props & Blue/Red side confirmation)."""
from __future__ import annotations

import pytest

from backend.engine import PredictionEngine, classify_market, coerce_match_input, parse_selection
from backend.engine.jev_client import JevClient
from backend.engine.llm_client import LlmClient


def _offline_engine() -> PredictionEngine:
    return PredictionEngine(jev_client=JevClient(api_key=""), llm_client=LlmClient(api_key="", fallback_api_key=""))


def _strong_team_a_ctx() -> dict:
    return {
        "data_reliability": 0.90,
        "prop_reliability": 0.86,
        "tournament_meta": {"patch_version": "16.18", "stage": "knockout_playoffs", "games_played": 55, "effective_stage_games": 50.0},
        "team_a": {
            "team_name": "T1", "sample_games": 38, "elo": 1690.0, "glicko_rd": 60.0, "recent_win_rate": 0.78,
            "early_agency_score": 0.82, "first_dragon_rate": 0.72, "first_baron_rate": 0.74, "first_blood_rate": 0.68,
            "patch_games_count": 14,
        },
        "team_b": {
            "team_name": "FLY", "sample_games": 34, "elo": 1510.0, "glicko_rd": 68.0, "recent_win_rate": 0.44,
            "early_agency_score": 0.35, "first_dragon_rate": 0.38, "first_baron_rate": 0.36, "first_blood_rate": 0.40,
            "patch_games_count": 12,
        },
    }


def test_rng_dragon_attribute_baron_form_and_baron_buff_classified_unmodelable() -> None:
    rng_markets = [
        ("First Elemental Dragon Attribute", "R1", "first_elemental_dragon_attribute"),
        ("2nd Elemental Dragon Attribute", "R1", ""),
        ("3rd Elemental Dragon Attribute", "R2", ""),
        ("Thuộc tính rồng nguyên tố đầu tiên", "R1", ""),
        ("First Baron's Form", "R1", "first_baron_s_form"),
        ("Hình thái Baron đầu tiên", "R1", ""),
        ("Total Members to Gain Hand of Baron Buff upon Slaying the First Baron", "R1", "total_members_to_gain_hand_of_baron_buff"),
        ("Tổng số người nhận bùa lợi Baron khi giết Baron đầu tiên", "R1", ""),
    ]
    for name, rlbl, raw_type in rng_markets:
        spec = classify_market(name, rlbl, "T1", "FLY", raw_type)
        assert spec.is_modelable is False, f"Expected unmodelable for {name}"
        assert spec.market_type not in {"first_dragon", "first_baron", "total_barons_ou"}

    # Genuine First Dragon / First Baron / Total Barons must remain modelable
    assert classify_market("Slain the First Dragon", "R1", "T1", "FLY", "first_dragon").is_modelable is True
    assert classify_market("Slain the First Baron", "R1", "T1", "FLY", "first_baron").is_modelable is True
    assert classify_market("Total Barons Slain", "R1", "T1", "FLY", "total_barons_ou").is_modelable is True


def test_parse_selection_explicit_blue_and_red_side_labels() -> None:
    spec = classify_market("Slain the First Dragon", "R1", "T1", "Red Canids", "first_dragon")
    for blue_lbl in ("Blue Side", "Bên xanh", "Đội xanh", "蓝方"):
        assert parse_selection(blue_lbl, spec, "T1", "Red Canids", selection_index=0).outcome_key == "blue"
    for red_lbl in ("Red Side", "Bên đỏ", "Đội đỏ", "红方"):
        assert parse_selection(red_lbl, spec, "T1", "Red Canids", selection_index=0).outcome_key == "red"
    # Real team names containing "Red" must still resolve to team B ("B"), never generic "red" side
    assert parse_selection("Red Canids", spec, "T1", "Red Canids", selection_index=1).outcome_key == "B"


@pytest.mark.asyncio
async def test_live_wire_payloads_skip_unconfirmed_side_and_map_confirmed_r1_only() -> None:
    engine = _offline_engine()
    ctx = _strong_team_a_ctx()
    base_markets = [
        {
            "market_id": "m_drg_attr", "round_label": "R1", "market_name": "First Elemental Dragon Attribute",
            "selections": [
                {"selection_id": "da_1", "name": "Infernal", "decimal_odds": 5.50},
                {"selection_id": "da_2", "name": "Mountain", "decimal_odds": 5.50},
                {"selection_id": "da_3", "name": "Ocean", "decimal_odds": 5.50},
            ],
        },
        {
            "market_id": "m_baron_form", "round_label": "R1", "market_name": "First Baron's Form",
            "selections": [
                {"selection_id": "bf_1", "name": "Hunting Baron", "decimal_odds": 2.90},
                {"selection_id": "bf_2", "name": "Territorial Baron", "decimal_odds": 2.90},
                {"selection_id": "bf_3", "name": "All-Seeing Baron", "decimal_odds": 2.90},
            ],
        },
        {
            "market_id": "m_baron_buff", "round_label": "R1",
            "market_name": "Total Members to Gain Hand of Baron Buff upon Slaying the First Baron",
            "selections": [
                {"selection_id": "bb_ov", "name": ">4.5", "decimal_odds": 1.75},
                {"selection_id": "bb_un", "name": "<4.5", "decimal_odds": 2.02},
            ],
        },
        {
            "market_id": "m_fd_r1", "round_label": "R1", "market_name": "Slain the First Dragon", "raw_market_type": "first_dragon",
            "selections": [
                {"selection_id": "fd_blue", "name": "Blue Side", "decimal_odds": 2.68},
                {"selection_id": "fd_red", "name": "Red Side", "decimal_odds": 1.45},
            ],
        },
        {
            "market_id": "m_fblood_r1", "round_label": "R1", "market_name": "Draw First Blood", "raw_market_type": "first_blood",
            "selections": [
                {"selection_id": "fbl_blue", "name": "Blue Side", "decimal_odds": 2.50},
                {"selection_id": "fbl_red", "name": "Red Side", "decimal_odds": 1.50},
            ],
        },
        {
            "market_id": "m_fb_r2", "round_label": "R2", "market_name": "Slain the First Baron", "raw_market_type": "first_baron",
            "selections": [
                {"selection_id": "fb2_blue", "name": "Blue Side", "decimal_odds": 2.40},
                {"selection_id": "fb2_red", "name": "Red Side", "decimal_odds": 1.52},
            ],
        },
    ]

    # 1) Default side_confirmed=False -> zero fake edges on Blue Side (2.68) vs Red Side (1.45)
    unconfirmed_match = {"match_id": "live_1", "tournament": "Worlds 2026", "bo_format": "BO3", "team_a": "T1", "team_b": "FLY", "markets": base_markets}
    assert coerce_match_input(unconfirmed_match).side_confirmed is False
    rep_unconf = await engine.analyze_match_report(unconfirmed_match, ctx, use_ai=False)
    for mkt in rep_unconf.markets:
        assert mkt.is_modelable is False
        assert all(s.stat_prob is None and s.tier == "SKIP" and s.kelly_stake_k == 0.0 for s in mkt.selections)

    # 2) side_confirmed=True with team_a_side_map1="red" -> R1 maps Blue->FLY (B), Red->T1 (A); R2 still SKIP!
    conf_red_a = {**unconfirmed_match, "side_confirmed": True, "team_a_side_map1": "red"}
    rep_conf = await engine.analyze_match_report(conf_red_a, ctx, use_ai=False)
    by_id = {m.market_id: m for m in rep_conf.markets}
    assert by_id["m_fd_r1"].is_modelable is True
    p_blue, p_red = by_id["m_fd_r1"].selections[0].stat_prob, by_id["m_fd_r1"].selections[1].stat_prob
    assert p_blue is not None and p_red is not None and p_red > p_blue
    assert (by_id["m_fblood_r1"].selections[1].stat_prob or 0.0) > (by_id["m_fblood_r1"].selections[0].stat_prob or 1.0)
    assert by_id["m_fb_r2"].is_modelable is False
    assert all(s.stat_prob is None and s.tier == "SKIP" for s in by_id["m_fb_r2"].selections)
