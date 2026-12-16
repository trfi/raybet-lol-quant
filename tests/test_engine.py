"""Comprehensive unit and live-API tests for the Hybrid Quant + Gemini Decision 2 + LLM LoL prediction engine."""
from __future__ import annotations

import math
import pytest

from backend.config import get_settings
from backend.engine import (
    AiUsageEvent,
    JevClient,
    LlmClient,
    MatchQuantitativeContext,
    PredictionEngine,
    TeamQuantitativeStats,
    devig_market,
    devig_multiplicative,
    devig_power,
    devig_shin,
    estimate_usage_cost,
    evaluate_bet_sizing,
    evaluate_match,
    list_available_llm_models,
    project_series,
    register_usage_sink,
    run_walk_forward_backtest,
    unregister_usage_sink,
)


def _sample_raybet_oig_weg_match() -> dict:
    """Realistic Raybet Bo3 payload mirroring the 4 screenshots (OIG vs WEG)."""
    return {
        "match_id": "901283",
        "tournament": "LOL Caster and Host Championship",
        "bo_format": "BO3",
        "team_a": "OIG",
        "team_b": "WEG",
        "markets": [
            {
                "market_id": "m_win",
                "round_label": "Toàn trận",
                "market_name": "Đội thắng",
                "selections": [
                    {"selection_id": "s_oig", "name": "OIG", "decimal_odds": 2.12},
                    {"selection_id": "s_weg", "name": "WEG", "decimal_odds": 1.69},
                ],
            },
            {
                "market_id": "m_exact",
                "round_label": "Toàn trận",
                "market_name": "Tỷ số bản đồ chính xác",
                "selections": [
                    {"selection_id": "s_20", "name": "OIG 2-0 WEG", "decimal_odds": 3.50},
                    {"selection_id": "s_02", "name": "OIG 0-2 WEG", "decimal_odds": 3.10},
                    {"selection_id": "s_21", "name": "OIG 2-1 WEG", "decimal_odds": 3.40},
                    {"selection_id": "s_12", "name": "OIG 1-2 WEG", "decimal_odds": 3.30},
                ],
            },
            {
                "market_id": "m_hcap",
                "round_label": "Toàn trận",
                "market_name": "Điểm chấp bản đồ",
                "selections": [
                    {"selection_id": "s_a_p15", "name": "OIG +1.5", "decimal_odds": 1.35},
                    {"selection_id": "s_b_m15", "name": "WEG -1.5", "decimal_odds": 3.10},
                ],
            },
            {
                "market_id": "m_tot_maps",
                "round_label": "Toàn trận",
                "market_name": "Tổng số bản đồ lớn nhỏ",
                "selections": [
                    {"selection_id": "s_ov25", "name": ">2.5", "decimal_odds": 1.94},
                    {"selection_id": "s_un25", "name": "<2.5", "decimal_odds": 1.83},
                ],
            },
            {
                "market_id": "r1_win",
                "round_label": "R1",
                "market_name": "Đội thắng",
                "selections": [
                    {"selection_id": "r1_oig", "name": "OIG", "decimal_odds": 1.94},
                    {"selection_id": "r1_weg", "name": "WEG", "decimal_odds": 1.83},
                ],
            },
            {
                "market_id": "r1_khcap",
                "round_label": "R1",
                "market_name": "Điểm chấp số mạng giết địch",
                "selections": [
                    {"selection_id": "r1_kp35", "name": "OIG +3.5", "decimal_odds": 1.80},
                    {"selection_id": "r1_km35", "name": "WEG -3.5", "decimal_odds": 1.97},
                ],
            },
            {
                "market_id": "r1_r5_hcap",
                "round_label": "R1",
                "market_name": "Điểm chấp số mạng giết khi đội đầu tiên giết được 5 mạng",
                "selections": [
                    {"selection_id": "r1_r5a", "name": "OIG -1.5", "decimal_odds": 2.11},
                    {"selection_id": "r1_r5b", "name": "WEG +1.5", "decimal_odds": 1.70},
                ],
            },
            {
                "market_id": "r1_r5_tot",
                "round_label": "R1",
                "market_name": "Tổng số mạng giết lớn nhỏ khi đội đầu tiên giết được 5 mạng",
                "selections": [
                    {"selection_id": "r1_r5ov", "name": ">2.5", "decimal_odds": 2.11},
                    {"selection_id": "r1_r5un", "name": "<2.5", "decimal_odds": 1.70},
                ],
            },
            {
                "market_id": "r1_r10_maxp",
                "round_label": "R1",
                "market_name": "Khi đội đầu tiên giết 10 mạng thì chỉ số giết địch của cá nhân cao nhất",
                "selections": [
                    {"selection_id": "r1_r10p_ov", "name": ">4.5", "decimal_odds": 2.14},
                    {"selection_id": "r1_r10p_un", "name": "<4.5", "decimal_odds": 1.68},
                ],
            },
            {
                "market_id": "r1_tkills",
                "round_label": "R1",
                "market_name": "Giết địch tổng số",
                "selections": [
                    {"selection_id": "r1_tk_ov", "name": ">27.5", "decimal_odds": 2.09},
                    {"selection_id": "r1_tk_un", "name": "<27.5", "decimal_odds": 1.71},
                ],
            },
            {
                "market_id": "r1_pre10",
                "round_label": "R1",
                "market_name": "Giết địch tổng số trước phút 10:00",
                "selections": [
                    {"selection_id": "r1_p10_ov", "name": ">3.5", "decimal_odds": 2.12},
                    {"selection_id": "r1_p10_un", "name": "<3.5", "decimal_odds": 1.69},
                ],
            },
            {
                "market_id": "r1_oig_tk",
                "round_label": "R1",
                "market_name": "OIG Giết địch tổng số",
                "selections": [
                    {"selection_id": "r1_oig_ov", "name": ">13.5", "decimal_odds": 1.83},
                    {"selection_id": "r1_oig_un", "name": "<13.5", "decimal_odds": 1.94},
                ],
            },
            {
                "market_id": "r1_max_pk",
                "round_label": "R1",
                "market_name": "Cá nhân giết địch tổng số nhiều nhất",
                "selections": [
                    {"selection_id": "r1_mpk_ov", "name": ">8.5", "decimal_odds": 1.80},
                    {"selection_id": "r1_mpk_un", "name": "<8.5", "decimal_odds": 1.97},
                ],
            },
            {
                "market_id": "r1_sup_k",
                "round_label": "R1",
                "market_name": "Vị trí hỗ trợ giết địch tổng số",
                "selections": [
                    {"selection_id": "r1_sup_ov", "name": ">1.5", "decimal_odds": 3.80},
                    {"selection_id": "r1_sup_un", "name": "<1.5", "decimal_odds": 1.25},
                ],
            },
            {
                "market_id": "r1_max_pd",
                "round_label": "R1",
                "market_name": "Chỉ số chết cá nhân cao nhất",
                "selections": [
                    {"selection_id": "r1_mpd_ov", "name": ">6.5", "decimal_odds": 2.28},
                    {"selection_id": "r1_mpd_un", "name": "<6.5", "decimal_odds": 1.60},
                ],
            },
            {
                "market_id": "r1_surv",
                "round_label": "R1",
                "market_name": "Tổng số tướng còn sống khi phá hủy nhà chính",
                "selections": [
                    {"selection_id": "r1_sv_ov", "name": ">5.5", "decimal_odds": 1.87},
                    {"selection_id": "r1_sv_un", "name": "<5.5", "decimal_odds": 1.87},
                ],
            },
            {
                "market_id": "r1_oddeven",
                "round_label": "R1",
                "market_name": "Giết địch tổng số chẵn lẻ",
                "selections": [
                    {"selection_id": "r1_odd", "name": "odd", "decimal_odds": 1.90},
                    {"selection_id": "r1_even", "name": "even", "decimal_odds": 1.90},
                ],
            },
        ],
    }


