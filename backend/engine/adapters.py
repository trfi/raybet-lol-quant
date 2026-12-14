"""Flexible adapters normalizing Raybet match payloads and LoL historical contexts."""
from __future__ import annotations

import re
from typing import Any

from backend.engine.adapters_team import (
    _coerce_float_map,
    _coerce_role_shares,
    _coerce_team,
    _int_val,
    _num,
    _to_dict,
    _try_float,
)
from backend.engine.meta_reliability import finalize_reliability
from backend.engine.schemas import (
    EngineMarketInput,
    EngineMatchInput,
    EngineSelectionInput,
    H2HSummary,
    MatchQuantitativeContext,
)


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
        lane_diff = _coerce_float_map(d.get("lane_diff_at_15"))
        if not lane_diff and ta.lane_gd15_by_role and tb.lane_gd15_by_role:
            lane_diff = {
                r: round(ta.lane_gd15_by_role[r] - tb.lane_gd15_by_role[r], 2)
                for r in ta.lane_gd15_by_role if r in tb.lane_gd15_by_role
            }
        raw_ctx = MatchQuantitativeContext(
            team_a=ta, team_b=tb, h2h=h2h, data_reliability=rel_in, prop_reliability=prop_in,
            tournament_patch=str(tm.get("patch_version") or d.get("tournament_patch") or ""),
            tournament_stage=str(tm.get("stage") or d.get("tournament_stage") or ""),
            is_fearless_draft=bool(tm["is_fearless_draft"]) if tm.get("is_fearless_draft") is not None else bool(d.get("is_fearless_draft", False)),
            tournament_games_played=_int_val(tm, ("games_played",), _int_val(d, ("tournament_games_played",), 0)),
            tournament_meta=tm, champion_meta=cm, is_showmatch=showmatch,
            lane_diff_at_15=lane_diff, warnings=list(d.get("warnings") or []),
        )
    return finalize_reliability(raw_ctx, match.tournament, bo_format=match.bo_format, is_outright=match.is_outright)


__all__ = [
    "_coerce_role_shares", "_coerce_team", "_int_val", "_num", "_to_dict", "_try_float",
    "coerce_match_input", "coerce_quant_context", "finalize_reliability",
]
