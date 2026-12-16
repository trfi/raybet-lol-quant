"""Google Gemini Decision 2 (gemini-decision-2) calibrated probabilistic evaluation client."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import json
import time
from typing import Any

from backend.config import get_settings, load_jev_credentials
from backend.engine.jev_disambiguation import DisambiguationResult, disambiguate_team_with_decision
from backend.engine.jev_questions import (
    _build_jev_questions, estimate_base_state_tokens, parse_decision_answers, select_markets_within_budget,
)
from backend.engine.jev_state import _build_jev_cache_key, _build_jev_state, record_jev_usage
from backend.engine.jev_transport import DEFAULT_DECISION_BASE_URL, post_decisions, validate_decision_base_url
from backend.engine.schemas import EngineMatchInput, MatchQuantitativeContext, ProviderHealthResult

_CACHE: OrderedDict[str, tuple[float, "JevBatchEvaluation"]] = OrderedDict()
_CACHE_TTL_SEC = 600.0
_CACHE_MAXSIZE = 512

_LAST_SUCCESS_AT: float = 0.0
_LAST_SUCCESS_MODEL: str = ""
_LAST_SUCCESS_LATENCY_MS: int = 0
_LAST_SUCCESS_FINGERPRINT: str = ""
_HEALTH_REUSE_TTL_SEC = 1800.0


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
    for k in [k for k, (ts, _) in _CACHE.items() if (now - ts) >= _CACHE_TTL_SEC]:
        _CACHE.pop(k, None)
    _CACHE[key] = (now, val)
    _CACHE.move_to_end(key)
    while len(_CACHE) > _CACHE_MAXSIZE:
        _CACHE.popitem(last=False)


def _mark_jev_success(model: str, latency_ms: int, fingerprint: str) -> None:
    global _LAST_SUCCESS_AT, _LAST_SUCCESS_MODEL, _LAST_SUCCESS_LATENCY_MS, _LAST_SUCCESS_FINGERPRINT
    _LAST_SUCCESS_AT, _LAST_SUCCESS_MODEL, _LAST_SUCCESS_LATENCY_MS, _LAST_SUCCESS_FINGERPRINT = (
        time.time(), model, latency_ms, fingerprint,
    )


@dataclass
class JevBatchEvaluation:
    available: bool = False
    skipped: bool = False
    model_version: str = ""
    latency_ms: int = 0
    reliability_score: float | None = None
    reliability_confidence: float | None = None
    market_probs: dict[str, list[float]] = field(default_factory=dict)
    market_confidences: dict[str, float] = field(default_factory=dict)
    volatility_risk: tuple[float, float] | None = None
    error: str = ""


class JevClient:
    def __init__(
        self, api_key: str | None = None, base_url: str | None = None, model: str | None = None,
        timeout_sec: float = 20.0, *, allow_custom_host: bool = False,
    ) -> None:
        creds = load_jev_credentials()
        self.api_key = api_key if api_key is not None else creds.api_key
        raw_url = (base_url or creds.base_url or DEFAULT_DECISION_BASE_URL).rstrip("/")
        self.allow_custom_host = bool(allow_custom_host)
        self.base_url = validate_decision_base_url(raw_url, allow_custom_host=self.allow_custom_host) if self.api_key else raw_url
        self.model = model or creds.model or "gemini-decision-2"
        self.timeout_sec = timeout_sec

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    def _client_fingerprint(self) -> str:
        return hashlib.sha256(f"{self.base_url}|{self.model}|{self.api_key}".encode("utf-8")).hexdigest()[:16]

    async def check_health(self, force_ping: bool = False) -> ProviderHealthResult:
        if not self.is_configured:
            return ProviderHealthResult(provider="jev", status="unconfigured", latency_ms=0, message="Missing GEMINI_API_KEY")
        fp = self._client_fingerprint()
        if (
            not force_ping
            and _LAST_SUCCESS_AT > 0.0
            and (time.time() - _LAST_SUCCESS_AT) < _HEALTH_REUSE_TTL_SEC
            and (not _LAST_SUCCESS_FINGERPRINT or _LAST_SUCCESS_FINGERPRINT == fp)
        ):
            mdl = _LAST_SUCCESS_MODEL or self.model
            return ProviderHealthResult(provider="jev", status="healthy", latency_ms=_LAST_SUCCESS_LATENCY_MS, model=mdl, message=f"Gemini Decision 2 ({mdl}) ready (cached)")
        t0 = time.perf_counter()
        try:
            resp, ms = await post_decisions(
                base_url=self.base_url, api_key=self.api_key, model=self.model,
                input_text=json.dumps({"ping": "lol_quant_healthcheck", "prior": 0.5}, separators=(",", ":")),
                questions={"ok": {"type": "noul", "instructions": "Is the system ready?"}},
                timeout_sec=12.0, allow_custom_host=self.allow_custom_host, max_retries_on_429=0,
            )
            if resp.status_code == 200:
                body = resp.json()
                resolved = str(body.get("model") or self.model)
                _mark_jev_success(resolved, ms, fp)
                try:
                    await record_jev_usage(body, resp.headers, resolved, "healthcheck", "", 1, ms)
                except Exception:
                    pass
                return ProviderHealthResult(provider="jev", status="healthy", latency_ms=ms, model=resolved, message=f"Gemini Decision 2 ({resolved}) ready")
            return ProviderHealthResult(provider="jev", status="degraded", latency_ms=ms, model=self.model, message=f"Gemini Decision HTTP {resp.status_code}")
        except Exception as exc:
            return ProviderHealthResult(provider="jev", status="offline", latency_ms=int((time.perf_counter() - t0) * 1000), model=self.model, message=f"Gemini Decision error: {type(exc).__name__}")

    async def disambiguate_team_name_result(
        self, raw_name: str, tournament: str, candidates: list[str]
    ) -> DisambiguationResult:
        if not self.is_configured:
            return DisambiguationResult(status="unavailable")
        return await disambiguate_team_with_decision(
            raw_name=raw_name, tournament=tournament, candidates=candidates, api_key=self.api_key,
            base_url=self.base_url, model=self.model, timeout_sec=self.timeout_sec, allow_custom_host=self.allow_custom_host,
        )

    async def disambiguate_team_name(self, raw_name: str, tournament: str, candidates: list[str]) -> str | None:
        res = await self.disambiguate_team_name_result(raw_name, tournament, candidates)
        return res.matched if res.status == "matched" else None

    async def evaluate_match_markets(
        self, match: EngineMatchInput, ctx: MatchQuantitativeContext, candidate_markets: list[dict[str, Any]],
    ) -> JevBatchEvaluation:
        if not self.is_configured:
            return JevBatchEvaluation(available=False, error="unconfigured")
        if not candidate_markets:
            return JevBatchEvaluation(available=False, skipped=True)
        cfg = get_settings()
        max_mkts = int(getattr(cfg, "decision_max_markets_per_batch", 60) or 60)
        max_tok = int(getattr(cfg, "decision_max_input_tokens", 12_000) or 12_000)
        allow_large = bool(getattr(cfg, "decision_allow_large_choice", False))
        base_tokens = estimate_base_state_tokens(_build_jev_state(match, ctx, []))
        selected = select_markets_within_budget(
            candidate_markets, base_state_tokens=base_tokens, max_markets=max_mkts,
            max_input_tokens=max_tok, allow_large_choice=allow_large,
        )
        if not selected:
            return JevBatchEvaluation(available=False, skipped=True)
        state = _build_jev_state(match, ctx, selected)
        questions = _build_jev_questions(match, selected, allow_large_choice=allow_large)
        if not questions:
            return JevBatchEvaluation(available=False, skipped=True)

        cache_key = _build_jev_cache_key(self.model, state, questions)
        if (cached := _cache_get(cache_key)) is not None:
            return cached

        t0 = time.perf_counter()
        try:
            resp, ms = await post_decisions(
                base_url=self.base_url, api_key=self.api_key, model=self.model,
                input_text=json.dumps(state, ensure_ascii=False, separators=(",", ":")),
                questions=questions, timeout_sec=self.timeout_sec, allow_custom_host=self.allow_custom_host,
            )
            if resp.status_code != 200:
                return JevBatchEvaluation(available=False, latency_ms=ms, error=f"HTTP {resp.status_code}")

            body = resp.json()
            resolved = str(body.get("model") or self.model)
            rel_score, rel_conf, vol_risk, market_probs, market_confs = parse_decision_answers(
                body.get("answers", {}), selected, float(ctx.data_reliability or 0.5)
            )
            _mark_jev_success(resolved, ms, self._client_fingerprint())
            out = JevBatchEvaluation(
                available=True, model_version=resolved, latency_ms=ms,
                reliability_score=rel_score, reliability_confidence=rel_conf,
                market_probs=market_probs, market_confidences=market_confs, volatility_risk=vol_risk,
            )
            _cache_set(cache_key, out)
            try:
                await record_jev_usage(body, resp.headers, resolved, "match_eval", match.match_id, len(questions), ms)
            except Exception:
                pass
            return out
        except Exception as exc:
            return JevBatchEvaluation(available=False, latency_ms=int((time.perf_counter() - t0) * 1000), error=type(exc).__name__)


__all__ = ["DisambiguationResult", "JevBatchEvaluation", "JevClient", "_build_jev_cache_key", "_build_jev_questions", "_build_jev_state"]
