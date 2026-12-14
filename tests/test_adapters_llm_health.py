"""Unit tests for scheduler adapters & PreMatchPipeline LLM health status tracking."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.config import get_config_store
from backend.db.engine import close_db, init_db
from backend.engine import JevClient, LlmBatchEvaluation, LlmClient, PredictionEngine
from backend.engine.llm_prompts import LlmMarketNote
from backend.engine.schemas import MatchQuantitativeContext, TeamQuantitativeStats
from backend.scheduler import adapters as sched_adapters
from backend.scheduler.events import get_event_bus
from backend.scheduler.pipeline import PreMatchPipeline


def _cred(configured: bool, model: str = "gpt-6.2-sol") -> SimpleNamespace:
    return SimpleNamespace(is_configured=configured, model=model, base_url="https://mock.llm.local/v1", api_key="k" if configured else "")


def _match_payload(match_id: str, odds_a: float = 1.90, odds_b: float = 1.90) -> dict:
    return {
        "match_id": match_id,
        "tournament": "LCK Spring",
        "bo_format": "BO3",
        "team_a": "TeamA",
        "team_b": "TeamB",
        "markets": [
            {
                "market_id": f"mk_{match_id}",
                "round_label": "Toàn trận",
                "market_name": "Đội thắng",
                "selections": [
                    {"selection_id": f"s_a_{match_id}", "name": "TeamA", "decimal_odds": odds_a},
                    {"selection_id": f"s_b_{match_id}", "name": "TeamB", "decimal_odds": odds_b},
                ],
            }
        ],
    }


@pytest.mark.asyncio
async def test_run_engine_predictions_distinguishes_intentional_llm_skip_vs_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sched_adapters, "load_jev_credentials", lambda **_kw: _cred(False, "jev-latest"))
    monkeypatch.setattr(sched_adapters, "load_llm_credentials", lambda **_kw: _cred(True, "gpt-6.2-sol"))
    monkeypatch.setattr(sched_adapters, "load_llm_fallback_credentials", lambda **_kw: _cred(False, ""))

    mock_llm = LlmClient(api_key="fake_key", base_url="https://mock.llm.local/v1", fallback_api_key="")
    mock_llm.evaluate_match_context = AsyncMock(return_value=LlmBatchEvaluation(available=False, error="llm_request_failed"))  # type: ignore[method-assign]
    engine = PredictionEngine(jev_client=JevClient(api_key="", base_url="http://127.0.0.1:1"), llm_client=mock_llm)

    import backend.engine as eng_mod

    monkeypatch.setattr(eng_mod, "evaluate_match", engine.analyze_match_report)

    # 1. Low-reliability showmatch (< 0.25): LLM intentionally skipped -> stays healthy
    show_ctx = {"is_showmatch": True, "data_reliability": 0.131, "team_a": {"team_name": "WEG", "games_played": 0}, "team_b": {"team_name": "OIG", "games_played": 0}}
    _, extra_skip, health_skip = await sched_adapters.run_engine_predictions(
        _match_payload("38484878"), show_ctx, bankroll_k=200.0, kelly_fraction=0.25, max_stake_k=50.0
    )
    assert extra_skip["llm_attempted"] is False
    assert extra_skip["llm_skipped_reason"] == "low_reliability"
    assert health_skip["llm"].status == "healthy"
    assert "bỏ qua" in health_skip["llm"].message.lower()
    mock_llm.evaluate_match_context.assert_not_awaited()

    # 2. High-reliability match with NO actionable EV candidate: intentionally skipped -> stays healthy
    pro_ctx_no_edge = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="TeamA", elo=1500.0, glicko_rd=65.0, sample_games=30, recent_win_rate=0.50),
        team_b=TeamQuantitativeStats(team_name="TeamB", elo=1500.0, glicko_rd=65.0, sample_games=30, recent_win_rate=0.50),
        data_reliability=0.88,
    )
    _, extra_no_cand, health_no_cand = await sched_adapters.run_engine_predictions(
        _match_payload("m_even", odds_a=1.88, odds_b=1.88), pro_ctx_no_edge, bankroll_k=200.0, kelly_fraction=0.25, max_stake_k=50.0
    )
    assert extra_no_cand["llm_attempted"] is False
    assert extra_no_cand["llm_skipped_reason"] == "no_actionable_candidate"
    assert health_no_cand["llm"].status == "healthy"
    mock_llm.evaluate_match_context.assert_not_awaited()

    # 3. Actionable candidate where LLM IS attempted and fails -> status="degraded"
    pro_ctx_edge = MatchQuantitativeContext(
        team_a=TeamQuantitativeStats(team_name="TeamA", elo=1720.0, glicko_rd=65.0, sample_games=30, recent_win_rate=0.78),
        team_b=TeamQuantitativeStats(team_name="TeamB", elo=1460.0, glicko_rd=65.0, sample_games=30, recent_win_rate=0.36),
        data_reliability=0.90,
    )
    _, extra_fail, health_fail = await sched_adapters.run_engine_predictions(
        _match_payload("m_fail", odds_a=1.95, odds_b=1.85), pro_ctx_edge, bankroll_k=200.0, kelly_fraction=0.25, max_stake_k=50.0
    )
    assert extra_fail["llm_attempted"] is True
    assert health_fail["llm"].status == "degraded"
    assert "fallback" in health_fail["llm"].message.lower()
    mock_llm.evaluate_match_context.assert_awaited_once()

    # 4. Actionable candidate where LLM IS attempted and succeeds -> status="healthy"
    mock_llm.evaluate_match_context = AsyncMock(  # type: ignore[method-assign]
        return_value=LlmBatchEvaluation(
            available=True,
            model_used="gpt-6.2-sol",
            latency_ms=120,
            market_notes={"s_a_m_ok": LlmMarketNote(log_odds_delta=0.04, reasoning_vi="Tốt")},
        )
    )
    _, extra_ok, health_ok = await sched_adapters.run_engine_predictions(
        _match_payload("m_ok", odds_a=1.95, odds_b=1.85), pro_ctx_edge, bankroll_k=200.0, kelly_fraction=0.25, max_stake_k=50.0
    )
    assert extra_ok["llm_attempted"] is True
    assert health_ok["llm"].status == "healthy"


@pytest.mark.asyncio
async def test_pipeline_multi_match_scan_preserves_llm_health_semantics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.scheduler.pipeline as pipe_mod

    db_file = tmp_path / "pipe_llm_health.sqlite3"
    store = get_config_store()
    old_db, old_vals = store.settings.db_path, store.persist_dict()
    store.settings.db_path = db_file
    store.settings.auto_bet_enabled = False
    store.settings.telegram_enabled = False
    await close_db()
    await init_db(db_file)

    bus = get_event_bus()
    try:
        m_pro = {"match_id": "m1", "tournament_name": "LCK", "bo_format": "BO3", "team_a": "T1", "team_b": "KT", "start_time": datetime.now(timezone.utc) + timedelta(hours=3), "markets": []}
        m_show = {"match_id": "m2", "tournament_name": "Caster Showmatch", "bo_format": "BO5", "team_a": "WEG", "team_b": "OIG", "start_time": datetime.now(timezone.utc) + timedelta(hours=4), "markets": []}

        async def fake_fetch_matches(**_kw):
            return [m_pro, m_show], sched_adapters.ProviderHealth("healthy", 10, "ok", "")

        async def fake_enrich(ta, tb, **_kw):
            rel = 0.131 if ta == "WEG" else 0.90
            return {"data_reliability": rel, "is_low_data_warning": rel < 0.4}, sched_adapters.ProviderHealth("healthy", 5, "ok", "")

        async def fake_check_all(**_kw):
            return {"balance_k": 100.0, "session_valid": True}, {"raybet": sched_adapters.ProviderHealth("healthy", 5, "ok", "")}

        monkeypatch.setattr(pipe_mod, "fetch_raybet_prematch_matches", fake_fetch_matches)
        monkeypatch.setattr(pipe_mod, "enrich_match_historical_stats", fake_enrich)
        monkeypatch.setattr(pipe_mod, "check_all_providers_health", fake_check_all)

        # Case A: m1 fails LLM (degraded) + m2 skips LLM -> final provider status stays degraded for the scan
        async def fake_run_a(raw_m, *_a, **_kw):
            mid = raw_m["match_id"]
            if mid == "m1":
                return [], {}, {
                    "jev": sched_adapters.ProviderHealth("healthy", 10, "ok", ""),
                    "llm": sched_adapters.ProviderHealth("degraded", 20, "LLM fallback", ""),
                }
            return [], {"llm_attempted": False, "llm_skipped_reason": "low_reliability"}, {
                "jev": sched_adapters.ProviderHealth("healthy", 10, "ok", ""),
                "llm": sched_adapters.ProviderHealth("healthy", 5, "LLM sẵn sàng (bỏ qua)", ""),
            }

        monkeypatch.setattr(pipe_mod, "run_engine_predictions", fake_run_a)
        await PreMatchPipeline().run_once(trigger="manual")
        assert bus.state.providers["llm"].status == "degraded"

        # Case B: next clean scan has only showmatch (intentional skip) -> resets to healthy
        await asyncio.sleep(1.05)
        async def fake_fetch_show_only(**_kw):
            return [m_show], sched_adapters.ProviderHealth("healthy", 10, "ok", "")

        monkeypatch.setattr(pipe_mod, "fetch_raybet_prematch_matches", fake_fetch_show_only)
        await PreMatchPipeline().run_once(trigger="manual")
        assert bus.state.providers["llm"].status == "healthy"
    finally:
        await close_db()
        store.settings.db_path = old_db
        for k, v in old_vals.items():
            setattr(store.settings, k, v)
