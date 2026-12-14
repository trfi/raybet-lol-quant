"""Unit tests for the 3-group Oracle's Elixir prediction engine upgrades."""
from __future__ import annotations

import math
import pytest

from backend.engine import (
    PredictionEngine,
    classify_market,
    coerce_match_input,
    coerce_quant_context,
    parse_selection,
    run_walk_forward_backtest,
)
from backend.engine.count_models import (
    build_map_kill_distribution,
    max_player_stat_over_prob,
    race_to_k_joint,
)
from backend.engine.dragon_models import (
    dragon_handicap_prob,
    dragon_soul_prob,
    elder_dragon_prob,
    total_dragons_over_prob,
)
from backend.engine.jev_client import JevClient
from backend.engine.jev_state import _build_jev_cache_key, _build_jev_state
from backend.engine.kelly import classify_correlation_group
from backend.engine.llm_client import LlmClient
from backend.engine.llm_prompts import _build_llm_cache_key, build_match_payload_summary
from backend.engine.objective_models import (
    first_inhibitor_prob_a,
    first_tower_prob_a,
    total_inhibitors_over_prob,
)
from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats
from backend.engine.series_models import compute_neutral_map_prob, logit


def _offline_engine() -> PredictionEngine:
    return PredictionEngine(jev_client=JevClient(api_key=""), llm_client=LlmClient(api_key="", fallback_api_key=""))


def test_adapter_coerces_all_oe_team_player_and_lane_diff_fields() -> None:
    match = coerce_match_input({"match_id": "oe_1", "tournament": "LCK", "bo_format": "BO3", "team_a": "T1", "team_b": "GEN"})
    raw_ctx = {
        "data_reliability": 0.90,
        "team_a": {
            "team_name": "T1", "sample_games": 30, "elo": 1620.0, "global_elo": 1685.0, "global_rd": 55.0,
            "global_games_rated": 42, "win_rate_ahead_15": 0.86, "comeback_rate_behind_15": 0.34,
            "avg_gd15": 1450.0, "avg_gd10": 620.0, "avg_xpd15": 980.0, "avg_csd15": 18.5,
            "first_herald_rate": 0.64, "avg_void_grubs": 3.8, "avg_turret_plates": 5.4,
            "avg_inhibitors_for": 1.45, "avg_inhibitors_against": 0.55,
            "avg_elemental_drakes": 2.45, "avg_elders": 0.14, "early_stats_source": "direct",
            "kills_at_10_for": 2.4, "deaths_at_10_avg": 1.2, "kills_at_15_for": 4.9, "deaths_at_15_avg": 2.5,
            "lane_gd15_by_role": {"TOP": 320.0, "JUNGLE": 260.0, "MID": 410.0, "BOT": 350.0, "SUPPORT": 110.0},
            "role_damage_shares": [0.20, 0.14, 0.27, 0.31, 0.08],
            "active_roster": [{
                "player_name": "Faker", "role": "MID", "games": 30, "avg_kills": 4.1,
                "avg_dpm": 640.5, "avg_damage_share": 0.27, "avg_cspm": 9.1,
                "avg_vision_score": 32.4, "avg_kills_at_10": 0.85, "avg_gold_diff_at_15": 410.0,
            }],
        },
        "team_b": {
            "team_name": "GEN", "sample_games": 30, "elo": 1615.0, "global_elo": 1670.0, "global_rd": 58.0,
            "global_games_rated": 40, "lane_gd15_by_role": {"TOP": 120.0, "JUNGLE": 160.0, "MID": 110.0, "BOT": 250.0, "SUPPORT": 60.0},
        },
    }
    ctx = coerce_quant_context(raw_ctx, match)
    ta = ctx.team_a
    assert ta.global_elo == 1685.0 and ta.global_rd == 55.0 and ta.global_games_rated == 42
    assert ta.win_rate_ahead_15 == 0.86 and ta.comeback_rate_behind_15 == 0.34
    assert ta.avg_gd15 == 1450.0 and ta.avg_gd10 == 620.0 and ta.avg_xpd15 == 980.0 and ta.avg_csd15 == 18.5
    assert ta.first_herald_rate == 0.64 and ta.avg_void_grubs == 3.8 and ta.avg_turret_plates == 5.4
    assert ta.avg_inhibitors_for == 1.45 and ta.avg_inhibitors_against == 0.55
    assert ta.avg_elemental_drakes == 2.45 and ta.avg_elders == 0.14 and ta.early_stats_source == "direct"
    assert ta.kills_at_10_for == 2.4 and ta.deaths_at_10_avg == 1.2 and ta.kills_at_15_for == 4.9 and ta.deaths_at_15_avg == 2.5
    assert math.isclose(sum(ta.role_damage_shares), 1.0, abs_tol=1e-3)
    assert ctx.lane_diff_at_15 == {"TOP": 200.0, "JUNGLE": 100.0, "MID": 300.0, "BOT": 100.0, "SUPPORT": 50.0}
    p0 = ta.players[0]
    assert p0.avg_dpm == 640.5 and p0.avg_damage_share == 0.27 and p0.avg_cspm == 9.1
    assert p0.avg_vision_score == 32.4 and p0.avg_kills_at_10 == 0.85 and p0.avg_gold_diff_at_15 == 410.0


