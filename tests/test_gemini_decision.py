"""Unit tests for Google Gemini Decision 2 integration, security, caching, risk gate, and disambiguation."""
from __future__ import annotations

import json
import math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from backend.app.services.diagnostics_service import scrub_sensitive_text
from backend.autobet.locks import check_decision_risk_lock
from backend.autobet.reasons import classify_reason_code
from backend.config import get_config_store
from backend.credentials import JevCredentials, load_jev_credentials
from backend.engine import jev_client as jev_mod
from backend.engine.adapters import coerce_match_input, coerce_quant_context
from backend.engine.ensemble import combine_market_probabilities
from backend.engine.jev_client import JevBatchEvaluation, JevClient
from backend.engine.jev_disambiguation import DisambiguationResult
from backend.engine.jev_questions import _build_jev_questions, select_markets_within_budget
from backend.engine.jev_state import _build_jev_cache_key, _build_jev_state
from backend.engine.pipeline import PredictionEngine
from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats
from backend.engine.usage_tracker import (
    AiUsageEvent,
    clear_usage_sinks,
    estimate_usage_cost,
    register_usage_sink,
)
from backend.providers.lol_stats.aggregator import aggregate_team_stats
from backend.providers.lol_stats.models import EntityResolutionResult, GameRecord
from backend.scheduler import adapters as sched_adapters

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "gemini_decision_sample.json"


