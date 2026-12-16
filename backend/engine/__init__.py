"""Hybrid Quantitative + Gemini Decision 2 + LLM Pre-Match LoL Prediction & Bet Selection Engine."""
from __future__ import annotations

from typing import Any

from backend.engine.adapters import coerce_match_input, coerce_quant_context, finalize_reliability
from backend.engine.backtest import run_backtest, run_walk_forward_backtest
from backend.engine.devig import DevigResult, devig_market, devig_multiplicative, devig_power, devig_shin
from backend.engine.ensemble import (
    EnsembleOutcome,
    combine_market_probabilities,
    enforce_bo3_series_coherence,
    enforce_bo5_series_coherence,
    reliability_label,
)
from backend.engine.jev_client import JevBatchEvaluation, JevClient
from backend.engine.kelly import KellyDecision, classify_signal_tier, evaluate_bet_sizing
from backend.engine.llm_client import LlmBatchEvaluation, LlmClient
from backend.engine.llm_models import DEFAULT_LLM_MODEL, PREFERRED_LLM_MODELS, list_available_llm_models
from backend.engine.market_classifier import classify_market, normalize_round, parse_selection
from backend.engine.pipeline import PredictionEngine
from backend.engine.schemas import (
    EngineMarketInput,
    EngineMatchInput,
    EngineSelectionInput,
    H2HSummary,
    MarketEvaluation,
    MatchPredictionReport,
    MatchQuantitativeContext,
    PlayerRoleStats,
    ProviderHealthResult,
    SelectionPrediction,
    TeamQuantitativeStats,
)
from backend.engine.stats_models import build_match_stat_bundle, evaluate_market_stat_probs, project_series
from backend.engine.usage_tracker import (
    AiUsageEvent,
    clear_usage_sinks,
    emit_usage_event,
    estimate_usage_cost,
    get_model_pricing_per_1m,
    get_recent_in_memory_usage,
    register_usage_sink,
    unregister_usage_sink,
)

_DEFAULT_ENGINE: PredictionEngine | None = None


def get_engine() -> PredictionEngine:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        _DEFAULT_ENGINE = PredictionEngine()
    return _DEFAULT_ENGINE


def reset_engine() -> None:
    global _DEFAULT_ENGINE
    _DEFAULT_ENGINE = None


async def evaluate_match(
    match_obj: Any,
    historical_ctx: Any = None,
    *,
    bankroll_k: float = 206.0,
    kelly_fraction: float = 0.25,
    max_stake_k: float = 50.0,
    use_ai: bool = True,
) -> MatchPredictionReport:
    return await get_engine().analyze_match_report(
        match_obj,
        historical_ctx,
        bankroll_k=bankroll_k,
        kelly_fraction=kelly_fraction,
        max_stake_k=max_stake_k,
        use_ai=use_ai,
    )


async def check_ai_health() -> dict[str, dict[str, Any]]:
    res = await get_engine().check_health()
    return {k: v.model_dump() for k, v in res.items()}


predict_match = evaluate_match
analyze_match = evaluate_match

__all__ = [
    "AiUsageEvent",
    "DEFAULT_LLM_MODEL",
    "DevigResult",
    "EngineMarketInput",
    "EngineMatchInput",
    "EngineSelectionInput",
    "EnsembleOutcome",
    "H2HSummary",
    "JevBatchEvaluation",
    "JevClient",
    "KellyDecision",
    "LlmBatchEvaluation",
    "LlmClient",
    "MarketEvaluation",
    "MatchPredictionReport",
    "MatchQuantitativeContext",
    "PREFERRED_LLM_MODELS",
    "PlayerRoleStats",
    "PredictionEngine",
    "ProviderHealthResult",
    "SelectionPrediction",
    "TeamQuantitativeStats",
    "analyze_match",
    "build_match_stat_bundle",
    "check_ai_health",
    "classify_market",
    "classify_signal_tier",
    "clear_usage_sinks",
    "coerce_match_input",
    "coerce_quant_context",
    "combine_market_probabilities",
    "devig_market",
    "devig_multiplicative",
    "devig_power",
    "devig_shin",
    "emit_usage_event",
    "enforce_bo3_series_coherence",
    "enforce_bo5_series_coherence",
    "estimate_usage_cost",
    "evaluate_bet_sizing",
    "evaluate_market_stat_probs",
    "evaluate_match",
    "finalize_reliability",
    "get_engine",
    "get_model_pricing_per_1m",
    "get_recent_in_memory_usage",
    "list_available_llm_models",
    "normalize_round",
    "parse_selection",
    "predict_match",
    "project_series",
    "register_usage_sink",
    "reliability_label",
    "reset_engine",
    "run_backtest",
    "run_walk_forward_backtest",
    "unregister_usage_sink",
]