def test_global_glicko2_residual_region_offset_bounded_micro_and_fallback() -> None:
    local_a = TeamQuantitativeStats(team_name="LCK1", elo=1600.0, glicko_rd=65.0, sample_games=30, region_code="LCK", region_elo_offset=85.0)
    local_b = TeamQuantitativeStats(team_name="LEC1", elo=1600.0, glicko_rd=65.0, sample_games=30, region_code="LEC", region_elo_offset=20.0)
    ctx_local = MatchQuantitativeContext(team_a=local_a, team_b=local_b, data_reliability=0.90)
    p_local = compute_neutral_map_prob(ctx_local)

    # Partial global_elo (<5 games rated on B) must fall back 100% identically to local Elo
    ctx_partial = MatchQuantitativeContext(
        team_a=local_a.model_copy(update={"global_elo": 1750.0, "global_rd": 50.0, "global_games_rated": 30}),
        team_b=local_b.model_copy(update={"global_elo": 1450.0, "global_rd": 50.0, "global_games_rated": 4}),
        data_reliability=0.90,
    )
    assert compute_neutral_map_prob(ctx_partial) == pytest.approx(p_local, abs=1e-12)

    # Equal global_elo with different region offsets should give much smaller region shift (0.25x vs 1.0x)
    g_a = local_a.model_copy(update={"global_elo": 1600.0, "global_rd": 65.0, "global_games_rated": 25})
    g_b = local_b.model_copy(update={"global_elo": 1600.0, "global_rd": 65.0, "global_games_rated": 25})
    p_global_even = compute_neutral_map_prob(MatchQuantitativeContext(team_a=g_a, team_b=g_b, data_reliability=0.90))
    assert 0.50 < p_global_even < p_local

    # Micro-adjustment from ahead@15, comeback@15, and lane_diff_at_15 is strictly bounded to +/-0.14 log-odds
    ctx_extreme = MatchQuantitativeContext(
        team_a=g_a.model_copy(update={"win_rate_ahead_15": 1.0, "comeback_rate_behind_15": 0.9}),
        team_b=g_b.model_copy(update={"win_rate_ahead_15": 0.0, "comeback_rate_behind_15": 0.0}),
        lane_diff_at_15={"TOP": 4000.0, "MID": 4000.0, "BOT": 4000.0},
        data_reliability=1.0,
    )
    ctx_base_rel1 = MatchQuantitativeContext(team_a=g_a, team_b=g_b, data_reliability=1.0)
    lo_delta = logit(compute_neutral_map_prob(ctx_extreme)) - logit(compute_neutral_map_prob(ctx_base_rel1))
    assert 0.13 <= lo_delta <= 0.1401