def test_security_host_allowlist_and_secret_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Legacy TypeSafe AND data/*.txt API key files must NEVER be loaded
    (tmp_path / "typesafe-api-key.txt").write_text("ts_secret_do_not_load", encoding="utf-8")
    (tmp_path / "gemini-api-key.txt").write_text("AIzaSyFileIgnored12345678901234567890123", encoding="utf-8")
    (tmp_path / "llm-api.txt").write_text("baseUrl=https://x.invalid/v1\napiKey=sk-ignored\n", encoding="utf-8")
    (tmp_path / "llm-api-2.txt").write_text("baseUrl=https://y.invalid/v1\napiKey=sk-ignored-2\n", encoding="utf-8")
    monkeypatch.setenv("TYPESAFE_API_KEY", "ts_env_do_not_load")
    monkeypatch.setenv("JEV_BASE_URL", "https://api.typesafe.ai")
    monkeypatch.setenv("JEV_MODEL", "jev-latest")
    monkeypatch.setenv("GEMINI_API_KEY", " ")

    creds = load_jev_credentials(data_dir=tmp_path, settings=SimpleNamespace(gemini_api_key=""))
    assert creds.api_key == ""
    assert creds.base_url == "https://generativelanguage.googleapis.com"
    assert creds.model == "gemini-decision-2"
    from backend.credentials import load_llm_credentials, load_llm_fallback_credentials
    assert load_llm_credentials(data_dir=tmp_path, settings=SimpleNamespace()).api_key == ""
    assert load_llm_fallback_credentials(data_dir=tmp_path, settings=SimpleNamespace()).api_key == ""

    # Repr must never leak API key
    fake_key = "AIzaSyA1234567890123456789012345678901"
    c2 = JevCredentials(api_key=fake_key)
    assert fake_key not in repr(c2)

    # Config public & persist dicts must never expose GEMINI_API_KEY
    store = get_config_store()
    monkeypatch.setattr(store.settings, "gemini_api_key", fake_key)
    assert "gemini_api_key" not in store.public_config_dict()
    assert fake_key not in json.dumps(store.public_config_dict())
    assert "gemini_api_key" not in store.persist_dict()

    # Diagnostics redactor masks x-goog-api-key header and bare AIza keys
    scrubbed = scrub_sensitive_text(f"Header x-goog-api-key: {fake_key} failed with key {fake_key}")
    assert fake_key not in scrubbed
    assert "x-goog-api-key: ****" in scrubbed
    assert "AIza****" in scrubbed

    # Fail-closed host allowlist rejects non-Google URL when api_key is set
    with pytest.raises(ValueError, match="non-Google host"):
        JevClient(api_key=fake_key, base_url="https://api.typesafe.ai")
    with pytest.raises(ValueError, match="non-Google host"):
        JevClient(api_key=fake_key, base_url="http://generativelanguage.googleapis.com")

    # Unconfigured offline client with empty key does not fail construction
    offline = JevClient(api_key="", base_url="http://127.0.0.1:1")
    assert offline.is_configured is False


def test_pricing_gemini_and_legacy_jev() -> None:
    # Official Gemini Decision 2 list pricing: $0.10/1M input, $0 output (no OpenAI 25% cached discount)
    cost, src = estimate_usage_cost("jev", "gemini-decision-2", 516, 0, cached_input_tokens=200)
    assert src == "estimated"
    assert math.isclose(cost, 516 * 0.10 / 1_000_000, rel_tol=1e-6)

    # Historical TypeSafe Jev pricing preserved for legacy records
    leg_cost, leg_src = estimate_usage_cost("jev", "jev-1.14.0", 10_000, 500)
    assert leg_src == "estimated"
    assert math.isclose(leg_cost, 0.00042, rel_tol=1e-6)


@pytest.mark.asyncio
async def test_fixture_parsing_cache_hits_and_guarded_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    seen_requests: list[dict] = []

    async def fake_post(self, url, *args, **kwargs):
        seen_requests.append({"url": str(url), "headers": dict(kwargs.get("headers") or {}), "json": kwargs.get("json")})
        return httpx.Response(200, json=fixture, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    captured: list[AiUsageEvent] = []

    def _boom_sink(ev: AiUsageEvent) -> None:
        captured.append(ev)
        raise RuntimeError("sink failure must not drop valid evaluation")

    clear_usage_sinks()
    register_usage_sink(_boom_sink)
    try:
        match = coerce_match_input({"match_id": "m_fix", "tournament": "LCK Spring", "bo_format": "BO3", "team_a": "T1", "team_b": "GEN"})
        ctx1 = MatchQuantitativeContext(
            team_a=TeamQuantitativeStats(team_name="T1", sample_games=25, rest_hours=48.1, maps_played_last_72h=2, recent_games=[{"date": "2026-12-10", "opponent": "HLE", "won": True}]),
            team_b=TeamQuantitativeStats(team_name="GEN", sample_games=25, rest_hours=50.0, maps_played_last_72h=2),
            data_reliability=0.85,
        )
        # 5 minutes later: rest_hours drifts slightly within same bucket -> MUST hit cache
        ctx2 = ctx1.model_copy(deep=True)
        ctx2.team_a.rest_hours = 48.2

        markets = [
            {"market_id": "m1", "market_type": "match_winner", "market_category": "main", "eff_reliability": 0.85, "round_label": "Toàn trận", "market_name": "Đội thắng", "labels": ["T1", "GEN"], "devig_probs": [0.47, 0.53], "stat_probs": [0.48, 0.52]},
            {"market_id": "m2", "market_type": "exact_map_score", "market_category": "main", "eff_reliability": 0.85, "round_label": "Toàn trận", "market_name": "Tỉ số chính xác", "labels": ["2-0", "2-1", "1-2", "0-2"], "devig_probs": [0.22, 0.25, 0.27, 0.26], "stat_probs": [0.23, 0.25, 0.26, 0.26]},
        ]
        client = JevClient(api_key="test_key_gemini")
        ev1 = await client.evaluate_match_markets(match, ctx1, markets)
        ev2 = await client.evaluate_match_markets(match, ctx2, markets)

        assert ev1.available is True
        assert ev2.available is True
        assert len(seen_requests) == 1  # Second scan hit cache despite rest_hours drift!
        req = seen_requests[0]
        assert req["url"] == "https://generativelanguage.googleapis.com/v1beta/decisions"
        assert req["headers"]["x-goog-api-key"] == "test_key_gemini"
        assert isinstance(req["json"]["input"], str)
        assert "recent_games" in req["json"]["input"]
        assert "risk_match_volatility" in req["json"]["questions"]
        assert "risk_roster_or_fatigue" not in req["json"]["questions"]
        assert set(req["json"]["questions"]["m_m2"]["criteria"].keys()) == {"o0", "o1", "o2", "o3"}
        # Questions must not embed raw devig/stat numbers
        assert "0.47" not in json.dumps(req["json"]["questions"])

        assert ev1.model_version == "gemini-decision-2"
        assert ev1.reliability_score == pytest.approx(2.2106068 / 3.0, abs=1e-4)
        assert ev1.reliability_confidence == pytest.approx(0.64902, abs=1e-4)
        assert math.isclose(sum(ev1.market_probs["m1"]), 1.0, abs_tol=1e-9)
        assert math.isclose(sum(ev1.market_probs["m2"]), 1.0, abs_tol=1e-9)
        assert ev1.market_confidences["m1"] == pytest.approx(0.5895, abs=1e-4)
        assert len(captured) == 1 and captured[0].input_tokens == 516 and captured[0].output_tokens == 0
    finally:
        clear_usage_sinks()


def test_token_budget_drops_20_cap_and_duplicate_labels_use_index_keys() -> None:
    match = coerce_match_input({"match_id": "m_big", "tournament": "LCK", "bo_format": "BO5", "team_a": "T1", "team_b": "BLG"})
    many_markets = [
        {"market_id": f"mk_{i}", "market_type": "total_kills_ou", "round_label": "R1", "market_name": f"Kills {i}", "labels": ["Over", "Under"], "devig_probs": [0.5, 0.5], "stat_probs": [0.55, 0.45]}
        for i in range(35)
    ]
    selected = select_markets_within_budget(many_markets, base_state_tokens=1500, max_markets=60, max_input_tokens=12_000)
    assert len(selected) == 35  # Exceeds legacy 20-market cap cleanly

    # Duplicate labels in choice market get distinct positional keys o0..o2
    dup_mkt = {"market_id": "dup", "market_type": "most_picked_champion", "round_label": "Toàn trận", "market_name": "Most Picked", "labels": ["Khác", "Khác", "Azir"], "devig_probs": [0.3, 0.3, 0.4], "stat_probs": [0.3, 0.3, 0.4]}
    qs = _build_jev_questions(match, [dup_mkt])
    assert list(qs["m_dup"]["criteria"].keys()) == ["o0", "o1", "o2"]

    # Large choice (>12 options) gated by allow_large_choice; outright always excluded
    big_champ = {"market_id": "c24", "market_type": "most_picked_champion", "round_label": "Toàn trận", "market_name": "Most Picked", "labels": [f"Champ{i}" for i in range(24)], "devig_probs": [1 / 24] * 24, "stat_probs": [1 / 24] * 24}
    outright = {"market_id": "out", "market_type": "outright_winner", "round_label": "Chung cuộc", "market_name": "Winner", "labels": [f"Team{i}" for i in range(16)], "devig_probs": [1 / 16] * 16, "stat_probs": [1 / 16] * 16}
    assert "m_c24" not in _build_jev_questions(match, [big_champ, outright], allow_large_choice=False)
    qs_large = _build_jev_questions(match, [big_champ, outright], allow_large_choice=True)
    assert "m_c24" in qs_large and len(qs_large["m_c24"]["criteria"]) == 24
    assert "m_out" not in qs_large


def test_ensemble_confidence_shadow_mode_and_market_weight_transfer() -> None:
    # Shadow mode (default): jev_confidence does not alter weights
    base = combine_market_probabilities([0.50, 0.50], [0.65, 0.35], [0.68, 0.32], None, 0.80, True)
    shadow = combine_market_probabilities([0.50, 0.50], [0.65, 0.35], [0.68, 0.32], None, 0.80, True, jev_confidence=0.20, apply_jev_confidence_weighting=False)
    assert shadow[0].weights_used == base[0].weights_used

    # Enabled mode: removed w_jev mass shifts strictly to w_mkt, leaving w_stat unchanged
    hi = combine_market_probabilities([0.50, 0.50], [0.65, 0.35], [0.68, 0.32], None, 0.80, True, jev_confidence=1.0, apply_jev_confidence_weighting=True)
    lo = combine_market_probabilities([0.50, 0.50], [0.65, 0.35], [0.68, 0.32], None, 0.80, True, jev_confidence=0.20, apply_jev_confidence_weighting=True)
    assert lo[0].weights_used["jev"] < hi[0].weights_used["jev"]
    assert lo[0].weights_used["market"] > hi[0].weights_used["market"]
    assert math.isclose(lo[0].weights_used["stat"], hi[0].weights_used["stat"], abs_tol=1e-4)


@pytest.mark.asyncio
async def test_two_tier_volatility_risk_gate_and_autobet_lock() -> None:
    raw_match = {
        "match_id": "m_risk", "tournament": "LCK Spring", "bo_format": "BO3", "team_a": "T1", "team_b": "GEN",
        "markets": [{"market_id": "mw", "round_label": "Toàn trận", "market_name": "Đội thắng", "selections": [{"selection_id": "s1", "name": "T1", "decimal_odds": 1.85}, {"selection_id": "s2", "name": "GEN", "decimal_odds": 1.95}]}],
    }
    ctx = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="T1", sample_games=20, elo=1600),
        team_b=TeamQuantitativeStats(team_name="GEN", sample_games=20, elo=1550),
        data_reliability=0.45,
    )

    # Tier 1 (p=0.75, conf=0.75): warns, does NOT push main_rel=0.45 below 0.40, not blocked
    mock_jev = JevClient(api_key="")
    mock_jev.evaluate_match_markets = AsyncMock(return_value=JevBatchEvaluation(  # type: ignore[method-assign]
        available=True, model_version="gemini-decision-2", market_probs={"mw": [0.58, 0.42]},
        market_confidences={"mw": 0.58}, volatility_risk=(0.75, 0.75),
    ))
    eng = PredictionEngine(jev_client=mock_jev, llm_client=None)
    rep1 = await eng.analyze_match_report(raw_match, ctx, use_ai=True)
    assert rep1.data_reliability >= 0.40
    assert rep1.is_low_data_warning is False
    assert rep1.decision_risk is not None and rep1.decision_risk["blocked"] is False
    assert any("biến động ngữ cảnh" in w for w in rep1.warnings)
    assert all("[DECISION_RISK]" not in w for w in rep1.warnings)

    # Tier 2 (p=0.90, conf=0.90): marks decision_risk.blocked=True and Auto-Bet lock rejects
    mock_jev.evaluate_match_markets = AsyncMock(return_value=JevBatchEvaluation(  # type: ignore[method-assign]
        available=True, model_version="gemini-decision-2", market_probs={"mw": [0.58, 0.42]},
        volatility_risk=(0.90, 0.90),
    ))
    rep2 = await eng.analyze_match_report(raw_match, ctx, use_ai=True)
    assert rep2.decision_risk is not None and rep2.decision_risk["blocked"] is True
    fake_match_rec = SimpleNamespace(historical_context_json=json.dumps({"decision_risk": rep2.decision_risk}))
    ok, reason = check_decision_risk_lock(fake_match_rec)
    assert ok is False
    assert classify_reason_code(reason) == "decision_risk"


@pytest.mark.asyncio
async def test_tri_state_disambiguation_and_no_llm_fallback_on_no_match(monkeypatch: pytest.MonkeyPatch) -> None:
    responses: list[dict] = []

    async def fake_post(self, url, *args, **kwargs):
        body = responses.pop(0)
        code = body.pop("_status", 200)
        return httpx.Response(code, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    jev = JevClient(api_key="test_key_disambig")
    llm = SimpleNamespace(is_configured=True, disambiguate_team_name=AsyncMock(return_value="WrongTeam"))
    fake_eng = SimpleNamespace(jev=jev, llm=llm)
    monkeypatch.setattr(sched_adapters, "_try_import", lambda mod: SimpleNamespace(get_engine=lambda: fake_eng))
    disambig_fn = sched_adapters._build_llm_disambiguator()
    assert disambig_fn is not None

    # 1. Confident match -> returns matched, LLM not called
    responses.append({
        "answers": {"matched_team": {"type": "choice", "choice": "o1", "probabilities": {"o0": 0.05, "o1": 0.88, "__NONE__": 0.07}, "confidence": 0.88}},
        "usage": {"total_input_tokens": 90, "total_output_tokens": 0, "total_tokens": 90},
    })
    assert await disambig_fn("GEN", "LCK", ["T1", "Gen.G"]) == "Gen.G"
    llm.disambiguate_team_name.assert_not_awaited()

    # 2. Confident __NONE__ -> returns None and MUST NOT fall through to LLM
    responses.append({
        "answers": {"matched_team": {"type": "choice", "choice": "__NONE__", "probabilities": {"o0": 0.08, "o1": 0.07, "__NONE__": 0.85}, "confidence": 0.85}},
        "usage": {"total_input_tokens": 90, "total_output_tokens": 0, "total_tokens": 90},
    })
    assert await disambig_fn("Unknown Amateur 5", "LCK", ["T1", "Gen.G"]) is None
    llm.disambiguate_team_name.assert_not_awaited()

    # 3. HTTP 500 (Unavailable) -> falls back to LLM and is NOT cached
    responses.append({"_status": 500, "error": "server_error"})
    assert await disambig_fn("KT", "LCK", ["T1", "KT Rolster"]) == "WrongTeam"
    llm.disambiguate_team_name.assert_awaited_once()
    # Subsequent call retries Decision API (proving Unavailable wasn't cached)
    responses.append({
        "answers": {"matched_team": {"type": "choice", "choice": "o1", "probabilities": {"o0": 0.05, "o1": 0.90, "__NONE__": 0.05}, "confidence": 0.90}},
        "usage": {"total_input_tokens": 90, "total_output_tokens": 0, "total_tokens": 90},
    })
    assert await disambig_fn("KT", "LCK", ["T1", "KT Rolster"]) == "KT Rolster"


def test_recent_games_compact_flows_from_aggregator_to_decision_state() -> None:
    res = EntityResolutionResult(raw_name="T1", canonical_name="T1", confidence=0.95, method="exact_alias")
    games = [
        GameRecord(
            game_id=f"g{i}", source="oracles_elixir", tournament="LCK Spring", date_utc=f"2026-12-{1 + i:02d}T10:00:00Z",
            patch="16.18", blue_team="GEN" if i % 2 else "T1", red_team="T1" if i % 2 else "GEN",
            winner_side="red" if i % 2 else "blue", blue_kills=10, red_kills=18, duration_min=29.5,
            gold_diff_at_15_blue=-1500 if i % 2 else 1200, blue_picks=["Azir", "Vi"], red_picks=["Ahri", "Lee Sin"],
        )
        for i in range(15)
    ]
    agg = aggregate_team_stats(res, games, [])
    assert len(agg.recent_games) == 12
    # On red side (i%2==1), gold_diff_at_15_blue=-1500 flips to +1500 for T1
    red_games = [g for g in agg.recent_games if g.side == "red"]
    assert red_games and red_games[0].gd15 == 1500

    match = coerce_match_input({"match_id": "m_rg", "tournament": "LCK Spring", "bo_format": "BO3", "team_a": "T1", "team_b": "GEN"})
    ctx = coerce_quant_context({"team_a": agg.model_dump(), "team_b": agg.model_dump()}, match)
    assert len(ctx.team_a.recent_games) == 12
    state = _build_jev_state(match, ctx, [])
    assert len(state["team_a"]["recent_games"]) == 12

    # Cache key busts when recent_games upgrades from bare W/L to full OE telemetry (gd15/picks)
    ctx_basic = ctx.model_copy(deep=True)
    ctx_basic.team_a.recent_games = [{"date": "2026-12-15", "opponent": "GEN", "side": "blue", "won": True, "kills_for": 10, "kills_against": 18}]
    ctx_rich = ctx.model_copy(deep=True)
    ctx_rich.team_a.recent_games = [{"date": "2026-12-15", "opponent": "GEN", "side": "blue", "won": True, "kills_for": 10, "kills_against": 18, "gd15": 1200, "picks": ["Azir", "Vi"]}]
    assert _build_jev_cache_key("gemini-decision-2", _build_jev_state(match, ctx_basic, []), {}) != _build_jev_cache_key("gemini-decision-2", _build_jev_state(match, ctx_rich, []), {})


@pytest.mark.asyncio
async def test_outright_intentional_skip_keeps_decision_provider_healthy(monkeypatch: pytest.MonkeyPatch) -> None:
    # Outright match with no eligible Decision markets must stay healthy, not flip to degraded
    fake_cred = JevCredentials(api_key="test_key_gemini")
    monkeypatch.setattr(sched_adapters, "load_jev_credentials", lambda **_kw: fake_cred)
    outright_match = {
        "match_id": "m_out", "tournament": "Worlds", "bo_format": "OUTRIGHT", "is_outright": True,
        "team_a": "Worlds", "team_b": "",
        "markets": [{"market_id": "mk_out", "round_label": "Chung cuộc", "market_name": "Đội vô địch", "raw_market_type": "outright_winner", "selections": [
            {"selection_id": f"s{i}", "name": f"Team{i}", "decimal_odds": 4.0 + i} for i in range(6)
        ]}],
    }
    eng = PredictionEngine(jev_client=JevClient(api_key="test_key_gemini"), llm_client=None)
    monkeypatch.setattr(sched_adapters, "_try_import", lambda mod: SimpleNamespace(evaluate_match=eng.analyze_match_report))
    _, extra, health = await sched_adapters.run_engine_predictions(outright_match, None, 206.0, 0.25, 50.0)
    assert extra["decision_available"] is None
    assert health["jev"].status == "healthy"