def test_devig_2way_and_4way_sum_to_one() -> None:
    two_way = [2.12, 1.69]
    for fn in (devig_shin, devig_power, devig_multiplicative):
        res = fn(two_way)
        assert math.isclose(sum(res.true_probs), 1.0, abs_tol=1e-11)
        assert res.overround > 0.06
    # Shin and Power apply favorite-longshot bias (longshot 2.12 shrinks slightly more than multiplicative)
    assert devig_shin(two_way).true_probs[0] < devig_multiplicative(two_way).true_probs[0]
    assert devig_power(two_way).true_probs[0] < devig_multiplicative(two_way).true_probs[0]

    four_way = [3.50, 3.10, 3.40, 3.30]
    res4 = devig_market(four_way, method="shin")
    assert math.isclose(sum(res4.true_probs), 1.0, abs_tol=1e-11)
    assert res4.shin_z > 0.0


def test_bo3_and_bo5_series_identities() -> None:
    ctx = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="T1", elo=1640, glicko_rd=65, sample_games=35, recent_win_rate=0.68, blue_side_win_rate=0.72, red_side_win_rate=0.61),
        team_b=TeamQuantitativeStats(team_name="KT", elo=1530, glicko_rd=70, sample_games=32, recent_win_rate=0.52, blue_side_win_rate=0.56, red_side_win_rate=0.47),
        data_reliability=0.88,
    )
    bo3 = project_series(ctx, bo_format=3)
    assert math.isclose(sum(bo3.exact_scores.values()), 1.0, abs_tol=1e-12)
    assert math.isclose(bo3.exact_scores["2-0"] + bo3.exact_scores["2-1"], bo3.match_win_prob_a, abs_tol=1e-12)
    assert math.isclose(bo3.exact_scores["2-1"] + bo3.exact_scores["1-2"], bo3.total_maps_over_prob(2.5), abs_tol=1e-12)
    assert math.isclose(bo3.exact_scores["2-0"], bo3.handicap_prob("A", -1.5), abs_tol=1e-12)
    assert math.isclose(1.0 - bo3.exact_scores["0-2"], bo3.handicap_prob("A", 1.5), abs_tol=1e-12)

    bo5 = project_series(ctx, bo_format=5)
    assert math.isclose(sum(bo5.exact_scores.values()), 1.0, abs_tol=1e-12)
    assert math.isclose(bo5.exact_scores["3-0"] + bo5.exact_scores["3-1"] + bo5.exact_scores["3-2"], bo5.match_win_prob_a, abs_tol=1e-12)
    assert math.isclose(bo5.exact_scores["3-2"] + bo5.exact_scores["2-3"], bo5.total_maps_over_prob(4.5), abs_tol=1e-12)


