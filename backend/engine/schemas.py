"""Input and quantitative context domain schemas for the pre-match LOL prediction engine."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

from backend.engine.schemas_report import (
    MarketEvaluation,
    MatchPredictionReport,
    ProviderHealthResult,
    SelectionPrediction,
)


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
    is_outright: bool = False
    start_time: datetime | None = None
    team_a: str
    team_b: str
    team_a_side_map1: str = "blue"
    side_confirmed: bool = False
    status: str = "pre_match"
    markets: list[EngineMarketInput] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sync_outright(self) -> "EngineMatchInput":
        if self.bo_format == 0:
            self.is_outright = True
        return self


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
    avg_dpm: float | None = None
    avg_damage_share: float | None = None
    avg_cspm: float | None = None
    avg_vision_score: float | None = None
    avg_kills_at_10: float | None = None
    avg_gold_diff_at_15: float | None = None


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
    patch_version: str = ""
    patch_games_count: int = 0
    in_tournament_games: int = 0
    region_code: str = ""
    region_elo_offset: float = 0.0
    champion_pool_depth: float = 0.55
    support_kill_aggression: float = 1.0
    early_agency_score: float = 0.50
    avg_dragons_for: float = 2.15
    avg_dragons_against: float = 2.15
    first_dragon_rate: float = 0.50
    avg_barons_for: float = 0.65
    avg_barons_against: float = 0.65
    first_baron_rate: float = 0.50
    avg_towers_for: float = 6.2
    avg_towers_against: float = 6.2
    first_tower_rate: float = 0.50
    rest_hours: float | None = None
    maps_played_last_72h: int = 0
    is_marquee_brand: bool = False
    top_champions: list[str] = Field(default_factory=list)
    global_elo: float | None = None
    global_rd: float | None = None
    global_games_rated: int = 0
    win_rate_ahead_15: float | None = None
    comeback_rate_behind_15: float | None = None
    avg_gd15: float | None = None
    avg_gd10: float | None = None
    avg_xpd15: float | None = None
    avg_csd15: float | None = None
    first_herald_rate: float | None = None
    avg_void_grubs: float | None = None
    avg_turret_plates: float | None = None
    avg_inhibitors_for: float | None = None
    avg_inhibitors_against: float | None = None
    avg_elemental_drakes: float | None = None
    avg_elders: float | None = None
    early_stats_source: str = "proxy"
    kills_at_10_for: float | None = None
    deaths_at_10_avg: float | None = None
    kills_at_15_for: float | None = None
    deaths_at_15_avg: float | None = None
    lane_gd15_by_role: dict[str, float] = Field(default_factory=dict)
    role_damage_shares: list[float] = Field(default_factory=list)
    recent_games: list[dict[str, Any]] = Field(default_factory=list)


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
    league_avg_duration_min: float = 31.5
    league_avg_dragons: float = 4.3
    league_avg_barons: float = 1.3
    league_avg_towers: float = 12.4
    data_reliability: float | None = None
    prop_reliability: float | None = None
    tournament_patch: str = ""
    tournament_stage: str = ""
    is_fearless_draft: bool = False
    tournament_games_played: int = 0
    meta_maturity: float = 1.0
    tournament_meta: dict[str, Any] = Field(default_factory=dict)
    champion_meta: dict[str, Any] = Field(default_factory=dict)
    is_showmatch: bool = False
    lane_diff_at_15: dict[str, float] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


__all__ = [
    "EngineMarketInput", "EngineMatchInput", "EngineSelectionInput", "H2HSummary",
    "MarketEvaluation", "MatchPredictionReport", "MatchQuantitativeContext",
    "PlayerRoleStats", "ProviderHealthResult", "SelectionPrediction", "TeamQuantitativeStats",
]
