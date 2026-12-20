"""Unit tests for tournament meta priors, split reliability, objectives, champions, outrights, and Kelly guards."""
from __future__ import annotations

import math
import pytest

from backend.engine import PredictionEngine, classify_market, coerce_match_input, coerce_quant_context, evaluate_bet_sizing, project_series
from backend.engine.count_models import build_map_kill_distribution, support_total_kills_over_prob
from backend.engine.jev_client import JevClient, _build_jev_state
from backend.engine.kelly import classify_correlation_group, classify_signal_tier
from backend.engine.llm_client import LlmClient
from backend.engine.llm_prompts import build_match_payload_summary
from backend.engine.meta_reliability import compute_meta_maturity
from backend.engine.objective_models import (
    dragon_soul_prob, expected_map_duration_min, first_baron_prob_a, first_dragon_prob_a,
    total_barons_over_prob, total_dragons_over_prob, total_inhibitors_over_prob, total_towers_over_prob, tower_handicap_prob,
)
from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats
from backend.engine.series_models import compute_neutral_map_prob
from backend.engine.stats_models import build_match_stat_bundle


def _offline_engine() -> PredictionEngine:
    return PredictionEngine(jev_client=JevClient(api_key=""), llm_client=LlmClient(api_key="", fallback_api_key=""))


def test_outright_coercion_and_full_team_meta_fields() -> None:
    m_out = coerce_match_input({"match_id": "out_1", "tournament": "Worlds 2026", "bo_format": "OUTRIGHT", "team_a": "Worlds 2026", "team_b": "Outright"})
    m_zero = coerce_match_input({"match_id": "out_2", "bo_type": 0, "team_a": "LCK", "team_b": "Chung cuộc"})
    assert m_out.is_outright and m_out.bo_format == 0 and m_zero.is_outright and m_zero.bo_format == 0

    raw_ctx = {
        "data_reliability": 0.90,
        "tournament_meta": {"patch_version": "16.18", "stage": "early_swiss_group", "is_fearless_draft": True, "games_played": 0, "effective_stage_games": 0.0},
        "champion_meta": {"sample_games": 20, "unique_champions_picked": 74, "top_picks": [{"champion": "K'Sante", "posterior_pick_prob": 0.52}]},
        "team_a": {
            "team_name": "T1", "sample_games": 45, "glicko_rd": 65.0, "patch_version": "16.16", "patch_games_count": 0,
            "region_code": "LCK", "region_elo_offset": 85.0, "champion_pool_depth": 0.88, "support_kill_aggression": 1.35,
            "early_agency_score": 0.76, "avg_dragons_for": 2.6, "first_dragon_rate": 0.62, "avg_barons_for": 0.85,
            "first_baron_rate": 0.64, "avg_towers_for": 7.4, "rest_hours": 22.0, "maps_played_last_72h": 5,
            "is_marquee_brand": True, "top_champions": ["Azir", "K'Sante"],
        },
        "team_b": {"team_name": "G2", "sample_games": 40, "glicko_rd": 68.0, "patch_games_count": 0, "region_code": "LEC", "region_elo_offset": 20.0},
    }
    bo1_match = coerce_match_input({"match_id": "m1", "tournament": "Worlds 2026", "bo_format": "BO1", "team_a": "T1", "team_b": "G2"})
    ctx = coerce_quant_context(raw_ctx, bo1_match)
    assert ctx.tournament_patch == "16.18" and ctx.tournament_stage == "early_swiss_group"
    assert ctx.meta_maturity == pytest.approx(0.42, abs=1e-4) and ctx.prop_reliability == pytest.approx(round(0.90 * 0.42, 4), abs=1e-4)
    assert ctx.team_a.glicko_rd > 65.0 and ctx.team_a.region_elo_offset == 85.0
    for tok in ("16.18", "Độ chín meta thấp", "Lịch đấu dày", "Bo1"):
        assert any(tok in w for w in ctx.warnings)


