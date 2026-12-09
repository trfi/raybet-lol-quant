"""TypeSafe Jev state, typed questions, cache key quantization, and usage accounting helpers."""
from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext
from backend.engine.usage_tracker import AiUsageEvent, emit_usage_event, estimate_usage_cost, extract_api_reported_cost


def _quantize(val: float, step: float) -> float:
    return round(round(float(val) / step) * step, 4)


def extract_top_meta_champions(ctx: MatchQuantitativeContext, limit: int = 5) -> list[str]:
    cm = ctx.champion_meta or {}
    out: list[str] = []
    for bucket in ("top_picks", "top_bans"):
        for item in cm.get(bucket) or []:
            nm = str(item.get("champion") or item.get("name") or "").strip() if isinstance(item, dict) else str(item or "").strip()
            if nm and nm not in out:
                out.append(nm)
                if len(out) >= limit:
                    return out
    return out


async def record_jev_usage(
    body: dict[str, Any],
    headers: Any,
    model: str,
    call_type: str,
    match_id: str,
    q_count: int,
    latency_ms: int,
) -> None:
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    in_tok = int(usage.get("input_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or 0)
    tot_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
    api_cost = extract_api_reported_cost(body, headers)
    cost_usd, cost_src = estimate_usage_cost("jev", model, in_tok, out_tok, api_cost_usd=api_cost)
    await emit_usage_event(
        AiUsageEvent(
            provider="jev",
            model=model,
            call_type=call_type,  # type: ignore[arg-type]
            match_id=match_id,
            input_tokens=in_tok,
            output_tokens=out_tok,
            total_tokens=tot_tok,
            question_count=q_count,
            cost_usd=cost_usd,
            cost_source=cost_src,
            latency_ms=latency_ms,
        )
    )


def _build_jev_cache_key(model: str, state: dict[str, Any], questions: dict[str, Any]) -> str:
    q_markets = [
        {
            **m,
            "devig_p": [_quantize(x, 0.02) for x in m.get("devig_p", [])],
            "stat_p": [_quantize(x, 0.02) for x in m.get("stat_p", [])],
        }
        for m in state.get("markets", [])
    ]
    q_state = {
        **state,
        "data_reliability": _quantize(float(state.get("data_reliability", 0.0)), 0.02),
        "markets": q_markets,
    }
    if "prop_reliability" in state and state["prop_reliability"] is not None:
        q_state["prop_reliability"] = _quantize(float(state["prop_reliability"]), 0.02)
    return hashlib.sha256(json.dumps({"m": model, "s": q_state, "q": questions}, sort_keys=True).encode("utf-8")).hexdigest()


def _build_jev_state(match: EngineMatchInput, ctx: MatchQuantitativeContext, markets: list[dict[str, Any]]) -> dict[str, Any]:
    main_rel = ctx.data_reliability or 0.0
    prop_rel = ctx.prop_reliability if ctx.prop_reliability is not None else main_rel
    bo_str = "OUTRIGHT" if (match.is_outright or match.bo_format == 0) else f"BO{match.bo_format}"
    return {
        "match": f"{match.team_a} vs {match.team_b}",
        "tournament": match.tournament,
        "bo_format": bo_str,
        "tournament_patch": ctx.tournament_patch,
        "tournament_stage": ctx.tournament_stage,
        "is_fearless_draft": ctx.is_fearless_draft,
        "is_showmatch_or_thin_sample": ctx.is_showmatch or main_rel < 0.25,
        "data_reliability": round(main_rel, 3),
        "prop_reliability": round(prop_rel, 3),
        "top_meta_champions": extract_top_meta_champions(ctx),
        "team_a": {
            "name": match.team_a, "games": ctx.team_a.sample_games, "elo": round(ctx.team_a.elo, 1),
            "wr": round(ctx.team_a.recent_win_rate, 3), "avg_kills": round(ctx.team_a.avg_total_kills, 2),
            "champion_pool_depth": round(ctx.team_a.champion_pool_depth, 3), "rest_hours": ctx.team_a.rest_hours,
        },
        "team_b": {
            "name": match.team_b, "games": ctx.team_b.sample_games, "elo": round(ctx.team_b.elo, 1),
            "wr": round(ctx.team_b.recent_win_rate, 3), "avg_kills": round(ctx.team_b.avg_total_kills, 2),
            "champion_pool_depth": round(ctx.team_b.champion_pool_depth, 3), "rest_hours": ctx.team_b.rest_hours,
        },
        "h2h": ctx.h2h.model_dump(),
        "markets": [
            {"id": m["market_id"], "round": m["round_label"], "market": m["market_name"], "options": m["labels"], "devig_p": [round(x, 4) for x in m["devig_probs"]], "stat_p": [round(x, 4) for x in m["stat_probs"]]}
            for m in markets
        ],
    }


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
                "instructions": f"In {match.team_a} vs {match.team_b} ({m['round_label']} - {m['market_name']}), will '{labels[0]}' win over '{labels[1]}'?",
            }
        elif 2 < len(labels) <= 12:
            questions[q_key] = {
                "type": "choice",
                "instructions": f"Which outcome wins {m['round_label']} {m['market_name']} in {match.team_a} vs {match.team_b}?",
                "criteria": {lbl: f"Outcome {lbl}" for lbl in labels},
            }
    return questions
