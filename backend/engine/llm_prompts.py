"""LLM prompt/payload builders, response JSON parser, LRU caches, and usage accounting."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any

from backend.engine.jev_state import (
    build_team_early_telemetry,
    extract_top_meta_champions,
    quantize_lane_diff,
    quantize_team_telemetry,
)
from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext
from backend.engine.usage_tracker import AiUsageEvent, emit_usage_event, estimate_usage_cost, extract_api_reported_cost

_LLM_CACHE: OrderedDict[str, tuple[float, "LlmBatchEvaluation"]] = OrderedDict()
_LLM_CACHE_TTL_SEC = 600.0
_LLM_CACHE_MAXSIZE = 512

_DISAMBIG_CACHE: OrderedDict[tuple[str, str, tuple[str, ...]], tuple[float, str | None]] = OrderedDict()
_DISAMBIG_CACHE_TTL_SEC = 86400.0
_DISAMBIG_CACHE_MAXSIZE = 512


@dataclass
class LlmMarketNote:
    log_odds_delta: float = 0.0
    reasoning_vi: str = ""


@dataclass
class LlmBatchEvaluation:
    available: bool = False
    model_used: str = ""
    latency_ms: int = 0
    is_anomaly: bool = False
    anomaly_warning_vi: str = ""
    market_notes: dict[str, LlmMarketNote] = field(default_factory=dict)
    error: str = ""


def _quantize(val: float, step: float) -> float:
    return round(round(float(val) / step) * step, 4)


def _lru_get(cache: OrderedDict[Any, tuple[float, Any]], key: Any, ttl_sec: float) -> tuple[bool, Any]:
    entry = cache.get(key)
    if entry is None:
        return False, None
    if (time.time() - entry[0]) >= ttl_sec:
        cache.pop(key, None)
        return False, None
    cache.move_to_end(key)
    return True, entry[1]


def _lru_set(cache: OrderedDict[Any, tuple[float, Any]], key: Any, value: Any, maxsize: int, ttl_sec: float) -> None:
    now = time.time()
    for k in [k for k, (ts, _) in cache.items() if (now - ts) >= ttl_sec]:
        cache.pop(k, None)
    cache[key] = (now, value)
    cache.move_to_end(key)
    while len(cache) > maxsize:
        cache.popitem(last=False)


def _build_llm_cache_key(model: str, payload_summary: dict[str, Any]) -> str:
    q_cands = []
    for c in payload_summary.get("candidates", []):
        qc = dict(c)
        if "odds" in qc and qc["odds"] is not None:
            qc["odds"] = _quantize(float(qc["odds"]), 0.05)
        for prob_key in ("devig_prob", "devig_p", "stat_prob", "stat_p", "pre_ensemble_prob"):
            if prob_key in qc and qc[prob_key] is not None:
                qc[prob_key] = _quantize(float(qc[prob_key]), 0.02)
        q_cands.append(qc)
    q_payload = {
        **payload_summary,
        "data_reliability": _quantize(float(payload_summary.get("data_reliability", 0.0)), 0.02),
        "candidates": q_cands,
    }
    if "prop_reliability" in payload_summary and payload_summary["prop_reliability"] is not None:
        q_payload["prop_reliability"] = _quantize(float(payload_summary["prop_reliability"]), 0.02)
    if isinstance(payload_summary.get("elo"), dict):
        q_payload["elo"] = {k: _quantize(float(v), 10.0) for k, v in payload_summary["elo"].items() if v is not None}
    if isinstance(payload_summary.get("early_objective_telemetry"), dict):
        tel = payload_summary["early_objective_telemetry"]
        q_payload["early_objective_telemetry"] = {
            tk: quantize_team_telemetry(tv) if isinstance(tv, dict) else tv for tk, tv in tel.items()
        }
    if isinstance(payload_summary.get("lane_diff_at_15"), dict):
        q_payload["lane_diff_at_15"] = quantize_lane_diff(payload_summary["lane_diff_at_15"])
    return hashlib.sha256(json.dumps({"model": model, "p": q_payload}, sort_keys=True).encode("utf-8")).hexdigest()


def build_match_payload_summary(
    match: EngineMatchInput, ctx: MatchQuantitativeContext, candidate_picks: list[dict[str, Any]],
) -> dict[str, Any]:
    main_rel = ctx.data_reliability or 0.0
    prop_rel = ctx.prop_reliability if ctx.prop_reliability is not None else main_rel
    bo_str = "OUTRIGHT" if (match.is_outright or match.bo_format == 0) else f"BO{match.bo_format}"
    elo_a = ctx.team_a.global_elo if (ctx.team_a.global_elo is not None and ctx.team_a.global_games_rated >= 5) else ctx.team_a.elo
    elo_b = ctx.team_b.global_elo if (ctx.team_b.global_elo is not None and ctx.team_b.global_games_rated >= 5) else ctx.team_b.elo
    payload: dict[str, Any] = {
        "match": f"{match.team_a} vs {match.team_b}",
        "tournament": match.tournament,
        "bo_format": bo_str,
        "tournament_patch": ctx.tournament_patch,
        "tournament_stage": ctx.tournament_stage,
        "is_fearless_draft": ctx.is_fearless_draft,
        "data_reliability": round(main_rel, 3),
        "prop_reliability": round(prop_rel, 3),
        "is_showmatch": ctx.is_showmatch,
        "sample_games": {"team_a": ctx.team_a.sample_games, "team_b": ctx.team_b.sample_games},
        "elo": {"team_a": round(elo_a, 1), "team_b": round(elo_b, 1)},
        "champion_pool_depth": {"team_a": round(ctx.team_a.champion_pool_depth, 3), "team_b": round(ctx.team_b.champion_pool_depth, 3)},
        "rest_hours": {"team_a": ctx.team_a.rest_hours, "team_b": ctx.team_b.rest_hours},
        "top_meta_champions": extract_top_meta_champions(ctx),
        "avg_total_kills": {"team_a": round(ctx.team_a.avg_total_kills, 2), "team_b": round(ctx.team_b.avg_total_kills, 2)},
        "pre_10m_kills": {"team_a": round(ctx.team_a.pre_10m_kills_avg, 2), "team_b": round(ctx.team_b.pre_10m_kills_avg, 2)},
        "early_objective_telemetry": {
            "team_a": build_team_early_telemetry(ctx.team_a),
            "team_b": build_team_early_telemetry(ctx.team_b),
        },
        "candidates": candidate_picks[:12],
    }
    if ctx.lane_diff_at_15:
        payload["lane_diff_at_15"] = {k: round(float(v), 1) for k, v in ctx.lane_diff_at_15.items()}
    return payload


def parse_json_object(content: Any) -> dict[str, Any]:
    if isinstance(content, dict):
        return content
    text = str(content or "").strip()
    if not text:
        raise ValueError("Empty LLM response content")
    if text.startswith("```"):
        lines = text.splitlines()
        lines = lines[1:] if lines and lines[0].startswith("```") else lines
        lines = lines[:-1] if lines and lines[-1].strip() == "```" else lines
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        s, e = text.find("{"), text.rfind("}")
        if s == -1 or e <= s:
            raise
        parsed = json.loads(text[s : e + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object from LLM")
    return parsed


async def record_llm_usage(
    body: dict[str, Any], headers: Any, model: str, match_id: str, latency_ms: int, *, call_type: str = "match_eval",
) -> None:
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    tot_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
    p_det = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
    c_det = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    cached_tok, reason_tok = int(p_det.get("cached_tokens") or 0), int(c_det.get("reasoning_tokens") or 0)
    cost_usd, cost_src = estimate_usage_cost("llm", model, in_tok, out_tok, cached_input_tokens=cached_tok, api_cost_usd=extract_api_reported_cost(body, headers))
    await emit_usage_event(AiUsageEvent(
        provider="llm", model=model, call_type=call_type, match_id=match_id,  # type: ignore[arg-type]
        input_tokens=in_tok, output_tokens=out_tok, total_tokens=tot_tok,
        cached_input_tokens=cached_tok, reasoning_tokens=reason_tok,
        question_count=0, cost_usd=cost_usd, cost_source=cost_src, latency_ms=latency_ms,
    ))


def build_default_reasoning_vi(
    *, market_name_vi: str, selection_name_vi: str, round_label: str, win_prob: float, devig_prob: float,
    ev_pct: float, stat_prob: float | None, jev_prob: float | None, data_reliability: float,
    is_modelable: bool, market_type: str = "",
) -> str:
    if not is_modelable:
        if market_type == "kills_odd_even":
            return "Kèo Chẵn/Lẻ mang tính nhiễu ngẫu nhiên thuần túy (~50/50 sau khử biên), hệ thống tự động loại bỏ (NO_EDGE / SKIP)."
        return "Kèo phụ ngẫu nhiên / thiếu biến mục tiêu định lượng ổn định: hệ thống tự động bỏ qua (NO_EDGE / SKIP)."
    if data_reliability < 0.25:
        return f"Dữ liệu lịch sử mỏng (độ tin cậy {data_reliability:.0%}); xác suất tổng hợp ({win_prob:.1%}) được co mạnh về xác suất khử biên thị trường ({devig_prob:.1%}) để tránh tín hiệu ảo."
    parts = [f"[{round_label} - {market_name_vi}: {selection_name_vi}] Xác suất thắng tổng hợp đạt {win_prob:.1%} so với thị trường khử biên {devig_prob:.1%} (EV {ev_pct:+.1f}%)."]
    if stat_prob is not None and jev_prob is not None:
        parts.append(f"Mô hình định lượng ({stat_prob:.1%}) và Gemini Decision 2 ({jev_prob:.1%}) đồng thuận về độ lệch giá trị.")
    elif stat_prob is not None:
        parts.append(f"Mô hình định lượng ước tính xác suất thực đạt {stat_prob:.1%} (độ tin cậy dữ liệu {data_reliability:.0%}).")
    return " ".join(parts)