@pytest.mark.asyncio
async def test_showmatch_shrinkage_and_odd_even_skip() -> None:
    match = _sample_raybet_oig_weg_match()
    # Zero historical pro games -> showmatch / thin-data shrinkage
    thin_ctx = {
        "team_a": {"team_name": "OIG", "games_played": 0},
        "team_b": {"team_name": "WEG", "games_played": 0},
    }
    report = await evaluate_match(match, thin_ctx, use_ai=False)
    assert report.is_low_data_warning is True
    assert report.data_reliability <= 0.15
    assert len(report.top_signals) == 0

    by_id = {m.market_id: m for m in report.markets}
    # Verify Odd/Even is explicitly skipped as unmodelable noise
    oe = by_id["r1_oddeven"]
    assert oe.is_modelable is False
    for sel in oe.selections:
        assert sel.stat_prob is None
        assert sel.tier == "SKIP"
        assert sel.kelly_stake_k == 0.0

    # Verify Race-to-5 trailing kills (>2.5 / <2.5) does not produce 99.5% false positive
    r5_tot = by_id["r1_r5_tot"]
    assert 0.20 < (r5_tot.selections[0].stat_prob or 0.0) < 0.80


@pytest.mark.asyncio
async def test_pro_match_post_ensemble_coherence_and_positive_ev_signal() -> None:
    match = _sample_raybet_oig_weg_match()
    match["tournament"] = "LCK Spring Regular Season"
    pro_ctx = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(
            team_name="OIG", elo=1515, glicko_rd=65, sample_games=30, recent_win_rate=0.46,
            avg_kills_for=9.8, avg_kills_against=11.4, avg_total_kills=21.2, pre_10m_kills_avg=2.4,
            support_avg_kills=0.6,
        ),
        team_b=TeamQuantitativeStats(
            team_name="WEG", elo=1625, glicko_rd=62, sample_games=32, recent_win_rate=0.72,
            avg_kills_for=12.6, avg_kills_against=9.2, avg_total_kills=21.8, pre_10m_kills_avg=2.5,
            support_avg_kills=0.7,
        ),
        data_reliability=0.86,
    )
    report = await evaluate_match(match, pro_ctx, bankroll_k=206.0, kelly_fraction=0.25, max_stake_k=40.0, use_ai=False)
    by_id = {m.market_id: m for m in report.markets}

    p_win_a = by_id["m_win"].selections[0].win_prob
    exact_map = {s.selection_name_vi: s.win_prob for s in by_id["m_exact"].selections}
    p_20 = exact_map["OIG 2-0 WEG"]
    p_02 = exact_map["OIG 0-2 WEG"]
    p_21 = exact_map["OIG 2-1 WEG"]
    p_12 = exact_map["OIG 1-2 WEG"]
    p_ov25 = by_id["m_tot_maps"].selections[0].win_prob
    p_a_p15 = by_id["m_hcap"].selections[0].win_prob
    p_b_m15 = by_id["m_hcap"].selections[1].win_prob

    # Post-ensemble coherence audit across Match Win, Exact Map Score, Handicap, and Total Maps
    assert math.isclose(p_20 + p_21 + p_12 + p_02, 1.0, abs_tol=1e-5)
    assert math.isclose(p_20 + p_21, p_win_a, abs_tol=1e-5)
    assert math.isclose(p_21 + p_12, p_ov25, abs_tol=1e-5)
    assert math.isclose(1.0 - p_02, p_a_p15, abs_tol=1e-5)
    assert math.isclose(p_02, p_b_m15, abs_tol=1e-5)

    # Low-bloodiness pro stats (~21.5 kills/map) should flag Under 27.5 Kills @ 1.71 as a high-winrate signal
    under_27_5 = by_id["r1_tkills"].selections[1]
    assert under_27_5.win_prob > 0.65
    assert under_27_5.ev_pct > 5.0
    assert under_27_5.tier in {"S", "A"}
    assert 0.0 < under_27_5.kelly_stake_k <= 24.72


