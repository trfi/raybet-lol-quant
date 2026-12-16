"""Gemini Decision 2 state builders, quantized cache keys, and usage accounting helpers."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.engine.jev_questions import _build_jev_questions, calibrate_jev_market_probs
from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext, TeamQuantitativeStats
from backend.engine.usage_tracker import AiUsageEvent, emit_usage_event, estimate_usage_cost, extract_api_reported_cost

_RATE_TELEMETRY_KEYS = (
    "win_rate_ahead_15", "early_agency_score", "first_blood_rate",
    "first_tower_rate", "first_dragon_rate", "first_herald_rate", "roster_continuity",
)


def _quantize(val: float, step: float) -> float:
    return round(round(float(val) / step) * step, 4)


def _bucket_rest_hours(val: Any) -> str | None:
    try:
        h = float(val) if val is not None else None
    except (TypeError, ValueError):
        return None
    if h is None:
        return None
    return "<36h" if h < 36.0 else ("36_72h" if h < 72.0 else ("72h_14d" if h < 336.0 else ">=14d"))


def _bucket_maps_72h(val: Any) -> str:
    try:
        n = int(val or 0)
    except (TypeError, ValueError):
        n = 0
    return "0_1" if n <= 1 else ("2_3" if n <= 3 else "4+")


def extract_top_meta_champions(ctx: MatchQuantitativeContext, limit: int = 5) -> list[str]:
    cm, out = ctx.champion_meta or {}, []
    for bucket in ("top_picks", "top_bans"):
        for item in cm.get(bucket) or []:
            nm = str(item.get("champion") or item.get("name") or "").strip() if isinstance(item, dict) else str(item or "").strip()
            if nm and nm not in out:
                out.append(nm)
                if len(out) >= limit:
                    return out
    return out


def build_team_early_telemetry(team: TeamQuantitativeStats) -> dict[str, Any]:
    return {
        "global_elo": round(team.global_elo, 1) if team.global_elo is not None else None,
        "global_rd": round(team.global_rd, 1) if team.global_rd is not None else None,
        "gd15_avg": round(team.avg_gd15, 1) if team.avg_gd15 is not None else None,
        "win_rate_ahead_15": round(team.win_rate_ahead_15, 3) if team.win_rate_ahead_15 is not None else None,
        "early_agency_score": round(team.early_agency_score, 3),
        "avg_duration_min": round(team.avg_game_duration_min, 1),
        "first_blood_rate": round(team.first_blood_rate, 3),
        "first_tower_rate": round(team.first_tower_rate, 3),
        "first_dragon_rate": round(team.first_dragon_rate, 3),
        "first_herald_rate": round(team.first_herald_rate, 3) if team.first_herald_rate is not None else None,
        "early_stats_source": team.early_stats_source,
    }


def quantize_team_telemetry(d: dict[str, Any]) -> dict[str, Any]:
    q = dict(d)
    for k, step in (("elo", 10.0), ("global_elo", 10.0), ("global_rd", 5.0), ("gd15_avg", 250.0), ("avg_duration_min", 0.5)):
        if q.get(k) is not None:
            q[k] = _quantize(float(q[k]), step)
    for key in _RATE_TELEMETRY_KEYS:
        if q.get(key) is not None:
            q[key] = _quantize(float(q[key]), 0.02)
    if "rest_hours" in q:
        q["rest_hours"] = _bucket_rest_hours(q.get("rest_hours"))
    if "maps_played_last_72h" in q:
        q["maps_played_last_72h"] = _bucket_maps_72h(q.get("maps_played_last_72h"))
    if isinstance(q.get("recent_games"), list):
        q["recent_games"] = [
            (str(g.get("date") or ""), str(g.get("opponent") or ""), str(g.get("side") or ""),
             bool(g.get("won", False)), int(g.get("kills_for") or 0), int(g.get("kills_against") or 0),
             g.get("gd15") is not None, len(g.get("picks") or []))
            for g in q["recent_games"] if isinstance(g, dict)
        ]
    return q


def quantize_lane_diff(raw: Any) -> dict[str, float]:
    return {str(k): _quantize(float(v), 250.0) for k, v in raw.items() if v is not None} if isinstance(raw, dict) else {}


def _compact_recent_games(raw_games: list[dict[str, Any]], limit: int = 12) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for g in (raw_games or [])[:limit]:
        if not isinstance(g, dict):
            continue
        item = {k: v for k, v in g.items() if v is not None and v != "" and v != []}
        if item:
            out.append(item)
    return out


async def record_jev_usage(
    body: dict[str, Any], headers: Any, model: str, call_type: str, match_id: str, q_count: int, latency_ms: int,
) -> None:
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    if not usage and isinstance(body.get("usageMetadata"), dict):
        usage = body["usageMetadata"]
    in_tok = int(usage.get("total_input_tokens") or usage.get("input_tokens") or usage.get("inputTokenCount") or 0)
    out_tok = int(usage.get("total_output_tokens") or usage.get("output_tokens") or usage.get("outputTokenCount") or 0)
    cached_tok = int(usage.get("total_cached_tokens") or usage.get("cached_input_tokens") or 0)
    tot_tok = int(usage.get("total_tokens") or usage.get("totalTokenCount") or (in_tok + out_tok))
    cost_usd, cost_src = estimate_usage_cost(
        "jev", model, in_tok, out_tok, cached_input_tokens=cached_tok, api_cost_usd=extract_api_reported_cost(body, headers)
    )
    await emit_usage_event(AiUsageEvent(
        provider="jev", model=model, call_type=call_type, match_id=match_id,  # type: ignore[arg-type]
        input_tokens=in_tok, output_tokens=out_tok, total_tokens=tot_tok,
        cached_input_tokens=cached_tok, question_count=q_count,
        cost_usd=cost_usd, cost_source=cost_src, latency_ms=latency_ms,
    ))


def _build_jev_cache_key(model: str, state: dict[str, Any], questions: dict[str, Any]) -> str:
    q_markets = [
        {
            **m,
            "eff_reliability": _quantize(float(m.get("eff_reliability", state.get("data_reliability", 0.0))), 0.02),
            "devig_p": [_quantize(x, 0.02) for x in m.get("devig_p", [])],
            "stat_p": [_quantize(x, 0.02) for x in m.get("stat_p", [])],
        }
        for m in state.get("markets", [])
    ]
    q_state = {**state, "data_reliability": _quantize(float(state.get("data_reliability", 0.0)), 0.02), "markets": q_markets}
    if state.get("prop_reliability") is not None:
        q_state["prop_reliability"] = _quantize(float(state["prop_reliability"]), 0.02)
    for tk in ("team_a", "team_b"):
        if isinstance(state.get(tk), dict):
            q_state[tk] = quantize_team_telemetry(state[tk])
    if isinstance(state.get("lane_diff_at_15"), dict):
        q_state["lane_diff_at_15"] = quantize_lane_diff(state["lane_diff_at_15"])
    return hashlib.sha256(json.dumps({"m": model, "s": q_state, "q": questions}, sort_keys=True).encode("utf-8")).hexdigest()


def _jev_team_block(name: str, team: TeamQuantitativeStats) -> dict[str, Any]:
    eff_elo = team.global_elo if (team.global_elo is not None and team.global_games_rated >= 5) else team.elo
    block: dict[str, Any] = {
        "name": name, "games": team.sample_games, "elo": round(eff_elo, 1),
        "wr": round(team.recent_win_rate, 3), "avg_kills": round(team.avg_total_kills, 2),
        "champion_pool_depth": round(team.champion_pool_depth, 3), "rest_hours": team.rest_hours,
        "maps_played_last_72h": team.maps_played_last_72h, "roster_continuity": round(team.roster_continuity, 3),
        **build_team_early_telemetry(team),
    }
    if recent := _compact_recent_games(team.recent_games, limit=12):
        block["recent_games"] = recent
    return block


def _build_jev_state(match: EngineMatchInput, ctx: MatchQuantitativeContext, markets: list[dict[str, Any]]) -> dict[str, Any]:
    main_rel = ctx.data_reliability or 0.0
    prop_rel = ctx.prop_reliability if ctx.prop_reliability is not None else main_rel
    bo_str = "OUTRIGHT" if (match.is_outright or match.bo_format == 0) else f"BO{match.bo_format}"
    state: dict[str, Any] = {
        "match": f"{match.team_a} vs {match.team_b}", "tournament": match.tournament, "bo_format": bo_str,
        "tournament_patch": ctx.tournament_patch, "tournament_stage": ctx.tournament_stage,
        "is_fearless_draft": ctx.is_fearless_draft, "is_showmatch_or_thin_sample": ctx.is_showmatch or main_rel < 0.25,
        "data_reliability": round(main_rel, 3), "prop_reliability": round(prop_rel, 3),
        "top_meta_champions": extract_top_meta_champions(ctx),
        "team_a": _jev_team_block(match.team_a, ctx.team_a),
        "team_b": _jev_team_block(match.team_b, ctx.team_b),
        "h2h": ctx.h2h.model_dump(),
        "markets": [
            {
                "id": m["market_id"], "category": m.get("market_category", "main"),
                "eff_reliability": round(float(m.get("eff_reliability", main_rel)), 3),
                "round": m["round_label"], "market": m["market_name"], "options": m["labels"],
                "devig_p": [round(x, 4) for x in m["devig_probs"]], "stat_p": [round(x, 4) for x in m["stat_probs"]],
            }
            for m in markets
        ],
    }
    if ctx.lane_diff_at_15:
        state["lane_diff_at_15"] = {k: round(float(v), 1) for k, v in ctx.lane_diff_at_15.items()}
    return state


__all__ = [
    "_build_jev_cache_key", "_build_jev_questions", "_build_jev_state",
    "build_team_early_telemetry", "calibrate_jev_market_probs", "extract_top_meta_champions",
    "quantize_lane_diff", "quantize_team_telemetry", "record_jev_usage",
]
