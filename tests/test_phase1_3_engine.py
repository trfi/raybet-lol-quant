"""Phase 2-3 unit tests for AI cache/throttling, team disambiguation, role shares, roster continuity, Kelly/correlation, and replay backtest."""
from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.engine import jev_client as jev_mod
from backend.engine import llm_client as llm_mod
from backend.engine.adapters import coerce_match_input, coerce_quant_context
from backend.engine.backtest import run_real_odds_replay_backtest
from backend.engine.count_models import build_map_kill_distribution, max_player_stat_over_prob
from backend.engine.ensemble import combine_market_probabilities
from backend.engine.jev_client import JevBatchEvaluation, JevClient, _build_jev_cache_key, _build_jev_state
from backend.engine.kelly import (
    apply_correlation_haircut,
    apply_portfolio_kelly_scaling,
    classify_correlation_group,
    evaluate_bet_sizing,
)
from backend.engine.llm_client import LlmBatchEvaluation, LlmClient, _build_llm_cache_key
from backend.engine.pipeline import PredictionEngine
from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats
from backend.providers.lol_stats.aggregator import aggregate_team_stats, build_match_historical_context
from backend.providers.lol_stats.models import EntityResolutionResult, GameRecord, PlayerGameStat


def test_quantized_cache_keys_and_bounded_lru_eviction() -> None:
    match = coerce_match_input({
        "match_id": "m_q1", "tournament": "LCK", "bo_format": "BO3", "team_a": "T1", "team_b": "GEN",
        "markets": [{"market_id": "mk1", "round_label": "R1", "market_name": "Đội thắng", "selections": [{"selection_id": "s1", "name": "T1", "decimal_odds": 1.75}, {"selection_id": "s2", "name": "GEN", "decimal_odds": 2.05}]}],
    })
    ctx = MatchQuantitativeContext(team_a=TeamQuantitativeStats(team_name="T1", sample_games=20), team_b=TeamQuantitativeStats(team_name="GEN", sample_games=20), data_reliability=0.80)
    qs = {"m_mk1": {"type": "noul", "instructions": "test"}}

    s1 = _build_jev_state(match, ctx, [{"market_id": "mk1", "round_label": "R1", "market_name": "Đội thắng", "labels": ["T1", "GEN"], "devig_probs": [0.541, 0.459], "stat_probs": [0.602, 0.398]}])
    s2 = _build_jev_state(match, ctx, [{"market_id": "mk1", "round_label": "R1", "market_name": "Đội thắng", "labels": ["T1", "GEN"], "devig_probs": [0.544, 0.456], "stat_probs": [0.604, 0.396]}])
    s3 = _build_jev_state(match, ctx, [{"market_id": "mk1", "round_label": "R1", "market_name": "Đội thắng", "labels": ["T1", "GEN"], "devig_probs": [0.620, 0.380], "stat_probs": [0.604, 0.396]}])

    # Tiny wiggles within 0.02 bucket produce identical cache keys; large shift busts cache
    assert _build_jev_cache_key("jev-latest", s1, qs) == _build_jev_cache_key("jev-latest", s2, qs)
    assert _build_jev_cache_key("jev-latest", s1, qs) != _build_jev_cache_key("jev-latest", s3, qs)
    # Exact unquantized values preserved in outbound payload state
    assert s1["markets"][0]["devig_p"][0] == 0.541

    # LLM cache key quantization (0.05 odds, 0.02 prob)
    k1 = _build_llm_cache_key("gpt-6.2-sol", {"data_reliability": 0.801, "candidates": [{"selection_id": "s1", "odds": 1.74, "devig_prob": 0.541, "pre_ensemble_prob": 0.661}]})
    k2 = _build_llm_cache_key("gpt-6.2-sol", {"data_reliability": 0.804, "candidates": [{"selection_id": "s1", "odds": 1.76, "devig_prob": 0.544, "pre_ensemble_prob": 0.664}]})
    assert k1 == k2

    # Bounded LRU eviction <= 512 entries
    jev_mod._CACHE.clear()
    for i in range(jev_mod._CACHE_MAXSIZE + 25):
        jev_mod._cache_set(f"k_{i}", JevBatchEvaluation(available=True))
    assert len(jev_mod._CACHE) == jev_mod._CACHE_MAXSIZE
    assert "k_0" not in jev_mod._CACHE
    assert f"k_{jev_mod._CACHE_MAXSIZE + 24}" in jev_mod._CACHE
    jev_mod._CACHE.clear()