def test_hierarchical_priors_convergence_from_day1_to_knockouts() -> None:
    assert compute_meta_maturity(0, 0, 0) == 0.42 and compute_meta_maturity(60, 14, 15) == 1.0
    match = coerce_match_input({"match_id": "qf1", "tournament": "Worlds", "bo_format": "BO5", "team_a": "BLG", "team_b": "GEN"})
    ctx = coerce_quant_context({
        "data_reliability": 0.92,
        "tournament_meta": {
            "patch_version": "16.18", "stage": "knockout_playoffs", "is_fearless_draft": True, "games_played": 64, "effective_stage_games": 52.0,
            "avg_total_kills": 32.4, "blue_side_wr": 0.56, "avg_duration_min": 34.5, "avg_total_dragons": 4.9, "avg_total_barons": 1.6, "avg_total_towers": 13.8,
        },
        "team_a": {"team_name": "BLG", "sample_games": 40, "patch_games_count": 14},
        "team_b": {"team_name": "GEN", "sample_games": 42, "patch_games_count": 15},
    }, match)
    assert ctx.meta_maturity == 1.0 and ctx.prop_reliability == pytest.approx(0.92)
    assert ctx.league_avg_total_kills > 30.0 and ctx.league_avg_duration_min > 33.0 and ctx.league_avg_dragons > 4.6 and ctx.league_avg_towers > 13.2


def test_cross_region_elo_fatigue_and_fearless_draft_r3_r5() -> None:
    base_a = TeamQuantitativeStats(team_name="LCK1", elo=1600, glicko_rd=65, sample_games=30, region_code="LCK", region_elo_offset=85.0, champion_pool_depth=0.90)
    base_b = TeamQuantitativeStats(team_name="LEC1", elo=1600, glicko_rd=65, sample_games=30, region_code="LEC", region_elo_offset=20.0, champion_pool_depth=0.35)
    ctx_reg = MatchQuantitativeContext(team_a=base_a, team_b=base_b, data_reliability=0.88, is_fearless_draft=True)
    p_fresh = compute_neutral_map_prob(ctx_reg)
    assert p_fresh > 0.54
    ctx_tired = ctx_reg.model_copy(update={"team_a": base_a.model_copy(update={"rest_hours": 18.0, "maps_played_last_72h": 6})})
    assert compute_neutral_map_prob(ctx_tired) < p_fresh

    bo5_std, bo5_fl = project_series(ctx_reg.model_copy(update={"is_fearless_draft": False}), bo_format=5), project_series(ctx_reg, bo_format=5)
    assert bo5_fl.map_win_probs_a[3] > bo5_std.map_win_probs_a[3] and (bo5_fl.map_win_probs_a[5] - bo5_std.map_win_probs_a[5]) > (bo5_fl.map_win_probs_a[3] - bo5_std.map_win_probs_a[3])
    assert math.isclose(sum(bo5_fl.exact_scores.values()), 1.0, abs_tol=1e-12)

    bundle = build_match_stat_bundle(coerce_match_input({"match_id": "fl5", "bo_format": "BO5", "team_a": "LCK1", "team_b": "LEC1"}), ctx_reg)
    assert bundle.map_kills[5].mean_total_kills > bundle.map_kills[4].mean_total_kills > bundle.map_kills[1].mean_total_kills
    kd = build_map_kill_distribution(ctx_reg, 0.5)
    ctx_agg_sup = ctx_reg.model_copy(update={"team_a": base_a.model_copy(update={"support_kill_aggression": 1.55}), "team_b": base_b.model_copy(update={"support_kill_aggression": 1.45})})
    assert support_total_kills_over_prob(ctx_agg_sup, kd, 1.5) > support_total_kills_over_prob(ctx_reg, kd, 1.5)