def test_kelly_caps_and_negative_ev_rejection() -> None:
    neg = evaluate_bet_sizing(win_prob=0.51, implied_prob_devig=0.526, decimal_odds=1.85, confidence=0.8, data_reliability=0.85, bankroll_k=206.0)
    assert neg.tier == "SKIP"
    assert neg.recommended_stake_k == 0.0

    capped = evaluate_bet_sizing(
        win_prob=0.85, implied_prob_devig=0.55, decimal_odds=2.10, confidence=0.92,
        data_reliability=0.92, bankroll_k=206.0, kelly_fraction=0.25, max_stake_k=50.0, max_bankroll_pct=0.10,
    )
    assert capped.tier == "S"
    assert capped.recommended_stake_k <= 20.6


@pytest.mark.live
@pytest.mark.asyncio
async def test_graceful_degradation_and_live_ai_health() -> None:
    # Offline / bad keys must degrade cleanly without raising or leaking keys
    offline_engine = PredictionEngine(
        jev_client=JevClient(api_key="", base_url="http://127.0.0.1:1"),
        llm_client=LlmClient(api_key="", base_url="http://127.0.0.1:1"),
    )
    rep = await offline_engine.analyze_match_report(_sample_raybet_oig_weg_match(), None, use_ai=True)
    assert len(rep.markets) == 17
    assert all(s.reasoning_vi for m in rep.markets for s in m.selections)

    # Live connectivity probe against configured Gemini Decision 2 & LLM endpoints
    live_engine = PredictionEngine()
    health = await live_engine.check_health()
    assert health["jev"].status == "healthy"
    assert health["llm"].status == "healthy"

    # Live end-to-end batched match evaluation through real Gemini Decision 2 + LLM
    pro_match = _sample_raybet_oig_weg_match()
    pro_match["tournament"] = "LCK Cup"
    pro_match["markets"] = pro_match["markets"][:6]
    pro_ctx = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="OIG", elo=1510, glicko_rd=65, sample_games=28, recent_win_rate=0.45, avg_total_kills=22.0),
        team_b=TeamQuantitativeStats(team_name="WEG", elo=1615, glicko_rd=62, sample_games=30, recent_win_rate=0.70, avg_total_kills=22.4),
        data_reliability=0.84,
    )
    live_rep = await live_engine.analyze_match_report(pro_match, pro_ctx, use_ai=True)
    assert any(s.jev_prob is not None for m in live_rep.markets for s in m.selections)
    assert any(s.llm_prob is not None for m in live_rep.markets for s in m.selections)


