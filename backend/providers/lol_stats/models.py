from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field


RoleType = Literal["TOP", "JUNGLE", "MID", "BOT", "SUPPORT", "UNKNOWN"]
SideType = Literal["blue", "red", "unknown"]
ReliabilityLabel = Literal["high", "medium", "low"]


class PlayerGameStat(BaseModel):
    game_id: str
    player_name: str
    team: str
    role: RoleType = "UNKNOWN"
    side: SideType = "unknown"
    champion: str = ""
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    cs: int = 0
    gold: int = 0
    damage: int = 0
    won: bool = False


class GameRecord(BaseModel):
    game_id: str
    source: str
    tournament: str = ""
    league: str = ""
    tier: int = 2  # 1=Tier1, 2=Tier2/ERL, 3=Tier3/Showmatch
    date_utc: str = ""
    patch: str = ""
    best_of: int = 1
    blue_team: str
    red_team: str
    winner_side: SideType = "unknown"
    blue_kills: int = 0
    red_kills: int = 0
    duration_min: float = 0.0
    blue_gold: int = 0
    red_gold: int = 0
    blue_dragons: int = 0
    red_dragons: int = 0
    blue_barons: int = 0
    red_barons: int = 0
    blue_towers: int = 0
    red_towers: int = 0
    kills_at_10_blue: int | None = None
    kills_at_10_red: int | None = None
    gold_diff_at_15_blue: int | None = None
    first_blood_side: SideType = "unknown"
    first_tower_side: SideType = "unknown"
    first_dragon_side: SideType = "unknown"
    riot_platform_game_id: str | None = None
    players: list[PlayerGameStat] = Field(default_factory=list)


class GolTeamSummary(BaseModel):
    team_name: str
    gol_team_id: str
    season: str = "S16"
    games_played: int = 0
    win_rate: float = 0.5
    avg_duration_min: float = 31.0
    kills_per_game: float = 13.0
    deaths_per_game: float = 13.0
    first_blood_rate: float | None = None
    first_tower_rate: float | None = None
    gold_diff_at_15: float | None = None
    win_rate_ahead_15: float | None = None
    dragons_per_game: float | None = None
    barons_per_game: float | None = None


class EntityResolutionResult(BaseModel):
    raw_name: str
    canonical_name: str
    leaguepedia_page: str | None = None
    leaguepedia_aliases: list[str] = Field(default_factory=list)
    gol_team_id: str | None = None
    gol_team_name: str | None = None
    riot_team_slug: str | None = None
    confidence: float = 0.0
    method: Literal[
        "exact_alias",
        "leaguepedia_redirect",
        "fuzzy_trigram",
        "llm_disambiguated",
        "unresolved",
    ] = "unresolved"
    is_low_data: bool = True
    is_showmatch_or_amateur: bool = False
    candidates: list[str] = Field(default_factory=list)
    notes: str = ""


class KillBucket(BaseModel):
    bucket: str
    prob_pct: float


class PlayerPropProfile(BaseModel):
    team: str
    player_name: str
    role: RoleType
    games: int = 0
    avg_kills: float = 0.0
    std_kills: float = 0.0
    avg_deaths: float = 0.0
    std_deaths: float = 0.0
    avg_assists: float = 0.0
    kill_share_pct: float = 0.0


class TeamAggregateStats(BaseModel):
    team_name: str
    resolved_name: str
    games_played: int = 0
    decayed_win_rate: float = 0.5
    win_rate_last_10: float = 0.5
    blue_side_wr: float = 0.5
    red_side_wr: float = 0.5
    blue_games: int = 0
    red_games: int = 0
    elo_rating: float = 1500.0
    glicko_rd: float = 140.0
    avg_kills_for: float = 13.0
    std_kills_for: float = 5.0
    avg_kills_against: float = 13.0
    std_kills_against: float = 5.0
    avg_total_kills: float = 26.0
    std_total_kills: float = 6.8
    pre_10m_kills: float = 3.2
    pre_10m_team_kills: float = 1.6
    early_stats_source: Literal["direct", "hybrid", "proxy"] = "proxy"
    first_blood_rate: float = 0.5
    first_to_5_kills_rate: float = 0.5
    first_to_10_kills_rate: float = 0.5
    first_tower_rate: float = 0.5
    avg_game_duration_min: float = 31.5
    std_game_duration_min: float = 4.5
    support_avg_kills: float = 0.9
    support_std_kills: float = 0.9
    max_player_kills_avg: float = 6.5
    max_player_kills_std: float = 2.6
    max_player_deaths_avg: float = 5.0
    max_player_deaths_std: float = 1.8
    surviving_champions_est: float = 3.2
    bo3_win_rate: float = 0.5
    bo5_win_rate: float = 0.5
    role_kill_shares: list[float] = Field(default_factory=lambda: [0.21, 0.22, 0.27, 0.25, 0.05])
    role_death_shares: list[float] = Field(default_factory=lambda: [0.21, 0.21, 0.18, 0.17, 0.23])
    patch_version: str = ""
    patch_games_count: int = 0
    roster_continuity: float = 1.0
    active_roster: list[PlayerPropProfile] = Field(default_factory=list)
    recent_game_ids: list[str] = Field(default_factory=list)