def test_duration_coupled_objectives_and_early_agency_steering() -> None:
    fast_ctx = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="FastA", sample_games=30, avg_game_duration_min=26.5, early_agency_score=0.90, first_dragon_rate=0.68, first_baron_rate=0.65),
        team_b=TeamQuantitativeStats(team_name="PassiveB", sample_games=30, avg_game_duration_min=34.5, early_agency_score=0.20, first_dragon_rate=0.38, first_baron_rate=0.40),
        league_avg_duration_min=30.5,
    )
    assert expected_map_duration_min(fast_ctx, 0.5) < 30.0 and first_dragon_prob_a(fast_ctx, 0.62) > 0.58 and first_baron_prob_a(fast_ctx, 0.65) > 0.58

    short_stomp = fast_ctx.model_copy(update={"league_avg_duration_min": 27.5, "team_b": fast_ctx.team_b.model_copy(update={"avg_game_duration_min": 27.5})})
    long_close = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="SlowA", sample_games=30, avg_game_duration_min=36.0, avg_dragons_for=2.5, avg_barons_for=0.85, avg_towers_for=7.0),
        team_b=TeamQuantitativeStats(team_name="SlowB", sample_games=30, avg_game_duration_min=36.0, avg_dragons_for=2.5, avg_barons_for=0.85, avg_towers_for=7.0),
        league_avg_duration_min=35.0,
    )
    assert total_dragons_over_prob(long_close, 0.50, 4.5) > total_dragons_over_prob(short_stomp, 0.85, 4.5)
    assert dragon_soul_prob(long_close, 0.50, "yes") > dragon_soul_prob(short_stomp, 0.85, "yes")
    assert math.isclose(dragon_soul_prob(long_close, 0.55, "yes") + dragon_soul_prob(long_close, 0.55, "no"), 1.0, abs_tol=1e-9)
    assert dragon_soul_prob(long_close, 0.65, "A") > dragon_soul_prob(long_close, 0.65, "B")
    assert total_barons_over_prob(long_close, 0.50, 1.5) > total_barons_over_prob(short_stomp, 0.85, 1.5)
    assert total_towers_over_prob(long_close, 0.50, 12.5) > total_towers_over_prob(short_stomp, 0.85, 12.5)
    assert total_inhibitors_over_prob(long_close, 0.50, 1.5) > total_inhibitors_over_prob(short_stomp, 0.85, 1.5) and tower_handicap_prob(long_close, 0.72, "A", -2.5) > tower_handicap_prob(long_close, 0.28, "A", -2.5)


