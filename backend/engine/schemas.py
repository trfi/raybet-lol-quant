"""Domain schemas and flexible provider adapters for the pre-match LOL prediction engine."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


class EngineSelectionInput(BaseModel):
    selection_id: str
    name: str
    decimal_odds: float = Field(gt=1.0)
    line: float | None = None
    side: str = ""
    min_stake_k: float = 10.0
    max_stake_k: float = 3333.0
    is_suspended: bool = False


class EngineMarketInput(BaseModel):
    market_id: str
    round_label: str = "Toàn trận"
    market_name: str
    raw_market_type: str = ""
    is_suspended: bool = False
    selections: list[EngineSelectionInput] = Field(default_factory=list)


class EngineMatchInput(BaseModel):
    match_id: str
    tournament: str = ""
    bo_format: int = 3
    start_time: datetime | None = None
    team_a: str
    team_b: str
    team_a_side_map1: str = "blue"
    status: str = "pre_match"
    markets: list[EngineMarketInput] = Field(default_factory=list)


class PlayerRoleStats(BaseModel):
    player_name: str
    team: str = ""
    role: str = "MID"
    games: int = 0
    avg_kills: float = 3.0
    var_kills: float = 5.5
    avg_deaths: float = 2.8
    var_deaths: float = 4.5
    kill_share_pct: float = 20.0


class TeamQuantitativeStats(BaseModel):
    team_name: str
    canonical_name: str = ""
    league_tier: int = 2
    elo: float = 1500.0
    glicko_rd: float = 140.0
    sample_games: int = 0
    effective_sample_size: float = 0.0
    recent_win_rate: float = 0.50
    blue_side_win_rate: float = 0.52
    red_side_win_rate: float = 0.48
    avg_kills_for: float = 13.5
    var_kills_for: float = 28.0
    avg_kills_against: float = 13.5
    avg_total_kills: float = 27.0
    var_total_kills: float = 58.0
    pre_10m_kills_avg: float = 3.4
    first_blood_rate: float = 0.50
    first_to_5_kills_rate: float = 0.50
    first_to_10_kills_rate: float = 0.50
    avg_game_duration_min: float = 31.5
    support_avg_kills: float = 0.85
    max_player_kills_avg: float = 6.8
    max_player_deaths_avg: float = 5.2
    roster_stability: float = 0.75
    roster_continuity: float = 1.0
    role_kill_shares: list[float] = Field(default_factory=lambda: [0.21, 0.22, 0.27, 0.25, 0.05])
    role_death_shares: list[float] = Field(default_factory=lambda: [0.21, 0.21, 0.18, 0.17, 0.23])
    players: list[PlayerRoleStats] = Field(default_factory=list)


class H2HSummary(BaseModel):
    total_maps: int = 0
    team_a_map_wins: int = 0
    team_b_map_wins: int = 0
    avg_total_kills: float | None = None


class MatchQuantitativeContext(BaseModel):
    team_a: TeamQuantitativeStats
    team_b: TeamQuantitativeStats
    h2h: H2HSummary = Field(default_factory=H2HSummary)
    league_avg_total_kills: float = 27.2
    league_var_total_kills: float = 56.0
    league_pre_10m_kills: float = 3.4
    league_blue_win_rate: float = 0.525
    data_reliability: float | None = None
    is_showmatch: bool = False
    warnings: list[str] = Field(default_factory=list)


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
    data_reliability_label: str
    is_low_data_warning: bool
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