class H2HRecentMatch(BaseModel):
    date: str
    tournament: str
    score: str
    winner: str
    avg_kills: float


class H2HSummary(BaseModel):
    total_matches: int = 0
    total_games: int = 0
    team_a_wins: int = 0
    team_b_wins: int = 0
    team_a_game_wins: int = 0
    team_b_game_wins: int = 0
    avg_total_kills: float = 0.0
    recent_results: list[H2HRecentMatch] = Field(default_factory=list)


class MatchHistoricalContext(BaseModel):
    match_id: str = ""
    tournament: str = ""
    bo_format: str = "BO3"
    generated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    team_a_resolution: EntityResolutionResult
    team_b_resolution: EntityResolutionResult
    team_a: TeamAggregateStats
    team_b: TeamAggregateStats
    h2h: H2HSummary = Field(default_factory=H2HSummary)
    kill_distribution: list[KillBucket] = Field(default_factory=list)
    player_props: list[PlayerPropProfile] = Field(default_factory=list)
    expected_total_kills_mean: float = 26.0
    expected_total_kills_std: float = 6.8
    expected_pre_10m_kills_mean: float = 3.2
    data_reliability: float = 0.0
    data_reliability_label: ReliabilityLabel = "low"
    sample_games_a: int = 0
    sample_games_b: int = 0
    is_low_data_warning: bool = True
    sources_used: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    def to_api_historical_stats(self) -> dict[str, Any]:
        """Serialize to the exact shape expected by GET /api/matches/{match_id}."""
        return {
            "data_reliability": round(self.data_reliability, 3),
            "sample_games_a": self.sample_games_a,
            "sample_games_b": self.sample_games_b,
            "warnings": self.warnings,
            "h2h": self.h2h.model_dump(),
            "team_comparison": {
                "team_a": {
                    "win_rate_last_10": round(self.team_a.win_rate_last_10, 3),
                    "blue_side_wr": round(self.team_a.blue_side_wr, 3),
                    "red_side_wr": round(self.team_a.red_side_wr, 3),
                    "avg_kills_for": round(self.team_a.avg_kills_for, 2),
                    "avg_kills_against": round(self.team_a.avg_kills_against, 2),
                    "avg_total_kills": round(self.team_a.avg_total_kills, 2),
                    "pre_10m_kills": round(self.team_a.pre_10m_kills, 2),
                    "first_to_5_kills_rate": round(self.team_a.first_to_5_kills_rate, 3),
                    "first_to_10_kills_rate": round(self.team_a.first_to_10_kills_rate, 3),
                    "avg_game_duration_min": round(self.team_a.avg_game_duration_min, 1),
                    "support_avg_kills": round(self.team_a.support_avg_kills, 2),
                    "max_player_kills_avg": round(self.team_a.max_player_kills_avg, 2),
                    "max_player_deaths_avg": round(self.team_a.max_player_deaths_avg, 2),
                    "roster_continuity": round(self.team_a.roster_continuity, 3),
                    "patch_version": self.team_a.patch_version,
                    "patch_games_count": self.team_a.patch_games_count,
                },
                "team_b": {
                    "win_rate_last_10": round(self.team_b.win_rate_last_10, 3),
                    "blue_side_wr": round(self.team_b.blue_side_wr, 3),
                    "red_side_wr": round(self.team_b.red_side_wr, 3),
                    "avg_kills_for": round(self.team_b.avg_kills_for, 2),
                    "avg_kills_against": round(self.team_b.avg_kills_against, 2),
                    "avg_total_kills": round(self.team_b.avg_total_kills, 2),
                    "pre_10m_kills": round(self.team_b.pre_10m_kills, 2),
                    "first_to_5_kills_rate": round(self.team_b.first_to_5_kills_rate, 3),
                    "first_to_10_kills_rate": round(self.team_b.first_to_10_kills_rate, 3),
                    "avg_game_duration_min": round(self.team_b.avg_game_duration_min, 1),
                    "support_avg_kills": round(self.team_b.support_avg_kills, 2),
                    "max_player_kills_avg": round(self.team_b.max_player_kills_avg, 2),
                    "max_player_deaths_avg": round(self.team_b.max_player_deaths_avg, 2),
                    "roster_continuity": round(self.team_b.roster_continuity, 3),
                    "patch_version": self.team_b.patch_version,
                    "patch_games_count": self.team_b.patch_games_count,
                },
            },
            "kill_distribution": [b.model_dump() for b in self.kill_distribution],
            "player_props": [p.model_dump() for p in self.player_props],
        }