@pytest.mark.asyncio
async def test_jev_healthcheck_throttling_and_llm_skip_on_showmatch(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def fake_post(self, url, *args, **kwargs):
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "answers": {"ok": {"type": "noul", "noul": 0.99, "confidence": 0.99}},
                "usage": {"total_input_tokens": 100, "total_output_tokens": 0, "total_tokens": 100},
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    jev_mod._LAST_SUCCESS_AT = 0.0
    client = JevClient(api_key="test_key_only", base_url="https://mock.decision.local", allow_custom_host=True)

    h1 = await client.check_health(force_ping=False)
    assert h1.status == "healthy"
    assert calls == 1

    # Second non-forced check within 30 mins reuses cached healthy status without hitting HTTP
    h2 = await client.check_health(force_ping=False)
    assert h2.status == "healthy"
    assert "cached" in h2.message
    assert calls == 1

    # Forced ping bypasses throttle
    h3 = await client.check_health(force_ping=True)
    assert h3.status == "healthy"
    assert calls == 2

    # Pipeline skips LLM on low-reliability showmatch (rel < 0.25)
    mock_jev = JevClient(api_key="", base_url="http://127.0.0.1:1")
    mock_llm = LlmClient(api_key="fake_key", base_url="https://mock.llm.local")
    mock_llm.evaluate_match_context = AsyncMock(return_value=LlmBatchEvaluation(available=True))  # type: ignore[method-assign]

    eng = PredictionEngine(jev_client=mock_jev, llm_client=mock_llm)
    raw_match = {
        "match_id": "m_show", "tournament": "Caster Showmatch Cup", "bo_format": "BO3",
        "team_a": "OIG", "team_b": "WEG",
        "markets": [{"market_id": "m1", "round_label": "Toàn trận", "market_name": "Đội thắng", "selections": [{"selection_id": "s1", "name": "OIG", "decimal_odds": 2.0}, {"selection_id": "s2", "name": "WEG", "decimal_odds": 1.8}]}],
    }
    rep = await eng.analyze_match_report(raw_match, {"team_a": {"games_played": 0}, "team_b": {"games_played": 0}}, use_ai=True)
    assert rep.data_reliability < 0.25
    assert rep.llm_attempted is False
    assert rep.llm_skipped_reason == "low_reliability"
    mock_llm.evaluate_match_context.assert_not_awaited()
    assert all(s.reasoning_vi for m in rep.markets for s in m.selections)


@pytest.mark.asyncio
async def test_llm_disambiguate_team_name_with_lru_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def fake_post(self, url, *args, **kwargs):
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "model": "gpt-6.2-sol",
                "choices": [{"message": {"content": '{"matched": "WE Gold"}'}}],
                "usage": {"prompt_tokens": 80, "completion_tokens": 12, "total_tokens": 92},
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    llm_mod._DISAMBIG_CACHE.clear()
    client = LlmClient(base_url="https://mock.llm.local/v1", api_key="fake_key", model="gpt-6.2-sol")

    r1 = await client.disambiguate_team_name("WEG", "LCC 2026", ["WE Gold", "Team WE"])
    r2 = await client.disambiguate_team_name("WEG", "LCC 2026", ["WE Gold", "Team WE"])
    assert r1 == "WE Gold"
    assert r2 == "WE Gold"
    assert calls == 1
    llm_mod._DISAMBIG_CACHE.clear()


def test_role_shares_patch_shift_and_roster_continuity_warning() -> None:
    now = datetime(2026, 12, 9, 0, 0, tzinfo=timezone.utc)
    res_a = EntityResolutionResult(raw_name="Alpha", canonical_name="Alpha", confidence=0.95, method="exact_alias")
    res_b = EntityResolutionResult(raw_name="Beta", canonical_name="Beta", confidence=0.95, method="exact_alias")

    # Team Alpha has hyper-carry BOT + major roster change (3 new starters in latest game -> continuity = 0.40 < 0.70)
    games_a = [
        GameRecord(game_id="G1", source="oe", tournament="LCK", date_utc="2026-12-08 12:00:00", patch="26.23", blue_team="Alpha", red_team="Gamma", winner_side="blue", blue_kills=20, red_kills=10, duration_min=30.0),
        GameRecord(game_id="G2", source="oe", tournament="LCK", date_utc="2026-12-02 12:00:00", patch="26.22", blue_team="Alpha", red_team="Delta", winner_side="red", blue_kills=10, red_kills=20, duration_min=31.0),
        GameRecord(game_id="G3", source="oe", tournament="LCK", date_utc="2026-11-28 12:00:00", patch="26.22", blue_team="Alpha", red_team="Omega", winner_side="red", blue_kills=12, red_kills=18, duration_min=32.0),
    ]
    players_a = [
        # G1: new roster (TopNew, JglNew, MidNew, BotCarry, SupCore)
        PlayerGameStat(game_id="G1", player_name="TopNew", team="Alpha", role="TOP", side="blue", kills=2, deaths=2),
        PlayerGameStat(game_id="G1", player_name="JglNew", team="Alpha", role="JUNGLE", side="blue", kills=2, deaths=2),
        PlayerGameStat(game_id="G1", player_name="MidNew", team="Alpha", role="MID", side="blue", kills=3, deaths=2),
        PlayerGameStat(game_id="G1", player_name="BotCarry", team="Alpha", role="BOT", side="blue", kills=12, deaths=1),
        PlayerGameStat(game_id="G1", player_name="SupCore", team="Alpha", role="SUPPORT", side="blue", kills=1, deaths=3),
        # G2: old roster (TopOld, JglOld, MidOld, BotCarry, SupCore)
        PlayerGameStat(game_id="G2", player_name="TopOld", team="Alpha", role="TOP", side="blue", kills=1, deaths=4),
        PlayerGameStat(game_id="G2", player_name="JglOld", team="Alpha", role="JUNGLE", side="blue", kills=1, deaths=4),
        PlayerGameStat(game_id="G2", player_name="MidOld", team="Alpha", role="MID", side="blue", kills=2, deaths=4),
        PlayerGameStat(game_id="G2", player_name="BotCarry", team="Alpha", role="BOT", side="blue", kills=6, deaths=2),
        PlayerGameStat(game_id="G2", player_name="SupCore", team="Alpha", role="SUPPORT", side="blue", kills=0, deaths=6),
        # G3: old roster
        PlayerGameStat(game_id="G3", player_name="TopOld", team="Alpha", role="TOP", side="blue", kills=1, deaths=3),
        PlayerGameStat(game_id="G3", player_name="JglOld", team="Alpha", role="JUNGLE", side="blue", kills=2, deaths=4),
        PlayerGameStat(game_id="G3", player_name="MidOld", team="Alpha", role="MID", side="blue", kills=2, deaths=3),
        PlayerGameStat(game_id="G3", player_name="BotCarry", team="Alpha", role="BOT", side="blue", kills=7, deaths=2),
        PlayerGameStat(game_id="G3", player_name="SupCore", team="Alpha", role="SUPPORT", side="blue", kills=0, deaths=6),
    ]

    agg_a = aggregate_team_stats(res_a, games_a, players_a, now=now)
    assert agg_a.patch_version == "26.23"
    assert agg_a.patch_games_count == 1
    assert agg_a.roster_continuity == pytest.approx(0.4, abs=0.01)
    assert len(agg_a.role_kill_shares) == 5
    assert math.isclose(sum(agg_a.role_kill_shares), 1.0, abs_tol=1e-3)
    assert agg_a.role_kill_shares[3] > 0.27  # Hyper-carry BOT share pulled above prior 0.25

    ctx_hist = build_match_historical_context(
        match_id="m_rc", tournament="LCK", bo_format="BO3",
        res_a=res_a, res_b=res_b, games_a=games_a, games_b=games_a,
        players_a=players_a, players_b=[], gol_a=None, gol_b=None, sources_used=["oe"],
    )
    assert any("biến động lớn" in w for w in ctx_hist.warnings)

    # Role-specific kill shares change max_player_stat_over_prob compared to balanced shares
    balanced = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="A", avg_kills_for=15.0, avg_kills_against=12.0, role_kill_shares=[0.20, 0.20, 0.20, 0.20, 0.20]),
        team_b=TeamQuantitativeStats(team_name="B", avg_kills_for=15.0, avg_kills_against=12.0, role_kill_shares=[0.20, 0.20, 0.20, 0.20, 0.20]),
    )
    concentrated = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="A", avg_kills_for=15.0, avg_kills_against=12.0, role_kill_shares=[0.08, 0.08, 0.14, 0.65, 0.05]),
        team_b=TeamQuantitativeStats(team_name="B", avg_kills_for=15.0, avg_kills_against=12.0, role_kill_shares=[0.08, 0.08, 0.14, 0.65, 0.05]),
    )
    kd_bal = build_map_kill_distribution(balanced, 0.5)
    kd_con = build_map_kill_distribution(concentrated, 0.5)
    assert max_player_stat_over_prob(concentrated, kd_con, 7.5, stat="kills") > max_player_stat_over_prob(balanced, kd_bal, 7.5, stat="kills")


