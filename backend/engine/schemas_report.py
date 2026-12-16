"""Output prediction report and provider health Pydantic schemas for the prediction engine."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


class SelectionPrediction(BaseModel):
    signal_id: str
    match_id: str
    tournament: str
    bo_format: str
    team_a: str
    team_b: str
    start_time: datetime | None = None
    round_label: str
    market_id: str
    selection_id: str
    market_type: str
    market_category: str
    market_name_vi: str
    selection_name_vi: str
    line: float | None = None
    decimal_odds: float
    implied_prob_raw: float
    implied_prob_devig: float
    overround_pct: float
    stat_prob: float | None = None
    jev_prob: float | None = None
    llm_prob: float | None = None
    win_prob: float
    edge_pct: float
    ev_pct: float
    confidence: float
    data_reliability: float
    data_reliability_label: str
    tier: str
    kelly_stake_k: float
    min_stake_k: float = 10.0
    max_stake_k: float = 3333.0
    composite_score: float = 0.0
    reasoning_vi: str = ""
    warnings: list[str] = Field(default_factory=list)


class MarketEvaluation(BaseModel):
    market_id: str
    round_key: str
    round_label: str
    market_type: str
    market_category: str
    market_name_vi: str
    is_suspended: bool = False
    is_modelable: bool = True
    overround_pct: float
    shin_z: float = 0.0
    selections: list[SelectionPrediction] = Field(default_factory=list)


class MatchPredictionReport(BaseModel):
    match_id: str
    tournament: str
    bo_format: str
    team_a: str
    team_b: str
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    data_reliability: float
    prop_reliability: float | None = None
    data_reliability_label: str
    tournament_patch: str = ""
    tournament_stage: str = ""
    is_low_data_warning: bool
    llm_attempted: bool = False
    llm_skipped_reason: str = ""
    llm_available: bool | None = None
    decision_available: bool | None = None
    decision_model: str = ""
    decision_reliability_confidence: float | None = None
    decision_market_confidences: dict[str, float] = Field(default_factory=dict)
    decision_risk: dict[str, Any] | None = None
    series_summary: dict[str, float] = Field(default_factory=dict)
    kill_distribution: list[dict[str, float | str]] = Field(default_factory=list)
    markets: list[MarketEvaluation] = Field(default_factory=list)
    top_signals: list[SelectionPrediction] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ProviderHealthResult(BaseModel):
    provider: str
    status: str
    latency_ms: int
    model: str = ""
    message: str = ""
