"""Team and player payload coercion helpers for the prediction engine."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from typing import Any

from backend.engine.schemas import PlayerRoleStats, TeamQuantitativeStats


def _to_dict(obj: Any) -> dict[str, Any]:
    if obj is None or isinstance(obj, dict):
        return obj or {}
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return asdict(obj) if is_dataclass(obj) else {
        k: getattr(obj, k) for k in dir(obj) if not k.startswith("_") and not callable(getattr(obj, k))
    }


def _try_float(v: Any) -> float | None:
    try:
        return None if (v is None or v == "") else float(v)
    except (TypeError, ValueError):
        return None


def _opt_num(d: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    return next((v for k in keys if (v := _try_float(d.get(k))) is not None), None)


def _num(d: dict[str, Any], keys: tuple[str, ...], default: float) -> float:
    return v if (v := _opt_num(d, keys)) is not None else default


def _int_val(d: dict[str, Any], keys: tuple[str, ...], default: int = 0) -> int:
    return int(v) if (v := _opt_num(d, keys)) is not None else default


def _coerce_role_shares(raw: Any, default: tuple[float, ...]) -> list[float]:
    if isinstance(raw, (list, tuple)) and len(raw) == 5:
        vals = [max(0.005, float(v)) for v in raw if _try_float(v) is not None]
        if len(vals) == 5 and (tot := sum(vals)) > 0:
            return [round(v / tot, 4) for v in vals]
    return list(default)


def _coerce_opt_role_shares(raw: Any) -> list[float]:
    if isinstance(raw, (list, tuple)) and len(raw) == 5:
        vals = [max(0.005, float(v)) for v in raw if _try_float(v) is not None]
        if len(vals) == 5 and (tot := sum(vals)) > 0:
            return [round(v / tot, 4) for v in vals]
    return []


def _coerce_float_map(raw: Any) -> dict[str, float]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, float] = {}
    for k, v in raw.items():
        if (fv := _try_float(v)) is not None:
            out[str(k).strip().upper()] = round(fv, 2)
    return out


def _coerce_player(p: Any, default_name: str) -> PlayerRoleStats:
    pd = _to_dict(p)
    sk, sd = float(pd.get("std_kills") or 0.0), float(pd.get("std_deaths") or 0.0)
    return PlayerRoleStats(
        player_name=str(pd.get("player_name") or ""), team=str(pd.get("team") or default_name),
        role=str(pd.get("role") or "MID"), games=int(pd.get("games") or 0),
        avg_kills=_num(pd, ("avg_kills",), 3.0), var_kills=_num(pd, ("var_kills",), sk * sk if sk > 0 else 5.5),
        avg_deaths=_num(pd, ("avg_deaths",), 2.8), var_deaths=_num(pd, ("var_deaths",), sd * sd if sd > 0 else 4.5),
        kill_share_pct=_num(pd, ("kill_share_pct",), 20.0),
        avg_dpm=_opt_num(pd, ("avg_dpm", "dpm")),
        avg_damage_share=_opt_num(pd, ("avg_damage_share", "damage_share")),
        avg_cspm=_opt_num(pd, ("avg_cspm", "cspm")),
        avg_vision_score=_opt_num(pd, ("avg_vision_score", "vision_score")),
        avg_kills_at_10=_opt_num(pd, ("avg_kills_at_10", "kills_at_10")),
        avg_gold_diff_at_15=_opt_num(pd, ("avg_gold_diff_at_15", "gold_diff_at_15")),
    )


def _coerce_recent_games(raw: Any, limit: int = 12) -> list[dict[str, Any]]:
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[dict[str, Any]] = []
    for item in raw[:limit]:
        gd = _to_dict(item)
        if gd:
            out.append(gd)
    return out


def _coerce_team(d: dict[str, Any], default_name: str, fallback_sample: Any) -> TeamQuantitativeStats:
    games = int(d.get("sample_games") or d.get("games_played") or d.get("games") or fallback_sample or 0)
    players = [_coerce_player(p, default_name) for p in (d.get("players") or d.get("active_roster") or [])]
    std_kf, std_tk = float(d.get("std_kills_for") or 0.0), float(d.get("std_total_kills") or 0.0)
    rc_raw = _try_float(d.get("roster_continuity"))
    roster_cont = max(0.2, min(1.0, rc_raw)) if rc_raw is not None else 1.0
    raw_rd = _try_float(d.get("glicko_rd"))
    base_rd = raw_rd if raw_rd is not None else (75.0 if games >= 20 else (125.0 if games >= 8 else 190.0))
    if raw_rd is None and roster_cont < 0.70:
        base_rd = min(260.0, base_rd * (1.0 + (0.70 - roster_cont) * 1.5))

    return TeamQuantitativeStats(
        team_name=str(d.get("team_name") or d.get("name") or default_name),
        canonical_name=str(d.get("canonical_name") or d.get("resolved_name") or default_name),
        league_tier=_int_val(d, ("league_tier",), 2), elo=_num(d, ("elo", "elo_rating"), 1500.0),
        glicko_rd=round(base_rd, 1), sample_games=games, effective_sample_size=_num(d, ("effective_sample_size",), float(games)),
        recent_win_rate=_num(d, ("decayed_win_rate", "recent_win_rate", "win_rate_last_10", "win_rate"), 0.50),
        blue_side_win_rate=_num(d, ("blue_side_win_rate", "blue_side_wr"), 0.525),
        red_side_win_rate=_num(d, ("red_side_win_rate", "red_side_wr"), 0.475),
        avg_kills_for=_num(d, ("avg_kills_for",), 13.5), var_kills_for=_num(d, ("var_kills_for",), std_kf * std_kf if std_kf > 0 else 28.0),
        avg_kills_against=_num(d, ("avg_kills_against",), 13.5), avg_total_kills=_num(d, ("avg_total_kills",), 27.0),
        var_total_kills=_num(d, ("var_total_kills",), std_tk * std_tk if std_tk > 0 else 58.0),
        pre_10m_kills_avg=_num(d, ("pre_10m_kills_avg", "pre_10m_kills"), 3.4), first_blood_rate=_num(d, ("first_blood_rate",), 0.50),
        first_to_5_kills_rate=_num(d, ("first_to_5_kills_rate",), 0.50), first_to_10_kills_rate=_num(d, ("first_to_10_kills_rate",), 0.50),
        avg_game_duration_min=_num(d, ("avg_game_duration_min",), 31.5), support_avg_kills=_num(d, ("support_avg_kills",), 0.85),
        max_player_kills_avg=_num(d, ("max_player_kills_avg",), 6.8), max_player_deaths_avg=_num(d, ("max_player_deaths_avg",), 5.2),
        roster_continuity=roster_cont, players=players,
        role_kill_shares=_coerce_role_shares(d.get("role_kill_shares"), (0.21, 0.22, 0.27, 0.25, 0.05)),
        role_death_shares=_coerce_role_shares(d.get("role_death_shares"), (0.21, 0.21, 0.18, 0.17, 0.23)),
        patch_version=str(d.get("patch_version") or ""), patch_games_count=_int_val(d, ("patch_games_count",), 0),
        in_tournament_games=_int_val(d, ("in_tournament_games",), 0), region_code=str(d.get("region_code") or ""),
        region_elo_offset=_num(d, ("region_elo_offset",), 0.0),
        champion_pool_depth=max(0.2, min(1.0, _num(d, ("champion_pool_depth",), 0.55))),
        support_kill_aggression=max(0.5, min(1.8, _num(d, ("support_kill_aggression",), 1.0))),
        early_agency_score=max(0.0, min(1.0, _num(d, ("early_agency_score",), 0.50))),
        avg_dragons_for=_num(d, ("avg_dragons_for",), 2.15), avg_dragons_against=_num(d, ("avg_dragons_against",), 2.15),
        first_dragon_rate=_num(d, ("first_dragon_rate",), 0.50), avg_barons_for=_num(d, ("avg_barons_for",), 0.65),
        avg_barons_against=_num(d, ("avg_barons_against",), 0.65), first_baron_rate=_num(d, ("first_baron_rate",), 0.50),
        avg_towers_for=_num(d, ("avg_towers_for",), 6.2), avg_towers_against=_num(d, ("avg_towers_against",), 6.2),
        first_tower_rate=_num(d, ("first_tower_rate",), 0.50), rest_hours=_try_float(d.get("rest_hours")),
        maps_played_last_72h=_int_val(d, ("maps_played_last_72h",), 0), is_marquee_brand=bool(d.get("is_marquee_brand", False)),
        top_champions=[str(c).strip() for c in (d.get("top_champions") or []) if str(c).strip()],
        global_elo=_opt_num(d, ("global_elo",)), global_rd=_opt_num(d, ("global_rd",)),
        global_games_rated=_int_val(d, ("global_games_rated", "games_rated"), 0),
        win_rate_ahead_15=_opt_num(d, ("win_rate_ahead_15",)),
        comeback_rate_behind_15=_opt_num(d, ("comeback_rate_behind_15",)),
        avg_gd15=_opt_num(d, ("avg_gd15", "gd15_avg")), avg_gd10=_opt_num(d, ("avg_gd10",)),
        avg_xpd15=_opt_num(d, ("avg_xpd15",)), avg_csd15=_opt_num(d, ("avg_csd15",)),
        first_herald_rate=_opt_num(d, ("first_herald_rate",)), avg_void_grubs=_opt_num(d, ("avg_void_grubs",)),
        avg_turret_plates=_opt_num(d, ("avg_turret_plates",)),
        avg_inhibitors_for=_opt_num(d, ("avg_inhibitors_for",)),
        avg_inhibitors_against=_opt_num(d, ("avg_inhibitors_against",)),
        avg_elemental_drakes=_opt_num(d, ("avg_elemental_drakes",)), avg_elders=_opt_num(d, ("avg_elders",)),
        early_stats_source=str(d.get("early_stats_source") or "proxy"),
        kills_at_10_for=_opt_num(d, ("kills_at_10_for",)), deaths_at_10_avg=_opt_num(d, ("deaths_at_10_avg",)),
        kills_at_15_for=_opt_num(d, ("kills_at_15_for",)), deaths_at_15_avg=_opt_num(d, ("deaths_at_15_avg",)),
        lane_gd15_by_role=_coerce_float_map(d.get("lane_gd15_by_role")),
        role_damage_shares=_coerce_opt_role_shares(d.get("role_damage_shares")),
        recent_games=_coerce_recent_games(d.get("recent_games"), limit=12),
    )