def test_new_and_upgraded_objective_models_and_selection_parsing() -> None:
    for name, rlbl, expected in [
        ("Destroy First Tower", "R1", "first_tower"),
        ("Destroyed the First Inhibitor", "R1", "first_inhibitor"),
        ("Dragons Slain Handicap", "R1", "dragon_handicap"),
        ("Elder Dragon To Be Slayed", "R1", "elder_dragon_prop"),
        ("Rồng Ngàn Tuổi bị giết", "R1", "elder_dragon_prop"),
    ]:
        spec = classify_market(name, rlbl, "T1", "BLG")
        assert spec.market_type == expected and spec.is_modelable is True

    # Elder Dragon Spawned stays non-modelable until spawned-specific pricing exists (P1-5)
    for spawned_name in ("Elder Dragon Spawned", "Rồng Ngàn Tuổi xuất hiện"):
        sp = classify_market(spawned_name, "R1", "T1", "BLG", "elder_dragon_prop")
        assert sp.market_type == "elder_dragon_prop" and sp.is_modelable is False

    eld_spec = classify_market("Elder Dragon To Be Slayed", "R1", "T1", "BLG", "elder_dragon_prop")
    assert parse_selection("Yes", eld_spec, "T1", "BLG").outcome_key == "yes"
    assert parse_selection("Không", eld_spec, "T1", "BLG").outcome_key == "no"
    assert parse_selection(">0.5", eld_spec, "T1", "BLG").outcome_key == "over"
    assert parse_selection("<0.5", eld_spec, "T1", "BLG").line == 0.5
    # Whole-word yes/no matching must NOT misclassify team names containing "no" (P1-4)
    ds_spec = classify_market("Dragon Soul", "R1", "Nongshim RedForce", "Nova Esports", "dragon_soul")
    assert parse_selection("Nongshim RedForce", ds_spec, "Nongshim RedForce", "Nova Esports").outcome_key == "A"
    assert parse_selection("Nova Esports", ds_spec, "Nongshim RedForce", "Nova Esports").outcome_key == "B"
    assert parse_selection("Nongshim RedForce", eld_spec, "Nongshim RedForce", "Nova Esports").outcome_key == "A"

    siege_a = TeamQuantitativeStats(
        team_name="T1", sample_games=30, first_tower_rate=0.72, avg_turret_plates=6.0,
        first_herald_rate=0.70, avg_void_grubs=4.4, early_agency_score=0.78,
        avg_inhibitors_for=1.6, avg_inhibitors_against=0.4, win_rate_ahead_15=0.88,
        avg_elemental_drakes=2.6, avg_elders=0.22, avg_game_duration_min=35.5,
    )
    passive_b = TeamQuantitativeStats(
        team_name="BLG", sample_games=30, first_tower_rate=0.35, avg_turret_plates=2.4,
        first_herald_rate=0.32, avg_void_grubs=1.6, early_agency_score=0.34,
        avg_inhibitors_for=0.6, avg_inhibitors_against=1.5, win_rate_ahead_15=0.62,
        avg_elemental_drakes=1.6, avg_elders=0.18, avg_game_duration_min=35.5,
    )
    ctx = MatchQuantitativeContext(team_a=siege_a, team_b=passive_b, league_avg_duration_min=34.0)
    ctx_swap = MatchQuantitativeContext(team_a=passive_b, team_b=siege_a, league_avg_duration_min=34.0)

    # First tower & first inhibitor symmetry + directional signal
    p_ft = first_tower_prob_a(ctx, 0.60)
    assert p_ft > 0.62 and math.isclose(p_ft + first_tower_prob_a(ctx_swap, 0.40), 1.0, abs_tol=1e-9)
    p_fi = first_inhibitor_prob_a(ctx, 0.65)
    assert p_fi > 0.65 and math.isclose(p_fi + first_inhibitor_prob_a(ctx_swap, 0.35), 1.0, abs_tol=1e-9)

    # Total inhibitors O/U uses real avg_inhibitors_for/against when available
    ctx_hi_inh = ctx.model_copy(update={
        "team_a": siege_a.model_copy(update={"avg_inhibitors_for": 2.2, "avg_inhibitors_against": 1.4}),
        "team_b": passive_b.model_copy(update={"avg_inhibitors_for": 1.8, "avg_inhibitors_against": 1.6}),
    })
    ctx_lo_inh = ctx.model_copy(update={
        "team_a": siege_a.model_copy(update={"avg_inhibitors_for": 0.9, "avg_inhibitors_against": 0.2}),
        "team_b": passive_b.model_copy(update={"avg_inhibitors_for": 0.8, "avg_inhibitors_against": 0.3}),
    })
    assert total_inhibitors_over_prob(ctx_hi_inh, 0.55, 1.5) > total_inhibitors_over_prob(ctx_lo_inh, 0.55, 1.5)

    # Dragon handicap coherence & half-line complement
    p_dh_a = dragon_handicap_prob(ctx, 0.68, "A", -1.5)
    p_dh_b = dragon_handicap_prob(ctx, 0.68, "B", 1.5)
    assert math.isclose(p_dh_a + p_dh_b, 1.0, abs_tol=1e-9)
    assert p_dh_a > dragon_handicap_prob(ctx, 0.32, "A", -1.5)

    # Dragon soul uses avg_elemental_drakes independently of avg_elders
    ctx_high_eld = ctx.model_copy(update={
        "team_a": siege_a.model_copy(update={"avg_elders": 0.60}),
        "team_b": passive_b.model_copy(update={"avg_elders": 0.55}),
    })
    assert dragon_soul_prob(ctx_high_eld, 0.55, "yes") == pytest.approx(dragon_soul_prob(ctx, 0.55, "yes"), abs=1e-9)
    assert (elder_dragon_prob(ctx_high_eld, 0.55, "yes") or 0.0) > (elder_dragon_prob(ctx, 0.55, "yes") or 0.0)
    # P(elder slain) must never exceed P(dragon soul) and outputs are clipped (P1-5)
    ctx_extreme_eld = ctx.model_copy(update={
        "team_a": siege_a.model_copy(update={"avg_elders": 3.0, "avg_elemental_drakes": 1.0, "avg_game_duration_min": 25.0}),
        "team_b": passive_b.model_copy(update={"avg_elders": 3.0, "avg_elemental_drakes": 1.0, "avg_game_duration_min": 25.0}),
    })
    p_soul_ext = dragon_soul_prob(ctx_extreme_eld, 0.50, "yes")
    p_eld_ext = elder_dragon_prob(ctx_extreme_eld, 0.50, "yes")
    p_eld_no_ext = elder_dragon_prob(ctx_extreme_eld, 0.50, "no")
    assert p_eld_ext is not None and p_eld_no_ext is not None
    assert p_eld_ext <= p_soul_ext + 1e-9
    assert 0.005 <= p_eld_ext <= 0.995 and 0.005 <= p_eld_no_ext <= 0.995
    p_ey, p_en = elder_dragon_prob(ctx, 0.55, "yes"), elder_dragon_prob(ctx, 0.55, "no")
    assert p_ey is not None and p_en is not None and math.isclose(p_ey + p_en, 1.0, abs_tol=1e-9)
    assert elder_dragon_prob(ctx, 0.55, "over", 0.5) == pytest.approx(p_ey, abs=1e-9)
    assert elder_dragon_prob(ctx, 0.55, "A") is None
    assert total_dragons_over_prob(ctx, 0.55, 4.5) > 0.0

    # Correlation groups for newly enabled markets
    assert classify_correlation_group("dragon_handicap", "R1", "T1 -1.5", "T1", "BLG") == "side:A"
    assert classify_correlation_group("first_inhibitor", "R1", "T1", "T1", "BLG") == "side:A"
    assert classify_correlation_group("elder_dragon_prop", "R1", "Yes") == "tempo_long:R1"
    assert classify_correlation_group("elder_dragon_prop", "R1", "Không") == "tempo_short:R1"
    assert classify_correlation_group("first_tower", "R1", "T1", "T1", "BLG") == "first_tower:R1"


