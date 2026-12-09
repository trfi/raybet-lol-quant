"""TypeSafe AI System One (Jev jev-latest) calibrated probabilistic evaluation client."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any

import httpx

from backend.config import load_jev_credentials
from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext, ProviderHealthResult
from backend.engine.usage_tracker import AiUsageEvent, emit_usage_event, estimate_usage_cost, extract_api_reported_cost

_CACHE: OrderedDict[str, tuple[float, "JevBatchEvaluation"]] = OrderedDict()
_CACHE_TTL_SEC = 600.0
_CACHE_MAXSIZE = 512

_LAST_SUCCESS_AT: float = 0.0
_LAST_SUCCESS_MODEL: str = ""
_LAST_SUCCESS_LATENCY_MS: int = 0
_LAST_SUCCESS_FINGERPRINT: str = ""
_HEALTH_REUSE_TTL_SEC = 1800.0


def _quantize(val: float, step: float) -> float:
    return round(round(float(val) / step) * step, 4)


def _cache_get(key: str) -> "JevBatchEvaluation | None":
    entry = _CACHE.get(key)
    if entry is None:
        return None
    if (time.time() - entry[0]) >= _CACHE_TTL_SEC:
        _CACHE.pop(key, None)
        return None
    _CACHE.move_to_end(key)
    return entry[1]


def _cache_set(key: str, val: "JevBatchEvaluation") -> None:
    now = time.time()
    expired = [k for k, (ts, _) in _CACHE.items() if (now - ts) >= _CACHE_TTL_SEC]
    for k in expired:
        _CACHE.pop(k, None)
    _CACHE[key] = (now, val)
    _CACHE.move_to_end(key)
    while len(_CACHE) > _CACHE_MAXSIZE:
        _CACHE.popitem(last=False)


def _mark_jev_success(model: str, latency_ms: int, fingerprint: str) -> None:
    global _LAST_SUCCESS_AT, _LAST_SUCCESS_MODEL, _LAST_SUCCESS_LATENCY_MS, _LAST_SUCCESS_FINGERPRINT
    _LAST_SUCCESS_AT = time.time()
    _LAST_SUCCESS_MODEL = model
    _LAST_SUCCESS_LATENCY_MS = latency_ms
    _LAST_SUCCESS_FINGERPRINT = fingerprint


@dataclass
class JevBatchEvaluation:
    available: bool = False
    model_version: str = ""
    latency_ms: int = 0
    reliability_score: float | None = None
    market_probs: dict[str, list[float]] = field(default_factory=dict)
    error: str = ""


class JevClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout_sec: float = 20.0,
    ) -> None:
        creds = load_jev_credentials()
        self.api_key = api_key if api_key is not None else creds.api_key
        self.base_url = (base_url or creds.base_url or "https://api.typesafe.ai").rstrip("/")
        self.model = model or creds.model or "jev-latest"
        self.timeout_sec = timeout_sec

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _client_fingerprint(self) -> str:
        raw = f"{self.base_url}|{self.model}|{self.api_key}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    async def check_health(self, force_ping: bool = False) -> ProviderHealthResult:
        if not self.is_configured:
            return ProviderHealthResult(provider="jev", status="unconfigured", latency_ms=0, message="Missing TypeSafe API key")
        now = time.time()
        fp = self._client_fingerprint()
        if (
            not force_ping
            and _LAST_SUCCESS_AT > 0.0
            and (now - _LAST_SUCCESS_AT) < _HEALTH_REUSE_TTL_SEC
            and (not _LAST_SUCCESS_FINGERPRINT or _LAST_SUCCESS_FINGERPRINT == fp)
        ):
            mdl = _LAST_SUCCESS_MODEL or self.model
            return ProviderHealthResult(
                provider="jev",
                status="healthy",
                latency_ms=_LAST_SUCCESS_LATENCY_MS,
                model=mdl,
                message=f"TypeSafe Jev {mdl} ready (cached)",
            )
        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    f"{self.base_url}/v1/systemone",
                    headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json={
                        "model": self.model,
                        "state": {"ping": "lol_quant_healthcheck", "prior": 0.5},
                        "questions": {"ok": {"type": "noul", "instructions": "Is the system ready?"}},
                    },
                )
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 200:
                body = resp.json()
                resolved_model = str(body.get("model", self.model))
                _mark_jev_success(resolved_model, ms, fp)
                await _record_jev_usage(body, resp.headers, resolved_model, "healthcheck", "", 1, ms)
                return ProviderHealthResult(provider="jev", status="healthy", latency_ms=ms, model=resolved_model, message=f"TypeSafe Jev {resolved_model} ready")
            return ProviderHealthResult(provider="jev", status="degraded", latency_ms=ms, model=self.model, message=f"Jev HTTP {resp.status_code}")
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return ProviderHealthResult(provider="jev", status="offline", latency_ms=ms, model=self.model, message=f"Jev error: {type(exc).__name__}")

    async def evaluate_match_markets(
        self,
        match: EngineMatchInput,
        ctx: MatchQuantitativeContext,
        candidate_markets: list[dict[str, Any]],
    ) -> JevBatchEvaluation:
        if not self.is_configured or not candidate_markets:
            return JevBatchEvaluation(available=False, error="unconfigured_or_empty")

        selected = candidate_markets[:20]
        state = _build_jev_state(match, ctx, selected)
        questions = _build_jev_questions(match, selected)
        if not questions:
            return JevBatchEvaluation(available=False)

        cache_key = _build_jev_cache_key(self.model, state, questions)
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        t0 = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
                resp = await client.post(
                    f"{self.base_url}/v1/systemone",
                    headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                    json={"model": self.model, "state": state, "questions": questions},
                )
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code != 200:
                return JevBatchEvaluation(available=False, latency_ms=ms, error=f"HTTP {resp.status_code}")

            body = resp.json()
            resolved_model = str(body.get("model", self.model))
            _mark_jev_success(resolved_model, ms, self._client_fingerprint())
            await _record_jev_usage(body, resp.headers, resolved_model, "match_eval", match.match_id, len(questions), ms)

            answers = body.get("answers", {})
            rel_ans = answers.get("data_edge_reliability", {})
            rel_score = float(rel_ans["score"]) / 3.0 if "score" in rel_ans else None

            market_probs: dict[str, list[float]] = {}
            for item in selected:
                mid = item["market_id"]
                ans = answers.get(f"m_{mid}")
                if not isinstance(ans, dict):
                    continue
                if ans.get("type") == "noul" and "noul" in ans:
                    p0 = min(0.99, max(0.01, float(ans["noul"])))
                    market_probs[mid] = [p0, 1.0 - p0]
                elif ans.get("type") == "choice" and isinstance(ans.get("probabilities"), dict):
                    probs_map = ans["probabilities"]
                    raw_vec = [max(1e-4, float(probs_map.get(lbl, 0.0))) for lbl in item["labels"]]
                    tot = sum(raw_vec) or 1.0
                    market_probs[mid] = [v / tot for v in raw_vec]

            out = JevBatchEvaluation(available=True, model_version=resolved_model, latency_ms=ms, reliability_score=rel_score, market_probs=market_probs)
            _cache_set(cache_key, out)
            return out
        except Exception as exc:
            ms = int((time.perf_counter() - t0) * 1000)
            return JevBatchEvaluation(available=False, latency_ms=ms, error=type(exc).__name__)


async def _record_jev_usage(body: dict[str, Any], headers: Any, model: str, call_type: str, match_id: str, q_count: int, latency_ms: int) -> None:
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
    return hashlib.sha256(json.dumps({"m": model, "s": q_state, "q": questions}, sort_keys=True).encode("utf-8")).hexdigest()


def _build_jev_state(match: EngineMatchInput, ctx: MatchQuantitativeContext, markets: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "match": f"{match.team_a} vs {match.team_b}",
        "tournament": match.tournament,
        "bo_format": f"BO{match.bo_format}",
        "is_showmatch_or_thin_sample": ctx.is_showmatch or (ctx.data_reliability or 0.0) < 0.25,
        "data_reliability": round(ctx.data_reliability or 0.0, 3),
        "team_a": {"name": match.team_a, "games": ctx.team_a.sample_games, "elo": round(ctx.team_a.elo, 1), "wr": round(ctx.team_a.recent_win_rate, 3), "avg_kills": round(ctx.team_a.avg_total_kills, 2)},
        "team_b": {"name": match.team_b, "games": ctx.team_b.sample_games, "elo": round(ctx.team_b.elo, 1), "wr": round(ctx.team_b.recent_win_rate, 3), "avg_kills": round(ctx.team_b.avg_total_kills, 2)},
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
                "Low sample (<8 pro games); apply strong shrinkage toward market",
                "Moderate sample (8-20 pro games); blend quantitative model and market",
                "High sample (>20 pro games in structured league); trust quantitative signals",
            ],
        }
    }
    for m in markets:
        q_key, labels = f"m_{m['market_id']}", m["labels"]
        if len(labels) == 2:
            questions[q_key] = {
                "type": "noul",
                "instructions": f"In {match.team_a} vs {match.team_b} ({m['round_label']} - {m['market_name']}), will '{labels[0]}' win over '{labels[1]}'? Weigh stat_p vs devig_p scaled by data_reliability.",
            }
        elif 2 < len(labels) <= 12:
            questions[q_key] = {
                "type": "choice",
                "instructions": f"Predict the winning outcome for {m['round_label']} {m['market_name']} in {match.team_a} vs {match.team_b}.",
                "criteria": {lbl: f"Outcome {lbl}" for lbl in labels},
            }
    return questions