def test_kelly_integer_alignment_correlation_groups_and_haircut() -> None:
    # When hard_cap_k (250 * 0.12 = 30K) < min_stake_k (34K), safely returns SKIP
    skipped_cap = evaluate_bet_sizing(
        win_prob=0.72, implied_prob_devig=0.55, decimal_odds=1.80,
        confidence=0.85, data_reliability=0.85, bankroll_k=250.0, max_stake_k=60.0, min_stake_k=34.0,
    )
    assert skipped_cap.tier == "SKIP"
    assert skipped_cap.recommended_stake_k == 0.0

    # Integer stake alignment when hard_cap_k (400 * 0.12 = 48K) >= min_stake_k (34K)
    dec = evaluate_bet_sizing(
        win_prob=0.72, implied_prob_devig=0.55, decimal_odds=1.80,
        confidence=0.85, data_reliability=0.85, bankroll_k=400.0, max_stake_k=60.0, min_stake_k=34.0,
    )
    assert dec.tier == "S"
    assert dec.recommended_stake_k == float(int(dec.recommended_stake_k))
    assert 34.0 <= dec.recommended_stake_k <= 48.0

    # Small Tier S stake below min_stake_k clamps up to ceil(min_stake_k) when <= hard_cap_k
    clamped_s = evaluate_bet_sizing(
        win_prob=0.66, implied_prob_devig=0.60, decimal_odds=1.60,
        confidence=0.80, data_reliability=0.80, bankroll_k=350.0, max_stake_k=50.0, min_stake_k=33.2,
    )
    assert clamped_s.tier == "S"
    assert clamped_s.recommended_stake_k == 34.0

    # Correlation groups: same-team side bets cluster together; props stay independent!
    g_mw = classify_correlation_group("match_winner", "Toàn trận", "T1", "T1", "GEN")
    g_mh = classify_correlation_group("map_handicap", "Toàn trận", "T1 -1.5", "T1", "GEN")
    g_es = classify_correlation_group("exact_map_score", "Toàn trận", "T1 2-0 GEN", "T1", "GEN")
    g_b = classify_correlation_group("match_winner", "Toàn trận", "GEN", "T1", "GEN")
    g_tk = classify_correlation_group("total_kills_ou", "R1", "<27.5", "T1", "GEN")
    g_p10 = classify_correlation_group("pre_10m_kills_ou", "R1", "<3.5", "T1", "GEN")
    g_sup = classify_correlation_group("support_total_kills_ou", "R1", "<1.5", "T1", "GEN")

    assert g_mw == g_mh == g_es == "side:A"
    assert g_b == "side:B"
    assert len({g_mw, g_tk, g_p10, g_sup}) == 4

    # Option 1 haircut: never blocks (never returns 0 when base > 0), floors to int >= min_stake_k
    assert apply_correlation_haircut(80.0, 0, enabled=True, factor=0.7, min_stake_k=34.0) == 80.0
    assert apply_correlation_haircut(80.0, 1, enabled=True, factor=0.7, min_stake_k=34.0) == 56.0
    assert apply_correlation_haircut(80.0, 3, enabled=True, factor=0.7, min_stake_k=34.0) == 34.0
    assert apply_correlation_haircut(80.0, 2, enabled=False, factor=0.7, min_stake_k=34.0) == 80.0

    # Portfolio Kelly scaling
    scaled = apply_portfolio_kelly_scaling([60.0, 60.0, 60.0], bankroll_k=200.0, max_concurrent_exposure_pct=0.45)
    assert sum(scaled) <= 90.0
    assert all(x == float(int(x)) for x in scaled)


