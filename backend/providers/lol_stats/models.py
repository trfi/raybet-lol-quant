from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field


RoleType = Literal["TOP", "JUNGLE", "MID", "BOT", "SUPPORT", "UNKNOWN"]
SideType = Literal["blue", "red", "unknown"]
ReliabilityLabel = Literal["high", "medium", "low"]
TournamentStage = Literal["play_in", "early_swiss_group", "mid_late_swiss_group", "knockout_playoffs"]
RegionCode = Literal["LCK", "LPL", "LEC", "LTA", "LCP", "ERL_T2", "MINOR_T3", "SHOWMATCH"]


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
    dpm: float | None = None
    damage_share: float | None = None
    cspm: float | None = None
    vision_score: float | None = None
    kills_at_10: int | None = None
    gold_diff_at_15: int | None = None


class TeamRatingSummary(BaseModel):
    team_norm: str = ""
    team_name: str = ""
    global_elo: float = 1500.0
    global_rd: float = 200.0
    games_rated: int = 0
    last_game_date: str | None = None
    win_rate_ahead_15: float | None = None
    comeback_rate_behind_15: float | None = None
    ahead_15_games: int = 0
    behind_15_games: int = 0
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
    blue_inhibitors: int | None = None
    red_inhibitors: int | None = None
    blue_elemental_drakes: int | None = None
    red_elemental_drakes: int | None = None
    blue_elders: int | None = None
    red_elders: int | None = None
    blue_heralds: int | None = None
    red_heralds: int | None = None
    blue_void_grubs: int | None = None
    red_void_grubs: int | None = None
    blue_turret_plates: int | None = None
    red_turret_plates: int | None = None
    kills_at_10_blue: int | None = None
    kills_at_10_red: int | None = None
    deaths_at_10_blue: int | None = None
    deaths_at_10_red: int | None = None
    gold_diff_at_10_blue: int | None = None
    kills_at_15_blue: int | None = None
    kills_at_15_red: int | None = None
    deaths_at_15_blue: int | None = None
    deaths_at_15_red: int | None = None
    gold_diff_at_15_blue: int | None = None
    xp_diff_at_15_blue: int | None = None
    cs_diff_at_15_blue: int | None = None
    first_blood_side: SideType = "unknown"
    first_tower_side: SideType = "unknown"
    first_dragon_side: SideType = "unknown"
    first_baron_side: SideType = "unknown"
    first_herald_side: SideType = "unknown"
    first_midtower_side: SideType = "unknown"
    first_to_three_towers_side: SideType = "unknown"
    blue_picks: list[str] = Field(default_factory=list)
    red_picks: list[str] = Field(default_factory=list)
    blue_bans: list[str] = Field(default_factory=list)
    red_bans: list[str] = Field(default_factory=list)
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


class TournamentMetaSnapshot(BaseModel):
    tournament_name: str = ""
    patch_version: str = ""
    patch_source: str = "fallback"
    stage: TournamentStage = "early_swiss_group"
    is_fearless_draft: bool = True
    games_played: int = 0
    effective_stage_games: float = 0.0
    meta_maturity: float = 0.42
    blue_side_wr: float = 0.525
    avg_total_kills: float = 27.2
    avg_duration_min: float = 31.5
    avg_total_dragons: float = 4.6
    avg_total_barons: float = 1.25
    avg_total_towers: float = 12.6
    team_elo_ratings: dict[str, float] = Field(default_factory=dict)


class ChampionPresenceEntry(BaseModel):
    champion: str
    picks: int = 0
    bans: int = 0
    wins: int = 0
    pick_rate: float = 0.0
    ban_rate: float = 0.0
    presence_rate: float = 0.0
    win_rate: float = 0.5
    posterior_pick_prob: float = 0.0
    posterior_ban_prob: float = 0.0


