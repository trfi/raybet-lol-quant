"""TypeSafe Jev state, typed questions, cache key quantization, and usage accounting helpers."""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext, TeamQuantitativeStats
from backend.engine.series_models import logit, sigmoid
from backend.engine.usage_tracker import AiUsageEvent, emit_usage_event, estimate_usage_cost, extract_api_reported_cost

_RATE_TELEMETRY_KEYS = (
    "win_rate_ahead_15", "early_agency_score", "first_blood_rate",
    "first_tower_rate", "first_dragon_rate", "first_herald_rate",
)


def _quantize(val: float, step: float) -> float:
    return round(round(float(val) / step) * step, 4)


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
    return q


def quantize_lane_diff(raw: Any) -> dict[str, float]:
    return {str(k): _quantize(float(v), 250.0) for k, v in raw.items() if v is not None} if isinstance(raw, dict) else {}


async def record_jev_usage(
    body: dict[str, Any], headers: Any, model: str, call_type: str, match_id: str, q_count: int, latency_ms: int,
) -> None:
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    in_tok, out_tok = int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    tot_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
    cost_usd, cost_src = estimate_usage_cost("jev", model, in_tok, out_tok, api_cost_usd=extract_api_reported_cost(body, headers))
    await emit_usage_event(AiUsageEvent(
        provider="jev", model=model, call_type=call_type, match_id=match_id,  # type: ignore[arg-type]
        input_tokens=in_tok, output_tokens=out_tok, total_tokens=tot_tok,
        question_count=q_count, cost_usd=cost_usd, cost_source=cost_src, latency_ms=latency_ms,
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
    return {
        "name": name, "games": team.sample_games, "elo": round(eff_elo, 1),
        "wr": round(team.recent_win_rate, 3), "avg_kills": round(team.avg_total_kills, 2),
        "champion_pool_depth": round(team.champion_pool_depth, 3), "rest_hours": team.rest_hours,
        **build_team_early_telemetry(team),
    }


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


def _build_jev_questions(match: EngineMatchInput, markets: list[dict[str, Any]]) -> dict[str, Any]:
    questions: dict[str, Any] = {
        "data_edge_reliability": {
            "type": "score",
            "instructions": "Evaluate how reliable statistical probability deviations from de-vigged market odds are for this match.",
            "criteria": [
                "Showmatch or near-zero sample; anchor tightly to de-vigged market probabilities",
                "Low sample (<8 pro games) or day-1 new patch; apply strong shrinkage toward market",
                "Moderate sample (8-20 pro games); blend quantitative model and market",
                "High sample (>20 pro games in mature tournament patch); trust quantitative signals",
            ],
        }
    }
    for m in markets:
        q_key, labels = f"m_{m['market_id']}", m["labels"]
        if len(labels) == 2:
            questions[q_key] = {
                "type": "noul",
                "instructions": (
                    f"In {match.team_a} vs {match.team_b} ({m['round_label']} - {m['market_name']}), "
                    f"will '{labels[0]}' beat '{labels[1]}'? Anchor conservatively between devig_p and stat_p "
                    "without double-counting team stats already priced into stat_p."
                ),
            }
        elif 2 < len(labels) <= 12:
            questions[q_key] = {
                "type": "choice",
                "instructions": (
                    f"Which outcome wins {m['round_label']} {m['market_name']} in {match.team_a} vs {match.team_b}? "
                    "Anchor conservatively between devig_p and stat_p."
                ),
                "criteria": {lbl: f"Outcome {lbl}" for lbl in labels},
            }
    return questions


def calibrate_jev_market_probs(
    raw_probs: list[float], devig_probs: list[float] | None, stat_probs: list[float] | None,
    *, eff_reliability: float = 1.0, max_overshoot_log_odds: float = 0.12,
) -> list[float]:
    n = len(raw_probs)
    if n < 2 or not devig_probs or not stat_probs or len(devig_probs) != n or len(stat_probs) != n:
        tot = sum(raw_probs) or 1.0
        return [p / tot for p in raw_probs]
    margin = max(0.02, max_overshoot_log_odds * max(0.25, min(1.0, float(eff_reliability))))

    def _damp(p_raw: float, p_mkt: float, p_stat: float) -> float:
        lo_raw, lo_mkt, lo_stat = logit(p_raw), logit(p_mkt), logit(p_stat)
        lo_low, lo_high = min(lo_mkt, lo_stat), max(lo_mkt, lo_stat)
        if lo_raw > lo_high:
            return lo_high + margin * math.tanh((lo_raw - lo_high) / (2.0 * margin))
        if lo_raw < lo_low:
            return lo_low - margin * math.tanh((lo_low - lo_raw) / (2.0 * margin))
        return lo_raw

    if n == 2:
        p0 = min(0.99, max(0.01, sigmoid(_damp(raw_probs[0], devig_probs[0], stat_probs[0]))))
        return [p0, 1.0 - p0]
    cal = [sigmoid(_damp(pr, pm, ps)) for pr, pm, ps in zip(raw_probs, devig_probs, stat_probs)]
    tot = sum(cal) or 1.0
    return [v / tot for v in cal]
