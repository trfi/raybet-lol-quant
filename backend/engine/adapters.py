"""Flexible adapters normalizing Raybet match payloads and LoL historical contexts."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
import re
from typing import Any

from backend.engine.meta_reliability import finalize_reliability
from backend.engine.schemas import (
    EngineMarketInput, EngineMatchInput, EngineSelectionInput,
    H2HSummary, MatchQuantitativeContext, PlayerRoleStats, TeamQuantitativeStats,
)


def _to_dict(obj: Any) -> dict[str, Any]:
    if obj is None or isinstance(obj, dict):
        return obj or {}
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return asdict(obj) if is_dataclass(obj) else {k: getattr(obj, k) for k in dir(obj) if not k.startswith("_") and not callable(getattr(obj, k))}


def _try_float(v: Any) -> float | None:
    try:
        return None if (v is None or v == "") else float(v)
    except (TypeError, ValueError):
        return None


def _num(d: dict[str, Any], keys: tuple[str, ...], default: float) -> float:
    return next((v for k in keys if (v := _try_float(d.get(k))) is not None), default)


def _int_val(d: dict[str, Any], keys: tuple[str, ...], default: int = 0) -> int:
    return next((int(v) for k in keys if (v := _try_float(d.get(k))) is not None), default)


def _parse_bo(val: Any) -> tuple[int, bool]:
    if val is None or val == "":
        return 3, False
    if isinstance(val, int) and not isinstance(val, bool):
        return (0, True) if val == 0 else ((val if val in {1, 2, 3, 5} else 3), False)
    s = str(val).strip().upper()
    if s == "0" or "OUTRIGHT" in s or "CHUNG" in s:
        return 0, True
    m = re.search(r"([1235])", s)
    return (int(m.group(1)), False) if m else (3, False)


def coerce_match_input(raw_match: Any) -> EngineMatchInput:
    if isinstance(raw_match, EngineMatchInput):
        return raw_match
    d = _to_dict(raw_match)
    ta = d.get("team_a") or d.get("team_home") or d.get("home_team") or ""
    tb = d.get("team_b") or d.get("team_away") or d.get("away_team") or ""
    ta = (ta.get("name") or ta.get("team_name") or "") if isinstance(ta, dict) else ta
    tb = (tb.get("name") or tb.get("team_name") or "") if isinstance(tb, dict) else tb

    raw_markets = list(d.get("markets") or [])
    for r_block in d.get("rounds") or []:
        rd = _to_dict(r_block)
        rlbl = rd.get("round_label") or rd.get("name") or "Toàn trận"
        for m in rd.get("markets") or []:
            md = dict(_to_dict(m))
            md.setdefault("round_label", rlbl)
            raw_markets.append(md)

    markets_out: list[EngineMarketInput] = []
    for idx, m in enumerate(raw_markets):
        md = _to_dict(m)
        sels_out = [
            EngineSelectionInput(
                selection_id=str(sd.get("selection_id") or sd.get("id") or f"sel_{idx}_{s_idx}"),
                name=str(sd.get("name") or sd.get("name_vi") or sd.get("selection_name") or ""),
                decimal_odds=odds_val, line=_try_float(sd.get("line") if sd.get("line") is not None else sd.get("handicap")),
                side=str(sd.get("side") or ""), min_stake_k=float(sd.get("min_stake_k") or sd.get("min_bet") or 10.0),
                max_stake_k=float(sd.get("max_stake_k") or sd.get("max_bet") or 3333.0),
                is_suspended=bool(sd.get("is_suspended") or sd.get("suspended") or False),
            )
            for s_idx, s in enumerate(md.get("selections") or md.get("outcomes") or md.get("odds") or [])
            if (odds_val := float((sd := _to_dict(s)).get("decimal_odds") or sd.get("odds") or sd.get("price") or 0.0)) > 1.0
        ]
        if sels_out:
            markets_out.append(EngineMarketInput(
                market_id=str(md.get("market_id") or md.get("id") or f"mkt_{idx}"),
                round_label=str(md.get("round_label") or md.get("round") or "Toàn trận"),
                market_name=str(md.get("market_name") or md.get("market_name_vi") or md.get("name") or ""),
                raw_market_type=str(md.get("raw_market_type") or md.get("market_type") or ""),
                is_suspended=bool(md.get("is_suspended") or md.get("suspended") or False), selections=sels_out,
            ))

    bo_raw = next((d[k] for k in ("bo_format", "bo_type", "bo") if k in d and d[k] is not None and d[k] != ""), None)
    bo_num, is_out = _parse_bo(bo_raw)
    is_out = bool(is_out or d.get("is_outright"))
    return EngineMatchInput(
        match_id=str(d.get("match_id") or d.get("id") or "unknown"),
        tournament=str(d.get("tournament") or d.get("tournament_name") or d.get("league_name") or ""),
        bo_format=0 if is_out and bo_raw is None else bo_num, is_outright=is_out,
        start_time=d.get("start_time"), team_a=str(ta), team_b=str(tb),
        team_a_side_map1=str(d.get("team_a_side_map1") or "blue"), side_confirmed=bool(d.get("side_confirmed", False)),
        status=str(d.get("status") or "pre_match"), markets=markets_out,
    )


def coerce_quant_context(raw_ctx: Any, match: EngineMatchInput) -> MatchQuantitativeContext:
    if not isinstance(raw_ctx, MatchQuantitativeContext):
        d, comp = _to_dict(raw_ctx), _to_dict(_to_dict(raw_ctx).get("team_comparison"))
        ta = _coerce_team(_to_dict(d.get("team_a") or d.get("home_team") or comp.get("team_a")), match.team_a, d.get("sample_games_a"))
        tb = _coerce_team(_to_dict(d.get("team_b") or d.get("away_team") or comp.get("team_b")), match.team_b, d.get("sample_games_b"))
        h2h_d = _to_dict(d.get("h2h"))
        avg_hk = _try_float(h2h_d.get("avg_total_kills"))
        h2h = H2HSummary(
            total_maps=_int_val(h2h_d, ("total_maps", "total_games", "total_matches")),
            team_a_map_wins=_int_val(h2h_d, ("team_a_map_wins", "team_a_game_wins", "team_a_wins")),
            team_b_map_wins=_int_val(h2h_d, ("team_b_map_wins", "team_b_game_wins", "team_b_wins")),
            avg_total_kills=avg_hk if (avg_hk and avg_hk > 0) else None,
        )
        res_a, res_b = _to_dict(d.get("team_a_resolution")), _to_dict(d.get("team_b_resolution"))
        showmatch = bool(d.get("is_showmatch") or res_a.get("is_showmatch_or_amateur") or res_b.get("is_showmatch_or_amateur"))
        rel_in = rv if (rv := _try_float(d.get("data_reliability") if d.get("data_reliability") is not None else d.get("confidence_score"))) is not None and rv > 0.0 else None
        prop_in = pv if (pv := _try_float(d.get("prop_reliability"))) is not None and pv > 0.0 else None
        tm, cm = _to_dict(d.get("tournament_meta")), _to_dict(d.get("champion_meta"))
        raw_ctx = MatchQuantitativeContext(
            team_a=ta, team_b=tb, h2h=h2h, data_reliability=rel_in, prop_reliability=prop_in,
            tournament_patch=str(tm.get("patch_version") or d.get("tournament_patch") or ""),
            tournament_stage=str(tm.get("stage") or d.get("tournament_stage") or ""),
            is_fearless_draft=bool(tm["is_fearless_draft"]) if tm.get("is_fearless_draft") is not None else bool(d.get("is_fearless_draft", False)),
            tournament_games_played=_int_val(tm, ("games_played",), _int_val(d, ("tournament_games_played",), 0)),
            tournament_meta=tm, champion_meta=cm, is_showmatch=showmatch, warnings=list(d.get("warnings") or []),
        )
    return finalize_reliability(raw_ctx, match.tournament, bo_format=match.bo_format, is_outright=match.is_outright)


def _coerce_team(d: dict[str, Any], default_name: str, fallback_sample: Any) -> TeamQuantitativeStats:
    games = int(d.get("sample_games") or d.get("games_played") or d.get("games") or fallback_sample or 0)
    players = [
        PlayerRoleStats(
            player_name=str((pd := _to_dict(p)).get("player_name") or ""), team=str(pd.get("team") or default_name),
            role=str(pd.get("role") or "MID"), games=int(pd.get("games") or 0), avg_kills=_num(pd, ("avg_kills",), 3.0),
            var_kills=_num(pd, ("var_kills",), sk * sk if (sk := float(pd.get("std_kills") or 0.0)) > 0 else 5.5),
            avg_deaths=_num(pd, ("avg_deaths",), 2.8),
            var_deaths=_num(pd, ("var_deaths",), sd * sd if (sd := float(pd.get("std_deaths") or 0.0)) > 0 else 4.5),
            kill_share_pct=_num(pd, ("kill_share_pct",), 20.0),
        )
        for p in (d.get("players") or d.get("active_roster") or [])
    ]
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
    )


def _coerce_role_shares(raw: Any, default: tuple[float, ...]) -> list[float]:
    if isinstance(raw, (list, tuple)) and len(raw) == 5:
        vals = [max(0.005, float(v)) for v in raw if _try_float(v) is not None]
        if len(vals) == 5 and (tot := sum(vals)) > 0:
            return [round(v / tot, 4) for v in vals]
    return list(default)