def test_ensemble_calibration_overrides_and_replay_backtest() -> None:
    base = combine_market_probabilities([0.55, 0.45], [0.70, 0.30], [0.68, 0.32], None, 0.85)
    cooler = combine_market_probabilities([0.55, 0.45], [0.70, 0.30], [0.68, 0.32], None, 0.85, temperature=1.5)
    assert abs(cooler[0].win_prob - 0.5) < abs(base[0].win_prob - 0.5)

    mkt_heavy = combine_market_probabilities(
        [0.55, 0.45], [0.70, 0.30], [0.68, 0.32], None, 0.85,
        weights_override={"w_mkt": 0.90, "w_stat": 0.05, "w_jev": 0.05, "w_llm": 0.0},
    )
    assert mkt_heavy[0].win_prob < base[0].win_prob

    # Replay backtest with < 15 samples -> graceful summary (ready=False)
    small = run_real_odds_replay_backtest([
        {"match_id": "m1", "status": "won", "win_prob": 0.68, "decimal_odds": 1.75, "stake_k": 40.0, "tier": "S", "implied_prob_devig": 0.54, "closing_devig_prob": 0.58},
    ])
    assert small["mode"] == "replay"
    assert small["sample_bets"] == 1
    assert small["avg_clv_pct"] == pytest.approx(4.0, abs=0.01)
    assert small["suggested_calibration"]["ready"] is False

    # Replay backtest with >= 15 samples -> scipy calibration + weights sum to 1.0
    rows = []
    for i in range(20):
        won = 1 if i % 4 != 0 else 0
        rows.append({
            "match_id": f"m_{i}", "won": won, "win_prob": 0.72 if won else 0.62,
            "decimal_odds": 1.72, "stake_k": 34.0, "tier": "S" if i % 2 == 0 else "A",
            "implied_prob_devig": 0.56, "closing_devig_prob": 0.59,
            "stat_prob": 0.74 if won else 0.58, "jev_prob": 0.70 if won else 0.60, "llm_prob": 0.68,
        })
    rep = run_real_odds_replay_backtest(rows, initial_bankroll_k=206.0)
    assert rep["mode"] == "replay"
    assert rep["sample_bets"] == 20
    assert rep["overall_hit_rate"] == pytest.approx(0.75, abs=0.01)
    assert rep["avg_clv_pct"] == pytest.approx(3.0, abs=0.01)
    cal = rep["suggested_calibration"]
    assert cal["ready"] is True
    assert 0.5 <= cal["temperature"] <= 2.5
    assert math.isclose(sum(cal["weights"].values()), 1.0, abs_tol=1e-3)