@pytest.mark.asyncio
async def test_pipeline_evaluates_all_four_newly_enabled_objective_markets() -> None:
    engine = _offline_engine()
    match = {
        "match_id": "oe_obj_1", "tournament": "LCK", "bo_format": "BO3", "team_a": "T1", "team_b": "GEN",
        "markets": [
            {"market_id": "ft", "round_label": "R1", "market_name": "Destroy First Tower", "selections": [
                {"selection_id": "ft_a", "name": "T1", "decimal_odds": 1.85},
                {"selection_id": "ft_b", "name": "GEN", "decimal_odds": 1.90},
            ]},
            {"market_id": "fi", "round_label": "R1", "market_name": "Destroyed the First Inhibitor", "selections": [
                {"selection_id": "fi_a", "name": "T1", "decimal_odds": 1.80},
                {"selection_id": "fi_b", "name": "GEN", "decimal_odds": 1.95},
            ]},
            {"market_id": "dh", "round_label": "R1", "market_name": "Dragons Slain Handicap", "selections": [
                {"selection_id": "dh_a", "name": "T1 -1.5", "decimal_odds": 2.10, "line": -1.5},
                {"selection_id": "dh_b", "name": "GEN +1.5", "decimal_odds": 1.70, "line": 1.5},
            ]},
            {"market_id": "ed", "round_label": "R1", "market_name": "Elder Dragon To Be Slayed", "selections": [
                {"selection_id": "ed_y", "name": "Yes", "decimal_odds": 3.40},
                {"selection_id": "ed_n", "name": "No", "decimal_odds": 1.28},
            ]},
        ],
    }
    ctx = {
        "data_reliability": 0.88,
        "team_a": {"team_name": "T1", "sample_games": 30, "elo": 1640, "first_tower_rate": 0.68, "avg_turret_plates": 5.5, "avg_elders": 0.16},
        "team_b": {"team_name": "GEN", "sample_games": 30, "elo": 1580, "first_tower_rate": 0.42, "avg_turret_plates": 3.2, "avg_elders": 0.12},
    }
    report = await engine.analyze_match_report(match, ctx, use_ai=False)
    for mkt in report.markets:
        assert mkt.is_modelable is True
        probs = [s.stat_prob for s in mkt.selections]
        assert all(p is not None for p in probs)
        assert math.isclose(sum(float(p) for p in probs if p is not None), 1.0, abs_tol=1e-4)