@pytest.mark.asyncio
async def test_champion_pick_vs_ban_outright_skip_and_split_reliability() -> None:
    for name, rlbl, expected in [
        ("Giết rồng nguyên tố đầu tiên", "R1", "first_dragon"), ("Tổng số rồng nguyên tố bị giết", "R1", "total_dragons_ou"),
        ("Nhận được Long hồn", "R1", "dragon_soul"), ("Giết Baron Nashor đầu tiên", "R1", "first_baron"),
        ("Giết Baron Nashor tổng số", "R1", "total_barons_ou"), ("Điểm chấp phá hủy trụ", "R1", "tower_handicap"),
        ("Tổng số trụ bị phá hủy", "R1", "total_towers_ou"), ("Tổng số nhà lính bị phá hủy", "R1", "total_inhibitors_ou"),
        ("Tướng được chọn nhiều nhất", "Chung cuộc", "most_picked_champion"), ("Tướng bị cấm nhiều nhất", "Chung cuộc", "most_banned_champion"),
        ("Tổng số lần tướng được chọn", "Chung cuộc", "champion_pick_ou"), ("Tổng số lần tướng bị cấm", "Chung cuộc", "champion_ban_ou"),
        ("Tổng số tướng độc nhất được chọn", "Chung cuộc", "unique_champions_ou"), ("Đội thắng", "Chung cuộc", "outright_winner"),
    ]:
        assert classify_market(name, rlbl, "T1", "GEN").market_type == expected

    engine = _offline_engine()
    champ_ctx = {
        "data_reliability": 0.90,
        "tournament_meta": {"patch_version": "16.18", "stage": "early_swiss_group", "games_played": 4, "effective_stage_games": 4.0, "expected_total_games": 60},
        "champion_meta": {
            "sample_games": 20, "unique_champions_picked": 78,
            "top_picks": [
                {"champion": "K'Sante", "picks": 12, "bans": 2, "posterior_pick_prob": 0.56, "posterior_ban_prob": 0.10},
                {"champion": "Skarner", "picks": 1, "bans": 18, "posterior_pick_prob": 0.06, "posterior_ban_prob": 0.88},
            ],
            "top_bans": [{"champion": "Skarner", "picks": 1, "bans": 18, "posterior_pick_prob": 0.06, "posterior_ban_prob": 0.88}],
        },
        "team_a": {"team_name": "T1", "sample_games": 35, "elo": 1660, "patch_games_count": 1, "top_champions": ["K'Sante"]},
        "team_b": {"team_name": "BLG", "sample_games": 35, "elo": 1650, "patch_games_count": 1},
    }
    rep = await engine.analyze_match_report({
        "match_id": "m_meta", "tournament": "Worlds 2026", "bo_format": "BO3", "team_a": "T1", "team_b": "BLG",
        "markets": [
            {"market_id": "mw", "round_label": "Toàn trận", "market_name": "Đội thắng", "selections": [{"selection_id": "a", "name": "T1", "decimal_odds": 1.90}, {"selection_id": "b", "name": "BLG", "decimal_odds": 1.90}]},
            {"market_id": "mp", "round_label": "Toàn trận", "market_name": "Tướng được chọn nhiều nhất", "selections": [{"selection_id": "p1", "name": "K'Sante", "decimal_odds": 2.10}, {"selection_id": "p2", "name": "Skarner", "decimal_odds": 1.75}]},
            {"market_id": "mb", "round_label": "Toàn trận", "market_name": "Tướng bị cấm nhiều nhất", "selections": [{"selection_id": "b1", "name": "K'Sante", "decimal_odds": 2.10}, {"selection_id": "b2", "name": "Skarner", "decimal_odds": 1.75}]},
            {"market_id": "cp", "round_label": "Toàn trận", "market_name": "K'Sante Tổng số lần tướng được chọn", "selections": [{"selection_id": "cpo", "name": ">0.5", "decimal_odds": 1.85}, {"selection_id": "cpu", "name": "<0.5", "decimal_odds": 1.95}]},
        ],
    }, champ_ctx, use_ai=False)
    by_id = {m.market_id: m for m in rep.markets}
    assert by_id["mw"].selections[0].data_reliability == pytest.approx(0.90) and by_id["mp"].selections[0].data_reliability == pytest.approx(rep.prop_reliability or 0.0)
    assert (rep.prop_reliability or 1.0) < 0.60 and by_id["cp"].selections[0].stat_prob is not None
    assert (by_id["mp"].selections[0].stat_prob or 0.0) > (by_id["mp"].selections[1].stat_prob or 1.0) and (by_id["mb"].selections[1].stat_prob or 0.0) > (by_id["mb"].selections[0].stat_prob or 1.0)

    out_thin = await engine.analyze_match_report({
        "match_id": "out_0", "tournament": "Worlds 2026", "bo_format": "OUTRIGHT", "team_a": "Worlds 2026", "team_b": "Chung cuộc",
        "markets": [{"market_id": "ow0", "round_label": "Chung cuộc", "market_name": "Đội vô địch giải đấu", "selections": [{"selection_id": "o1", "name": "T1", "decimal_odds": 3.20}, {"selection_id": "o2", "name": "GEN", "decimal_odds": 2.80}]}],
    }, {"tournament_meta": {"games_played": 0, "effective_stage_games": 0.0}}, use_ai=False)
    assert out_thin.bo_format == "OUTRIGHT" and out_thin.data_reliability <= 0.12

    out_mature = await engine.analyze_match_report({
        "match_id": "out_w", "tournament": "Worlds 2026", "bo_format": "OUTRIGHT", "team_a": "Worlds 2026", "team_b": "Chung cuộc",
        "markets": [
            {"market_id": "ow", "round_label": "Chung cuộc", "market_name": "Đội vô địch giải đấu", "selections": [{"selection_id": "o1", "name": "T1", "decimal_odds": 3.20}, {"selection_id": "o2", "name": "GEN", "decimal_odds": 2.80}]},
            {"market_id": "omp", "round_label": "Chung cuộc", "market_name": "Tướng được chọn nhiều nhất", "selections": [{"selection_id": "k1", "name": "K'Sante", "decimal_odds": 2.20}, {"selection_id": "k2", "name": "Skarner", "decimal_odds": 1.70}]},
        ],
    }, {"tournament_meta": {"patch_version": "16.18", "games_played": 45, "effective_stage_games": 45.0}, "champion_meta": champ_ctx["champion_meta"]}, use_ai=False)
    out_by_id = {m.market_id: m for m in out_mature.markets}
    assert out_mature.data_reliability > 0.65 and (out_mature.prop_reliability or 0.0) > 0.65
    assert all(s.stat_prob is None and s.tier == "SKIP" and s.kelly_stake_k == 0.0 for s in out_by_id["ow"].selections)
    assert out_by_id["omp"].selections[0].tier in {"S", "A"} and out_by_id["omp"].selections[0].kelly_stake_k > 0.0