@pytest.mark.asyncio
async def test_walk_forward_backtest() -> None:
    synthetic_games = []
    for i in range(60):
        alpha_blue = (i % 2 == 0)
        synthetic_games.append({
            "game_id": f"g_{i:03d}",
            "date_utc": f"2026-10-{(i // 3) + 1:02d}T12:00:00Z",
            "tournament": "LCK Cup",
            "tier": 1,
            "blue_team": "Alpha" if alpha_blue else "Beta",
            "red_team": "Beta" if alpha_blue else "Alpha",
            "winner_side": "blue" if alpha_blue else ("red" if i % 5 != 0 else "blue"),
            "blue_kills": 16 if alpha_blue else 9,
            "red_kills": 8 if alpha_blue else 15,
            "kills_at_10_blue": 2,
            "kills_at_10_red": 1,
        })
    bt = await run_walk_forward_backtest(games=synthetic_games, max_matches=60)
    assert bt["sample_matches"] == 60
    assert 0.0 < bt["brier_score"] < 0.30
    assert bt["log_loss"] > 0.0
    assert len(bt["tier_breakdown"]) == 3
    assert len(bt["calibration_bins"]) == 5


@pytest.mark.live
@pytest.mark.asyncio
async def test_dynamic_llm_model_and_live_usage_tracking() -> None:
    # Pricing estimator checks (Jev $0.042/1M input + $0 output; LLM cached discount)
    jev_cost, jev_src = estimate_usage_cost("jev", "jev-1.14.0", 10_000, 500)
    assert jev_src == "estimated"
    assert math.isclose(jev_cost, 0.00042, rel_tol=1e-6)

    llm_cost, llm_src = estimate_usage_cost("llm", "gpt-6.2-astra", 2_000, 500, cached_input_tokens=1_000)
    assert llm_src == "estimated"
    assert llm_cost > 0.0

    # Live model catalog listing
    models = await list_available_llm_models(force_refresh=True)
    assert len(models) >= 2
    ids = {m["id"] for m in models}
    assert "gpt-6.2-astra" in ids
    assert "gpt-6.2-sol" in ids
    assert all("input_price_per_1m_usd" in m and "output_price_per_1m_usd" in m for m in models)

    # Dynamic runtime model selection + live usage event capture across Jev & LLM
    captured: list[AiUsageEvent] = []
    register_usage_sink(captured.append)
    cfg = get_settings()
    prev_model = cfg.llm_model
    try:
        cfg.llm_model = "gpt-6.2-sol"
        client = LlmClient()
        assert client.model == "gpt-6.2-sol"
        await client.check_health()
        assert client.model == "gpt-6.2-sol"  # check_health must never clobber runtime setting

        pro_match = _sample_raybet_oig_weg_match()
        pro_match["match_id"] = "999001"
        pro_match["tournament"] = "LCK Spring Playoffs"
        pro_match["markets"] = pro_match["markets"][:3]
        pro_ctx = MatchQuantitativeContext(
            team_a=TeamQuantitativeStats(team_name="OIG", elo=1505, glicko_rd=65, sample_games=26, recent_win_rate=0.44, avg_total_kills=21.9),
            team_b=TeamQuantitativeStats(team_name="WEG", elo=1620, glicko_rd=61, sample_games=29, recent_win_rate=0.71, avg_total_kills=22.1),
            data_reliability=0.85,
        )
        engine = PredictionEngine(llm_client=client)
        await engine.analyze_match_report(pro_match, pro_ctx, use_ai=True)

        jev_events = [e for e in captured if e.provider == "jev" and e.match_id == "999001"]
        llm_events = [e for e in captured if e.provider == "llm" and e.match_id == "999001"]
        assert len(jev_events) == 1
        assert jev_events[0].input_tokens > 0
        assert jev_events[0].question_count >= 2
        assert jev_events[0].cost_usd > 0.0

        assert len(llm_events) == 1
        assert "gpt-6.2-sol" in llm_events[0].model
        assert llm_events[0].input_tokens > 0
        assert llm_events[0].output_tokens > 0
        assert llm_events[0].total_tokens >= llm_events[0].input_tokens + llm_events[0].output_tokens
        assert llm_events[0].cost_usd > 0.0
    finally:
        cfg.llm_model = prev_model
        unregister_usage_sink(captured.append)