def test_direct_early_race_to_k_and_player_telemetry_order_stats() -> None:
    base_a = TeamQuantitativeStats(team_name="A", sample_games=30, first_to_5_kills_rate=0.68, first_to_10_kills_rate=0.66, early_agency_score=0.78)
    base_b = TeamQuantitativeStats(team_name="B", sample_games=30, first_to_5_kills_rate=0.35, first_to_10_kills_rate=0.36, early_agency_score=0.32)
    ctx_proxy = MatchQuantitativeContext(team_a=base_a, team_b=base_b)
    kd = build_map_kill_distribution(ctx_proxy, 0.50)

    ctx_direct = MatchQuantitativeContext(
        team_a=base_a.model_copy(update={
            "early_stats_source": "direct", "kills_at_10_for": 3.1, "deaths_at_10_avg": 0.9,
            "kills_at_15_for": 5.8, "deaths_at_15_avg": 2.0, "avg_gd10": 1100.0, "avg_xpd15": 1600.0,
        }),
        team_b=base_b.model_copy(update={
            "early_stats_source": "direct", "kills_at_10_for": 1.1, "deaths_at_10_avg": 2.8,
            "kills_at_15_for": 2.4, "deaths_at_15_avg": 5.2, "avg_gd10": -900.0, "avg_xpd15": -1300.0,
        }),
    )
    r5_proxy = sum(p for (ka, _), p in race_to_k_joint(ctx_proxy, 5, kd).items() if ka == 5)
    r5_direct = sum(p for (ka, _), p in race_to_k_joint(ctx_direct, 5, kd).items() if ka == 5)
    r10_proxy = sum(p for (ka, _), p in race_to_k_joint(ctx_proxy, 10, kd).items() if ka == 10)
    r10_direct = sum(p for (ka, _), p in race_to_k_joint(ctx_direct, 10, kd).items() if ka == 10)
    assert r5_direct > r5_proxy and r10_direct > r10_proxy

    # Hyper-carry damage share concentration + lane advantage boosts max player kills tail smoothly
    ctx_flat = MatchQuantitativeContext(team_a=base_a, team_b=base_b)
    ctx_carry = MatchQuantitativeContext(
        team_a=base_a.model_copy(update={"role_damage_shares": [0.15, 0.10, 0.24, 0.45, 0.06]}),
        team_b=base_b.model_copy(update={"role_damage_shares": [0.20, 0.20, 0.24, 0.28, 0.08]}),
        lane_diff_at_15={"TOP": 100.0, "JUNGLE": 100.0, "MID": 250.0, "BOT": 1400.0, "SUPPORT": 200.0},
    )
    p_flat = max_player_stat_over_prob(ctx_flat, kd, 7.5, "kills")
    p_carry = max_player_stat_over_prob(ctx_carry, kd, 7.5, "kills")
    assert 0.005 < p_flat < p_carry < 0.995

    # Uniform lane_diff_at_15 across all 5 roles cancels out after renormalization (P2-9)
    ctx_uniform_lane = MatchQuantitativeContext(
        team_a=base_a,
        team_b=base_b,
        lane_diff_at_15={"TOP": 3000.0, "JUNGLE": 3000.0, "MID": 3000.0, "BOT": 3000.0, "SUPPORT": 3000.0},
    )
    assert max_player_stat_over_prob(ctx_uniform_lane, kd, 7.5, "kills") == pytest.approx(p_flat, abs=1e-9)