def test_dynamic_vig_hurdle_bo1_chalk_guard_correlation_and_ai_payloads() -> None:
    assert classify_signal_tier(win_prob=0.62, ev_pct=2.8, edge_pct=2.0, confidence=0.70, data_reliability=0.80, overround_pct=5.5) == "A"
    assert classify_signal_tier(win_prob=0.62, ev_pct=2.8, edge_pct=2.0, confidence=0.70, data_reliability=0.80, overround_pct=12.0) == "SKIP"

    bo3_fav = evaluate_bet_sizing(win_prob=0.82, implied_prob_devig=0.73, decimal_odds=1.32, confidence=0.85, data_reliability=0.90, bankroll_k=500.0, max_stake_k=100.0, bo_format=3, market_type="match_winner")
    bo1_fav = evaluate_bet_sizing(win_prob=0.82, implied_prob_devig=0.73, decimal_odds=1.32, confidence=0.85, data_reliability=0.90, bankroll_k=500.0, max_stake_k=100.0, bo_format=1, market_type="match_winner")
    assert bo3_fav.tier == "S" and bo1_fav.tier == "A"
    assert bo1_fav.recommended_stake_k < bo3_fav.recommended_stake_k

    assert classify_correlation_group("game_duration_ou", "R1", ">31.5") == "tempo_long:R1" and classify_correlation_group("total_dragons_ou", "R1", "Tài 4.5") == "tempo_long:R1"
    assert classify_correlation_group("dragon_soul", "R1", "Có") == "tempo_long:R1" and classify_correlation_group("dragon_soul", "R1", "Không") == "tempo_short:R1"
    assert classify_correlation_group("total_barons_ou", "R1", "<1.5") == "tempo_short:R1" and classify_correlation_group("tower_handicap", "R1", "T1 -2.5", "T1", "GEN") == "side:A"

    m = coerce_match_input({"match_id": "ai1", "tournament": "Worlds", "bo_format": "BO5", "team_a": "T1", "team_b": "GEN"})
    c = coerce_quant_context({
        "data_reliability": 0.88, "prop_reliability": 0.54,
        "tournament_meta": {"patch_version": "16.18", "stage": "knockout_playoffs", "is_fearless_draft": True},
        "champion_meta": {"top_picks": [{"champion": "Azir"}, {"champion": "K'Sante"}]},
        "team_a": {"team_name": "T1", "sample_games": 30, "champion_pool_depth": 0.86, "rest_hours": 48.0},
        "team_b": {"team_name": "GEN", "sample_games": 30, "champion_pool_depth": 0.82, "rest_hours": 72.0},
    }, m)
    js = _build_jev_state(m, c, [])
    lp = build_match_payload_summary(m, c, [])
    for blob in (js, lp):
        assert blob["tournament_patch"] == "16.18" and blob["is_fearless_draft"] is True
        assert blob["prop_reliability"] == 0.54 and "Azir" in blob["top_meta_champions"]


