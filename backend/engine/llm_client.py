"""OpenAI-compatible reasoning LLM client with dynamic runtime model selection and usage tracking."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any

import httpx

from backend.config import get_settings, load_llm_credentials
from backend.engine.llm_models import DEFAULT_LLM_MODEL, PREFERRED_LLM_MODELS, list_available_llm_models
from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext, ProviderHealthResult
from backend.engine.usage_tracker import AiUsageEvent, emit_usage_event, estimate_usage_cost, extract_api_reported_cost

_LLM_CACHE: OrderedDict[str, tuple[float, "LlmBatchEvaluation"]] = OrderedDict()
_LLM_CACHE_TTL_SEC = 600.0
_LLM_CACHE_MAXSIZE = 512

_DISAMBIG_CACHE: OrderedDict[tuple[str, str, tuple[str, ...]], tuple[float, str | None]] = OrderedDict()
_DISAMBIG_CACHE_TTL_SEC = 86400.0
_DISAMBIG_CACHE_MAXSIZE = 512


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
    expired = [k for k, (ts, _) in cache.items() if (now - ts) >= ttl_sec]
    for k in expired:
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
    return hashlib.sha256(json.dumps({"model": model, "p": q_payload}, sort_keys=True).encode("utf-8")).hexdigest()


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


class LlmClient:
    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout_sec: float = 28.0,
    ) -> None:
        creds = load_llm_credentials()
        self.base_url = (base_url or creds.base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else creds.api_key
        self._explicit_model = (model or "").strip()
        self.timeout_sec = timeout_sec

    @property
    def model(self) -> str:
        if self._explicit_model:
            return self._explicit_model
        configured = (get_settings().llm_model or "").strip()
        return configured or DEFAULT_LLM_MODEL

    @property
    def is_configured(self) -> bool:
        return bool(self.base_url and self.api_key)

    async def check_health(self) -> ProviderHealthResult:
        if not self.is_configured:
            return ProviderHealthResult(provider="llm", status="unconfigured", latency_ms=0, message="Missing LLM credentials")
        active = self.model
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.get(f"{self.base_url}/models", headers={"Authorization": f"Bearer {self.api_key}"})
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                ids = {m.get("id", "") for m in resp.json().get("data", [])}
                chosen = active if (not ids or active in ids) else next((m for m in PREFERRED_LLM_MODELS if m in ids), active)
                return ProviderHealthResult(provider="llm", status="healthy", latency_ms=ms, model=chosen, message=f"Reasoning model {chosen} online")
            return ProviderHealthResult(provider="llm", status="degraded", latency_ms=ms, model=active, message=f"LLM HTTP {resp.status_code}")
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return ProviderHealthResult(provider="llm", status="offline", latency_ms=ms, model=active, message=f"LLM error: {type(exc).__name__}")

    async def evaluate_match_context(
        self,
        match: EngineMatchInput,
        ctx: MatchQuantitativeContext,
        candidate_picks: list[dict[str, Any]],
    ) -> LlmBatchEvaluation:
        if not self.is_configured or not candidate_picks:
            return LlmBatchEvaluation(available=False, error="unconfigured_or_empty")

        active_model = self.model
        payload_summary = {
            "match": f"{match.team_a} vs {match.team_b}",
            "tournament": match.tournament,
            "bo_format": f"BO{match.bo_format}",
            "data_reliability": round(ctx.data_reliability or 0.0, 3),
            "is_showmatch": ctx.is_showmatch,
            "sample_games": {"team_a": ctx.team_a.sample_games, "team_b": ctx.team_b.sample_games},
            "elo": {"team_a": round(ctx.team_a.elo, 1), "team_b": round(ctx.team_b.elo, 1)},
            "avg_total_kills": {"team_a": round(ctx.team_a.avg_total_kills, 2), "team_b": round(ctx.team_b.avg_total_kills, 2)},
            "pre_10m_kills": {"team_a": round(ctx.team_a.pre_10m_kills_avg, 2), "team_b": round(ctx.team_b.pre_10m_kills_avg, 2)},
            "candidates": candidate_picks[:12],
        }
        cache_key = _build_llm_cache_key(active_model, payload_summary)
        hit, cached = _lru_get(_LLM_CACHE, cache_key, _LLM_CACHE_TTL_SEC)
        if hit:
            return cached

        user_prompt = (
            "Analyze this pre-match League of Legends dataset and return a strict JSON object with keys: "
            "\"is_anomaly\" (boolean: true if showmatch/caster cup/zero pro history), "
            "\"anomaly_warning_vi\" (string in Vietnamese, empty if none), and "
            "\"selections\" (map of selection_id -> {\"log_odds_delta\": float in [-0.25, 0.25], \"reasoning_vi\": concise 1-2 sentence Vietnamese quant rationale citing stats vs de-vigged odds}). "
            "If data_reliability < 0.25 or sample_games == 0, set log_odds_delta to 0.0 and warn against fake edges.\n"
            f"Dataset JSON:\n{json.dumps(payload_summary, ensure_ascii=False)}"
        )

        models_to_try = [active_model] + [m for m in PREFERRED_LLM_MODELS[:2] if m != active_model]
        for cand_model in models_to_try:
            t0 = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
                    resp = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                        json={
                            "model": cand_model,
                            "messages": [
                                {"role": "system", "content": "You are an institutional esports quantitative analyst. Output valid JSON only."},
                                {"role": "user", "content": user_prompt},
                            ],
                            "response_format": {"type": "json_object"},
                            "reasoning_effort": "low",
                        },
                    )
                ms = int((time.perf_counter() - t0) * 1000)
                if resp.status_code != 200:
                    continue
                body = resp.json()
                resolved_model = str(body.get("model") or cand_model)
                await _record_llm_usage(body, resp.headers, resolved_model, match.match_id, ms)

                parsed = json.loads(body["choices"][0]["message"]["content"])
                notes = {
                    str(sid): LlmMarketNote(
                        log_odds_delta=max(-0.25, min(0.25, float(item.get("log_odds_delta") or 0.0))),
                        reasoning_vi=str(item.get("reasoning_vi") or "").strip(),
                    )
                    for sid, item in (parsed.get("selections") or {}).items()
                    if isinstance(item, dict)
                }
                out = LlmBatchEvaluation(
                    available=True,
                    model_used=resolved_model,
                    latency_ms=ms,
                    is_anomaly=bool(parsed.get("is_anomaly", False)),
                    anomaly_warning_vi=str(parsed.get("anomaly_warning_vi") or "").strip(),
                    market_notes=notes,
                )
                _lru_set(_LLM_CACHE, cache_key, out, _LLM_CACHE_MAXSIZE, _LLM_CACHE_TTL_SEC)
                return out
            except Exception:
                continue
        return LlmBatchEvaluation(available=False, latency_ms=0, error="llm_request_failed")

    async def disambiguate_team_name(
        self,
        raw_name: str,
        tournament: str,
        candidates: list[str],
    ) -> str | None:
        clean_raw = (raw_name or "").strip()
        clean_tourn = (tournament or "").strip()
        clean_cands = [c.strip() for c in dict.fromkeys(candidates or []) if c and c.strip()][:8]
        if not self.is_configured or not clean_raw or not clean_cands:
            return None

        cache_key = (clean_raw.lower(), clean_tourn.lower(), tuple(clean_cands))
        hit, cached_val = _lru_get(_DISAMBIG_CACHE, cache_key, _DISAMBIG_CACHE_TTL_SEC)
        if hit:
            return cached_val

        prompt = (
            "Select the single matching canonical League of Legends team from Candidates for the sportsbook Raw team name, "
            "or null if none refer to the same team.\n"
            f"Raw team: {clean_raw}\n"
            f"Tournament: {clean_tourn or 'Unknown'}\n"
            f"Candidates: {json.dumps(clean_cands, ensure_ascii=False)}\n"
            'Output strict JSON only: {"matched": "<exact candidate string or null>"}'
        )
        cand_by_lower = {c.lower(): c for c in clean_cands}
        active_model = self.model
        models_to_try = [active_model] + [m for m in PREFERRED_LLM_MODELS[:2] if m != active_model]
        for cand_model in models_to_try:
            t0 = time.perf_counter()
            try:
                async with httpx.AsyncClient(timeout=min(15.0, self.timeout_sec)) as client:
                    resp = await client.post(
                        f"{self.base_url}/chat/completions",
                        headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                        json={
                            "model": cand_model,
                            "messages": [
                                {"role": "system", "content": "You resolve esports team names. Output valid JSON only."},
                                {"role": "user", "content": prompt},
                            ],
                            "response_format": {"type": "json_object"},
                            "reasoning_effort": "low",
                        },
                    )
                ms = int((time.perf_counter() - t0) * 1000)
                if resp.status_code != 200:
                    continue
                body = resp.json()
                resolved_model = str(body.get("model") or cand_model)
                await _record_llm_usage(body, resp.headers, resolved_model, "", ms)
                parsed = json.loads(body["choices"][0]["message"]["content"])
                picked = parsed.get("matched")
                resolved: str | None = None
                if isinstance(picked, str):
                    p_str = picked.strip()
                    if p_str in clean_cands:
                        resolved = p_str
                    elif p_str.lower() in cand_by_lower:
                        resolved = cand_by_lower[p_str.lower()]
                _lru_set(_DISAMBIG_CACHE, cache_key, resolved, _DISAMBIG_CACHE_MAXSIZE, _DISAMBIG_CACHE_TTL_SEC)
                return resolved
            except Exception:
                continue
        return None


async def _record_llm_usage(body: dict[str, Any], headers: Any, model: str, match_id: str, latency_ms: int) -> None:
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    tot_tok = int(usage.get("total_tokens") or (in_tok + out_tok))
    p_det = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
    c_det = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    cached_tok = int(p_det.get("cached_tokens") or 0)
    reason_tok = int(c_det.get("reasoning_tokens") or 0)
    api_cost = extract_api_reported_cost(body, headers)
    cost_usd, cost_src = estimate_usage_cost("llm", model, in_tok, out_tok, cached_input_tokens=cached_tok, api_cost_usd=api_cost)
    await emit_usage_event(
        AiUsageEvent(
            provider="llm", model=model, call_type="match_eval", match_id=match_id,
            input_tokens=in_tok, output_tokens=out_tok, total_tokens=tot_tok,
            cached_input_tokens=cached_tok, reasoning_tokens=reason_tok,
            question_count=0, cost_usd=cost_usd, cost_source=cost_src, latency_ms=latency_ms,
        )
    )


def build_default_reasoning_vi(
    *,
    market_name_vi: str,
    selection_name_vi: str,
    round_label: str,
    win_prob: float,
    devig_prob: float,
    ev_pct: float,
    stat_prob: float | None,
    jev_prob: float | None,
    data_reliability: float,
    is_modelable: bool,
    market_type: str = "",
) -> str:
    if not is_modelable:
        if market_type == "kills_odd_even":
            return "Kèo Chẵn/Lẻ mang tính nhiễu ngẫu nhiên thuần túy (~50/50 sau khử biên), hệ thống tự động loại bỏ (NO_EDGE / SKIP)."
        return "Kèo phụ ngẫu nhiên / thiếu biến mục tiêu định lượng ổn định: hệ thống tự động bỏ qua (NO_EDGE / SKIP)."
    if data_reliability < 0.25:
        return f"Dữ liệu lịch sử mỏng (độ tin cậy {data_reliability:.0%}); xác suất tổng hợp ({win_prob:.1%}) được co mạnh về xác suất khử biên thị trường ({devig_prob:.1%}) để tránh tín hiệu ảo."
    parts = [f"[{round_label} - {market_name_vi}: {selection_name_vi}] Xác suất thắng tổng hợp đạt {win_prob:.1%} so với thị trường khử biên {devig_prob:.1%} (EV {ev_pct:+.1f}%)."]
    if stat_prob is not None and jev_prob is not None:
        parts.append(f"Mô hình định lượng ({stat_prob:.1%}) và TypeSafe Jev ({jev_prob:.1%}) đồng thuận về độ lệch giá trị.")
    elif stat_prob is not None:
        parts.append(f"Mô hình định lượng ước tính xác suất thực đạt {stat_prob:.1%} (độ tin cậy dữ liệu {data_reliability:.0%}).")
    return " ".join(parts)


__all__ = ["LlmBatchEvaluation", "LlmClient", "LlmMarketNote", "build_default_reasoning_vi", "list_available_llm_models"]
