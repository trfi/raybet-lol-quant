"""Flexible adapters normalizing Raybet match payloads and LoL historical contexts."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
import re
from typing import Any

from backend.engine.schemas import (
    EngineMarketInput,
    EngineMatchInput,
    EngineSelectionInput,
    H2HSummary,
    MatchQuantitativeContext,
    PlayerRoleStats,
    TeamQuantitativeStats,
)

_SHOWMATCH_PAT = re.compile(
    r"(caster|host|showmatch|all[- ]?star|charity|streamer|celebrity|influencer|fun\s*cup)",
    re.IGNORECASE,
)


def _to_dict(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    if is_dataclass(obj):
        return asdict(obj)
    return {k: getattr(obj, k) for k in dir(obj) if not k.startswith("_") and not callable(getattr(obj, k))}


def _parse_bo(val: Any) -> int:
    if isinstance(val, int) and val in {1, 2, 3, 5}:
        return val
    s = str(val or "BO3").upper()
    m = re.search(r"([1235])", s)
    return int(m.group(1)) if m else 3


def coerce_match_input(raw_match: Any) -> EngineMatchInput:
    if isinstance(raw_match, EngineMatchInput):
        return raw_match
    d = _to_dict(raw_match)
    ta = d.get("team_a") or d.get("team_home") or d.get("home_team") or ""
    tb = d.get("team_b") or d.get("team_away") or d.get("away_team") or ""
    if isinstance(ta, dict):
        ta = ta.get("name") or ta.get("team_name") or ""
    if isinstance(tb, dict):
        tb = tb.get("name") or tb.get("team_name") or ""

    markets_out: list[EngineMarketInput] = []
    raw_markets = list(d.get("markets") or [])
    for r_block in d.get("rounds") or []:
        rd = _to_dict(r_block)
        rlbl = rd.get("round_label") or rd.get("name") or "Toàn trận"
        for m in rd.get("markets") or []:
            md = dict(_to_dict(m))
            md.setdefault("round_label", rlbl)
            raw_markets.append(md)

    for idx, m in enumerate(raw_markets):
        md = _to_dict(m)
        sels_out: list[EngineSelectionInput] = []
        for s_idx, s in enumerate(md.get("selections") or md.get("outcomes") or md.get("odds") or []):
            sd = _to_dict(s)
            odds_val = float(sd.get("decimal_odds") or sd.get("odds") or sd.get("price") or 0.0)
            if odds_val <= 1.0:
                continue
            line_raw = sd.get("line") if sd.get("line") is not None else sd.get("handicap")
            line_val = _try_float(line_raw)
            sels_out.append(
                EngineSelectionInput(
                    selection_id=str(sd.get("selection_id") or sd.get("id") or f"sel_{idx}_{s_idx}"),
                    name=str(sd.get("name") or sd.get("name_vi") or sd.get("selection_name") or ""),
                    decimal_odds=odds_val,
                    line=line_val,
                    side=str(sd.get("side") or ""),
                    min_stake_k=float(sd.get("min_stake_k") or sd.get("min_bet") or 10.0),
                    max_stake_k=float(sd.get("max_stake_k") or sd.get("max_bet") or 3333.0),
                    is_suspended=bool(sd.get("is_suspended") or sd.get("suspended") or False),
                )
            )
        if not sels_out:
            continue
        markets_out.append(
            EngineMarketInput(
                market_id=str(md.get("market_id") or md.get("id") or f"mkt_{idx}"),
                round_label=str(md.get("round_label") or md.get("round") or "Toàn trận"),
                market_name=str(md.get("market_name") or md.get("market_name_vi") or md.get("name") or ""),
                raw_market_type=str(md.get("raw_market_type") or md.get("market_type") or ""),
                is_suspended=bool(md.get("is_suspended") or md.get("suspended") or False),
                selections=sels_out,
            )
        )

    return EngineMatchInput(
        match_id=str(d.get("match_id") or d.get("id") or "unknown"),
        tournament=str(d.get("tournament") or d.get("tournament_name") or d.get("league_name") or ""),
        bo_format=_parse_bo(d.get("bo_format") or d.get("bo_type") or d.get("bo")),
        start_time=d.get("start_time"),
        team_a=str(ta),
        team_b=str(tb),
        team_a_side_map1=str(d.get("team_a_side_map1") or "blue"),
        status=str(d.get("status") or "pre_match"),
        markets=markets_out,
    )


def coerce_quant_context(raw_ctx: Any, match: EngineMatchInput) -> MatchQuantitativeContext:
    if isinstance(raw_ctx, MatchQuantitativeContext):
        ctx = raw_ctx
    else:
        d = _to_dict(raw_ctx)
        comp = _to_dict(d.get("team_comparison"))
        ta_d = _to_dict(d.get("team_a") or d.get("home_team") or comp.get("team_a"))
        tb_d = _to_dict(d.get("team_b") or d.get("away_team") or comp.get("team_b"))
        ta = _coerce_team(ta_d, match.team_a, d.get("sample_games_a"))
        tb = _coerce_team(tb_d, match.team_b, d.get("sample_games_b"))
        h2h_d = _to_dict(d.get("h2h"))
        tot_maps = int(h2h_d.get("total_maps") or h2h_d.get("total_games") or h2h_d.get("total_matches") or 0)
        wins_a = int(h2h_d.get("team_a_map_wins") or h2h_d.get("team_a_game_wins") or h2h_d.get("team_a_wins") or 0)
        wins_b = int(h2h_d.get("team_b_map_wins") or h2h_d.get("team_b_game_wins") or h2h_d.get("team_b_wins") or 0)
        avg_hk = _try_float(h2h_d.get("avg_total_kills"))
        h2h = H2HSummary(
            total_maps=tot_maps,
            team_a_map_wins=wins_a,
            team_b_map_wins=wins_b,
            avg_total_kills=avg_hk if (avg_hk and avg_hk > 0) else None,
        )
        res_a, res_b = _to_dict(d.get("team_a_resolution")), _to_dict(d.get("team_b_resolution"))
        showmatch_hint = bool(d.get("is_showmatch") or res_a.get("is_showmatch_or_amateur") or res_b.get("is_showmatch_or_amateur"))
        rel_in = _try_float(d.get("data_reliability") if d.get("data_reliability") is not None else d.get("confidence_score"))
        ctx = MatchQuantitativeContext(team_a=ta, team_b=tb, h2h=h2h, data_reliability=rel_in, is_showmatch=showmatch_hint, warnings=list(d.get("warnings") or []))
    return finalize_reliability(ctx, match.tournament)


def finalize_reliability(ctx: MatchQuantitativeContext, tournament: str = "") -> MatchQuantitativeContext:
    na = ctx.team_a.effective_sample_size or float(ctx.team_a.sample_games)
    nb = ctx.team_b.effective_sample_size or float(ctx.team_b.sample_games)
    is_caster_or_showmatch = bool(_SHOWMATCH_PAT.search(tournament))
    showmatch_flag = ctx.is_showmatch or is_caster_or_showmatch
    computed = (min(na, nb) / (min(na, nb) + 14.0)) * 0.7 + ((na + nb) / (na + nb + 28.0)) * 0.3
    rel = ctx.data_reliability if ctx.data_reliability is not None else computed
    if min(na, nb) == 0 and (na + nb) < 4:
        rel = min(rel, 0.12)
    if is_caster_or_showmatch or (showmatch_flag and min(na, nb) < 5):
        rel = min(rel, 0.16)
    warnings = list(ctx.warnings)
    team_a = ctx.team_a
    team_b = ctx.team_b
    for is_a, team in ((True, team_a), (False, team_b)):
        if team.roster_continuity < 0.70:
            has_warn = any(
                "đội hình" in w.lower() and (team.team_name.lower() in w.lower() or "biến động lớn" in w.lower())
                for w in warnings
            )
            if not has_warn:
                mult = max(0.55, 0.55 + 0.45 * (team.roster_continuity / 0.70))
                rel *= mult
                warnings.append(
                    f"{team.team_name}: Đội hình có biến động lớn gần đây (độ ổn định đội hình {team.roster_continuity:.0%}), giảm độ tin cậy mô hình."
                )
                inflated_rd = round(min(260.0, team.glicko_rd * (1.0 + (0.70 - team.roster_continuity) * 1.5)), 1)
                if is_a:
                    team_a = team.model_copy(update={"glicko_rd": inflated_rd})
                else:
                    team_b = team.model_copy(update={"glicko_rd": inflated_rd})

    if (showmatch_flag or rel < 0.25) and not any("dữ liệu" in w.lower() or "showmatch" in w.lower() for w in warnings):
        warnings.append("Giải showmatch / thiếu lịch sử thi đấu chuyên nghiệp: mô hình tự động co xác suất về tỷ lệ khử biên thị trường.")
    return ctx.model_copy(
        update={
            "team_a": team_a,
            "team_b": team_b,
            "data_reliability": round(max(0.02, min(0.98, rel)), 4),
            "is_showmatch": showmatch_flag,
            "warnings": warnings,
        }
    )


def _coerce_team(d: dict[str, Any], default_name: str, fallback_sample: Any) -> TeamQuantitativeStats:
    games = int(d.get("sample_games") or d.get("games_played") or d.get("games") or fallback_sample or 0)
    raw_players = d.get("players") or d.get("active_roster") or []
    players: list[PlayerRoleStats] = []
    for p in raw_players:
        pd = _to_dict(p)
        sk = float(pd.get("std_kills") or 0.0)
        sd = float(pd.get("std_deaths") or 0.0)
        players.append(
            PlayerRoleStats(
                player_name=str(pd.get("player_name") or ""),
                team=str(pd.get("team") or default_name),
                role=str(pd.get("role") or "MID"),
                games=int(pd.get("games") or 0),
                avg_kills=float(pd.get("avg_kills") or 3.0),
                var_kills=float(pd.get("var_kills") or (sk * sk if sk > 0 else 5.5)),
                avg_deaths=float(pd.get("avg_deaths") or 2.8),
                var_deaths=float(pd.get("var_deaths") or (sd * sd if sd > 0 else 4.5)),
                kill_share_pct=float(pd.get("kill_share_pct") or 20.0),
            )
        )
    std_kf = float(d.get("std_kills_for") or 0.0)
    std_tk = float(d.get("std_total_kills") or 0.0)
    rc_raw = _try_float(d.get("roster_continuity"))
    roster_cont = max(0.2, min(1.0, rc_raw)) if rc_raw is not None else 1.0
    raw_rd = _try_float(d.get("glicko_rd"))
    base_rd = raw_rd if raw_rd is not None else (75.0 if games >= 20 else (125.0 if games >= 8 else 190.0))
    if raw_rd is None and roster_cont < 0.70:
        base_rd = min(260.0, base_rd * (1.0 + (0.70 - roster_cont) * 1.5))

    return TeamQuantitativeStats(
        team_name=str(d.get("team_name") or d.get("name") or default_name),
        canonical_name=str(d.get("canonical_name") or d.get("resolved_name") or default_name),
        league_tier=int(d.get("league_tier") or 2),
        elo=float(d.get("elo") or d.get("elo_rating") or 1500.0),
        glicko_rd=round(base_rd, 1),
        sample_games=games,
        effective_sample_size=float(d.get("effective_sample_size") or games),
        recent_win_rate=float(d.get("decayed_win_rate") or d.get("recent_win_rate") or d.get("win_rate_last_10") or d.get("win_rate") or 0.50),
        blue_side_win_rate=float(d.get("blue_side_win_rate") or d.get("blue_side_wr") or 0.525),
        red_side_win_rate=float(d.get("red_side_win_rate") or d.get("red_side_wr") or 0.475),
        avg_kills_for=float(d.get("avg_kills_for") or 13.5),
        var_kills_for=float(d.get("var_kills_for") or (std_kf * std_kf if std_kf > 0 else 28.0)),
        avg_kills_against=float(d.get("avg_kills_against") or 13.5),
        avg_total_kills=float(d.get("avg_total_kills") or 27.0),
        var_total_kills=float(d.get("var_total_kills") or (std_tk * std_tk if std_tk > 0 else 58.0)),
        pre_10m_kills_avg=float(d.get("pre_10m_kills_avg") or d.get("pre_10m_kills") or 3.4),
        first_blood_rate=float(d.get("first_blood_rate") or 0.50),
        first_to_5_kills_rate=float(d.get("first_to_5_kills_rate") or 0.50),
        first_to_10_kills_rate=float(d.get("first_to_10_kills_rate") or 0.50),
        avg_game_duration_min=float(d.get("avg_game_duration_min") or 31.5),
        support_avg_kills=float(d.get("support_avg_kills") or 0.85),
        max_player_kills_avg=float(d.get("max_player_kills_avg") or 6.8),
        max_player_deaths_avg=float(d.get("max_player_deaths_avg") or 5.2),
        roster_continuity=roster_cont,
        role_kill_shares=_coerce_role_shares(d.get("role_kill_shares"), (0.21, 0.22, 0.27, 0.25, 0.05)),
        role_death_shares=_coerce_role_shares(d.get("role_death_shares"), (0.21, 0.21, 0.18, 0.17, 0.23)),
        players=players,
    )


def _coerce_role_shares(raw: Any, default: tuple[float, ...]) -> list[float]:
    if isinstance(raw, (list, tuple)) and len(raw) == 5:
        vals = [max(0.005, float(v)) for v in raw if _try_float(v) is not None]
        if len(vals) == 5:
            tot = sum(vals)
            if tot > 0:
                return [round(v / tot, 4) for v in vals]
    return list(default)


def _try_float(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