def test_jev_overshoot_calibration_and_anchored_questions() -> None:
    from backend.engine.jev_state import _build_jev_questions, calibrate_jev_market_probs

    # Inside [devig_p, stat_p] -> untouched
    in_range = calibrate_jev_market_probs([0.68, 0.32], [0.557, 0.443], [0.758, 0.242], eff_reliability=0.91)
    assert in_range[0] == pytest.approx(0.68, abs=1e-4) and math.isclose(sum(in_range), 1.0, abs_tol=1e-9)

    # Wild overshoot past both devig_p (58.6%) and stat_p (73.3%) on thin prop (rel=0.50) -> tightly damped
    damped_prop = calibrate_jev_market_probs([0.85, 0.15], [0.586, 0.414], [0.733, 0.267], eff_reliability=0.50)
    assert 0.733 < damped_prop[0] < 0.750 and math.isclose(sum(damped_prop), 1.0, abs_tol=1e-9)

    # Wild overshoot on main winner (devig=55.7%, stat=75.8%, raw=82.0%, rel=0.91) -> damped below 78%
    damped_main = calibrate_jev_market_probs([0.82, 0.18], [0.557, 0.443], [0.758, 0.242], eff_reliability=0.91)
    assert 0.758 < damped_main[0] < 0.782 and math.isclose(sum(damped_main), 1.0, abs_tol=1e-9)

    # Multi-way (choice) market normalization + damping
    damped_4 = calibrate_jev_market_probs([0.60, 0.15, 0.15, 0.10], [0.25, 0.25, 0.25, 0.25], [0.35, 0.25, 0.22, 0.18], eff_reliability=0.80)
    assert math.isclose(sum(damped_4), 1.0, abs_tol=1e-9) and damped_4[0] < 0.42

    m = coerce_match_input({"match_id": "ai2", "tournament": "PRM", "bo_format": "BO5", "team_a": "DKB", "team_b": "Bandits"})
    qs = _build_jev_questions(m, [{"market_id": "w1", "round_label": "Toàn trận", "market_name": "Đội thắng", "labels": ["DKB", "Bandits"]}])
    assert "devig_p" in qs["m_w1"]["instructions"] and "stat_p" in qs["m_w1"]["instructions"]


@pytest.mark.asyncio
async def test_outright_winner_stat_prob_with_alias_resolution() -> None:
    engine = _offline_engine()
    rep = await engine.analyze_match_report(
        {
            "match_id": "38489053",
            "tournament": "LEC Winter",
            "bo_format": "OUTRIGHT",
            "team_a": "LEC Winter",
            "team_b": "Chung cuộc",
            "markets": [
                {
                    "market_id": "mkt_outright_18283",
                    "round_label": "Chung cuộc",
                    "market_name": "Đội thắng",
                    "raw_market_type": "outright_winner",
                    "selections": [
                        {"selection_id": "1", "name": "KC", "decimal_odds": 3.0},
                        {"selection_id": "2", "name": "G2", "decimal_odds": 5.5},
                        {"selection_id": "3", "name": "MKOI", "decimal_odds": 5.0},
                        {"selection_id": "4", "name": "FNC", "decimal_odds": 7.0},
                        {"selection_id": "5", "name": "NAVI", "decimal_odds": 7.0},
                    ],
                }
            ],
        },
        {
            "tournament_meta": {
                "games_played": 0,
                "effective_stage_games": 0.0,
                "team_elo_ratings": {
                    "Karmine Corp": 1620.0,
                    "G2 Esports": 1650.0,
                    "Movistar KOI": 1590.0,
                    "Fnatic": 1560.0,
                    "Natus Vincere": 1480.0,
                },
            }
        },
        use_ai=False,
    )
    sels = {s.selection_name_vi: s.stat_prob for s in rep.markets[0].selections}
    assert all(p is not None and 0.0 < p < 1.0 for p in sels.values())
    assert sum(p for p in sels.values() if p is not None) == pytest.approx(1.0, abs=1e-6)
    assert (sels["G2"] or 0.0) > (sels["KC"] or 0.0) > (sels["MKOI"] or 0.0) > (sels["FNC"] or 0.0) > (sels["NAVI"] or 0.0)