class ChampionMetaSummary(BaseModel):
    sample_games: int = 0
    top_picks: list[ChampionPresenceEntry] = Field(default_factory=list)
    top_bans: list[ChampionPresenceEntry] = Field(default_factory=list)
    unique_champions_picked: int = 0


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
    avg_dpm: float | None = None
    avg_damage_share: float | None = None
    avg_cspm: float | None = None
    avg_vision_score: float | None = None
    avg_kills_at_10: float | None = None
    avg_gold_diff_at_15: float | None = None


class RecentGameCompact(BaseModel):
    date: str = ""
    tournament: str = ""
    patch: str = ""
    opponent: str = ""
    side: SideType = "unknown"
    won: bool = False
    duration_min: float = 0.0
    kills_for: int = 0
    kills_against: int = 0
    gd15: int | None = None
    dragons_for: int = 0
    dragons_against: int = 0
    barons_for: int = 0
    towers_for: int = 0
    first_blood: bool | None = None
    first_tower: bool | None = None
    picks: list[str] = Field(default_factory=list)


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
    kills_at_10_for: float | None = None
    deaths_at_10_avg: float | None = None
    kills_at_15_for: float | None = None
    deaths_at_15_avg: float | None = None
    lane_gd15_by_role: dict[str, float] = Field(default_factory=dict)
    role_damage_shares: list[float] = Field(default_factory=list)
    support_avg_damage_share: float | None = None
    support_avg_vision_score: float | None = None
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
    in_tournament_games: int = 0
    effective_sample_size: float = 0.0
    region_code: str = ""
    region_elo_offset: float = 0.0
    champion_pool_depth: float = 0.5
    support_kill_aggression: float = 1.0
    early_agency_score: float = 0.5
    avg_dragons_for: float = 2.3
    avg_dragons_against: float = 2.3
    first_dragon_rate: float = 0.5
    avg_barons_for: float = 0.62
    avg_barons_against: float = 0.62
    first_baron_rate: float = 0.5
    avg_towers_for: float = 6.3
    avg_towers_against: float = 6.3
    rest_hours: float | None = None
    maps_played_last_72h: int = 0
    is_marquee_brand: bool = False
    top_champions: list[str] = Field(default_factory=list)
    roster_continuity: float = 1.0
    active_roster: list[PlayerPropProfile] = Field(default_factory=list)
    recent_game_ids: list[str] = Field(default_factory=list)
    recent_games: list[RecentGameCompact] = Field(default_factory=list)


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
    prop_reliability: float = 0.0
    data_reliability_label: ReliabilityLabel = "low"
    sample_games_a: int = 0
    sample_games_b: int = 0
    is_low_data_warning: bool = True
    tournament_meta: TournamentMetaSnapshot = Field(default_factory=TournamentMetaSnapshot)
    champion_meta: ChampionMetaSummary = Field(default_factory=ChampionMetaSummary)
    lane_diff_at_15: dict[str, float] = Field(default_factory=dict)
    sources_used: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @staticmethod
    def _opt_round(val: float | None, ndigits: int) -> float | None:
        return round(val, ndigits) if val is not None else None

    @staticmethod
    def _serialize_team_comparison(team: TeamAggregateStats) -> dict[str, Any]:
        opt = MatchHistoricalContext._opt_round
        return {
            "win_rate_last_10": round(team.win_rate_last_10, 3),
            "blue_side_wr": round(team.blue_side_wr, 3),
            "red_side_wr": round(team.red_side_wr, 3),
            "avg_kills_for": round(team.avg_kills_for, 2),
            "avg_kills_against": round(team.avg_kills_against, 2),
            "avg_total_kills": round(team.avg_total_kills, 2),
            "pre_10m_kills": round(team.pre_10m_kills, 2),
            "first_to_5_kills_rate": round(team.first_to_5_kills_rate, 3),
            "first_to_10_kills_rate": round(team.first_to_10_kills_rate, 3),
            "avg_game_duration_min": round(team.avg_game_duration_min, 1),
            "support_avg_kills": round(team.support_avg_kills, 2),
            "max_player_kills_avg": round(team.max_player_kills_avg, 2),
            "max_player_deaths_avg": round(team.max_player_deaths_avg, 2),
            "roster_continuity": round(team.roster_continuity, 3),
            "patch_version": team.patch_version,
            "patch_games_count": team.patch_games_count,
            "in_tournament_games": team.in_tournament_games,
            "effective_sample_size": round(team.effective_sample_size, 2),
            "region_code": team.region_code,
            "region_elo_offset": round(team.region_elo_offset, 1),
            "global_elo": opt(team.global_elo, 1),
            "global_rd": opt(team.global_rd, 1),
            "global_games_rated": team.global_games_rated,
            "win_rate_ahead_15": opt(team.win_rate_ahead_15, 3),
            "comeback_rate_behind_15": opt(team.comeback_rate_behind_15, 3),
            "avg_gd15": opt(team.avg_gd15, 1),
            "avg_gd10": opt(team.avg_gd10, 1),
            "avg_xpd15": opt(team.avg_xpd15, 1),
            "avg_csd15": opt(team.avg_csd15, 1),
            "first_herald_rate": opt(team.first_herald_rate, 3),
            "avg_void_grubs": opt(team.avg_void_grubs, 2),
            "avg_turret_plates": opt(team.avg_turret_plates, 2),
            "avg_inhibitors_for": opt(team.avg_inhibitors_for, 2),
            "avg_inhibitors_against": opt(team.avg_inhibitors_against, 2),
            "avg_elemental_drakes": opt(team.avg_elemental_drakes, 2),
            "avg_elders": opt(team.avg_elders, 2),
            "lane_gd15_by_role": {k: round(v, 1) for k, v in team.lane_gd15_by_role.items()},
            "support_avg_damage_share": opt(team.support_avg_damage_share, 3),
            "support_avg_vision_score": opt(team.support_avg_vision_score, 1),
            "champion_pool_depth": round(team.champion_pool_depth, 3),
            "support_kill_aggression": round(team.support_kill_aggression, 3),
            "early_agency_score": round(team.early_agency_score, 3),
            "avg_dragons_for": round(team.avg_dragons_for, 2),
            "avg_dragons_against": round(team.avg_dragons_against, 2),
            "first_dragon_rate": round(team.first_dragon_rate, 3),
            "avg_barons_for": round(team.avg_barons_for, 2),
            "avg_barons_against": round(team.avg_barons_against, 2),
            "first_baron_rate": round(team.first_baron_rate, 3),
            "avg_towers_for": round(team.avg_towers_for, 2),
            "avg_towers_against": round(team.avg_towers_against, 2),
            "first_tower_rate": round(team.first_tower_rate, 3),
            "rest_hours": round(team.rest_hours, 1) if team.rest_hours is not None else None,
            "maps_played_last_72h": team.maps_played_last_72h,
            "is_marquee_brand": team.is_marquee_brand,
            "top_champions": list(team.top_champions),
        }

    def to_api_historical_stats(self) -> dict[str, Any]:
        return {
            "data_reliability": round(self.data_reliability, 3),
            "prop_reliability": round(self.prop_reliability, 3),
            "sample_games_a": self.sample_games_a,
            "sample_games_b": self.sample_games_b,
            "warnings": self.warnings,
            "h2h": self.h2h.model_dump(),
            "tournament_meta": self.tournament_meta.model_dump(),
            "champion_meta": self.champion_meta.model_dump(),
            "lane_diff_at_15": {k: round(v, 1) for k, v in self.lane_diff_at_15.items()},
            "team_comparison": {
                "team_a": self._serialize_team_comparison(self.team_a),
                "team_b": self._serialize_team_comparison(self.team_b),
            },
            "kill_distribution": [b.model_dump() for b in self.kill_distribution],
            "player_props": [p.model_dump() for p in self.player_props],
        }