def test_jev_and_llm_telemetry_payloads_and_quantized_cache_keys() -> None:
    match = coerce_match_input({"match_id": "ai_oe", "tournament": "LCK", "bo_format": "BO3", "team_a": "T1", "team_b": "GEN"})
    base_raw = {
        "data_reliability": 0.88,
        "lane_diff_at_15": {"TOP": 240.0, "MID": 510.0, "BOT": -120.0},
        "team_a": {
            "team_name": "T1", "sample_games": 30, "elo": 1590.0, "global_elo": 1682.0, "global_rd": 54.0,
            "global_games_rated": 30, "avg_gd15": 1010.0, "win_rate_ahead_15": 0.842,
            "early_agency_score": 0.722, "avg_game_duration_min": 30.1, "first_blood_rate": 0.602,
            "first_tower_rate": 0.641, "first_dragon_rate": 0.581, "first_herald_rate": 0.621,
            "early_stats_source": "direct",
        },
        "team_b": {"team_name": "GEN", "sample_games": 30, "elo": 1580.0, "global_elo": 1641.0, "global_rd": 58.0, "global_games_rated": 25, "avg_gd15": 490.0, "early_stats_source": "hybrid"},
    }
    jitter_raw = {
        **base_raw,
        "lane_diff_at_15": {"TOP": 260.0, "MID": 495.0, "BOT": -110.0},
        "team_a": {
            **base_raw["team_a"],
            "global_elo": 1684.0, "global_rd": 55.0,
            "avg_gd15": 1040.0, "win_rate_ahead_15": 0.838, "early_agency_score": 0.718,
            "avg_game_duration_min": 30.2, "first_blood_rate": 0.598, "first_tower_rate": 0.639,
            "first_dragon_rate": 0.579, "first_herald_rate": 0.619,
        },
    }
    big_shift_raw = {**base_raw, "team_a": {**base_raw["team_a"], "avg_gd15": 1800.0}}
    elo_shift_raw = {**base_raw, "team_a": {**base_raw["team_a"], "global_elo": 1730.0}}

    ctx1 = coerce_quant_context(base_raw, match)
    ctx2 = coerce_quant_context(jitter_raw, match)
    ctx3 = coerce_quant_context(big_shift_raw, match)
    ctx4 = coerce_quant_context(elo_shift_raw, match)

    js1, js2, js3, js4 = (
        _build_jev_state(match, ctx1, []),
        _build_jev_state(match, ctx2, []),
        _build_jev_state(match, ctx3, []),
        _build_jev_state(match, ctx4, []),
    )
    for k in ("global_elo", "global_rd", "gd15_avg", "win_rate_ahead_15", "early_agency_score", "avg_duration_min",
              "first_blood_rate", "first_tower_rate", "first_dragon_rate", "first_herald_rate", "early_stats_source"):
        assert k in js1["team_a"]
    assert js1["team_a"]["elo"] == 1682.0 and js1["team_a"]["global_elo"] == 1682.0 and js1["team_a"]["global_rd"] == 54.0
    assert js1["lane_diff_at_15"]["MID"] == 510.0
    assert _build_jev_cache_key("jev-latest", js1, {}) == _build_jev_cache_key("jev-latest", js2, {})
    assert _build_jev_cache_key("jev-latest", js1, {}) != _build_jev_cache_key("jev-latest", js3, {})
    assert _build_jev_cache_key("jev-latest", js1, {}) != _build_jev_cache_key("jev-latest", js4, {})

    lp1 = build_match_payload_summary(match, ctx1, [])
    lp2 = build_match_payload_summary(match, ctx2, [])
    lp3 = build_match_payload_summary(match, ctx3, [])
    lp4 = build_match_payload_summary(match, ctx4, [])
    assert lp1["elo"]["team_a"] == 1682.0
    assert lp1["early_objective_telemetry"]["team_a"]["global_elo"] == 1682.0
    assert lp1["early_objective_telemetry"]["team_a"]["gd15_avg"] == 1010.0
    assert lp1["lane_diff_at_15"]["TOP"] == 240.0
    assert _build_llm_cache_key("gpt-5", lp1) == _build_llm_cache_key("gpt-5", lp2)
    assert _build_llm_cache_key("gpt-5", lp1) != _build_llm_cache_key("gpt-5", lp3)
    assert _build_llm_cache_key("gpt-5", lp1) != _build_llm_cache_key("gpt-5", lp4)


@pytest.mark.asyncio
async def test_walk_forward_backtest_evaluates_all_nine_objective_markets() -> None:
    games = []
    for i in range(16):
        t1_blue = (i % 2 == 0)
        games.append({
            "game_id": f"g_{i:02d}", "date_utc": f"2026-03-{i + 1:02d}T12:00:00Z", "tournament": "LCK", "tier": 1,
            "blue_team": "T1" if t1_blue else "BRO", "red_team": "BRO" if t1_blue else "T1",
            "winner_side": "blue" if t1_blue else "red",
            "blue_kills": 18 if t1_blue else 8, "red_kills": 7 if t1_blue else 19,
            "duration_min": 28.5 if (i % 3 == 0) else 34.5,
            "first_blood_side": "blue" if t1_blue else "red",
            "first_tower_side": "blue" if t1_blue else "red",
            "first_dragon_side": "blue" if t1_blue else "red",
            "first_baron_side": "blue" if t1_blue else "red",
            "first_herald_side": "blue" if t1_blue else "red",
            "blue_dragons": 4 if t1_blue else 1, "red_dragons": 1 if t1_blue else 4,
            "blue_elemental_drakes": 4 if t1_blue else 1, "red_elemental_drakes": 1 if t1_blue else 3,
            "blue_elders": 0, "red_elders": 1 if (i % 4 == 0) else 0,
            "blue_barons": 1 if t1_blue else 0, "red_barons": 0 if t1_blue else 1,
            "blue_towers": 9 if t1_blue else 3, "red_towers": 3 if t1_blue else 10,
            "blue_inhibitors": 2 if t1_blue else 0, "red_inhibitors": 0 if t1_blue else 2,
            "blue_turret_plates": 6 if t1_blue else 2, "red_turret_plates": 2 if t1_blue else 6,
            "blue_void_grubs": 4 if t1_blue else 1, "red_void_grubs": 1 if t1_blue else 4,
            "gold_diff_at_15_blue": 2200 if t1_blue else -2100,
            "kills_at_10_blue": 3 if t1_blue else 1, "kills_at_10_red": 1 if t1_blue else 3,
            "deaths_at_10_blue": 1 if t1_blue else 3, "deaths_at_10_red": 3 if t1_blue else 1,
            "kills_at_15_blue": 6 if t1_blue else 2, "kills_at_15_red": 2 if t1_blue else 6,
        })
    res = await run_walk_forward_backtest(games=games, max_matches=50)
    for legacy_key in ("sample_matches", "sample_bets", "brier_score", "log_loss", "tier_breakdown", "calibration_bins"):
        assert legacy_key in res
    expected_9 = {
        "first_blood", "first_tower", "first_dragon", "first_baron",
        "total_dragons_ou", "total_towers_ou", "total_inhibitors_ou", "game_duration_ou", "pre_10m_kills_ou",
    }
    obj = res["objective_metrics"]
    assert set(obj.keys()) == expected_9
    for k in expected_9:
        row = obj[k]
        assert row["samples"] == 16
        assert 0.0 <= row["brier_score"] <= 1.0 and row["log_loss"] > 0.0
        assert 0.0 <= row["baseline_brier"] <= 1.0 and row["baseline_log_loss"] > 0.0
        assert isinstance(row["brier_skill_vs_baseline"], float)

    # Expanding prior baseline on first_* markets adapts to skewed blue-side outcomes (P2-12)
    skewed = [{**g, "first_blood_side": "blue"} for g in games]
    res_skewed = await run_walk_forward_backtest(games=skewed, max_matches=50)
    assert res_skewed["objective_metrics"]["first_blood"]["baseline_brier"] < 0.15
