"""Token & USD cost tracking, pricing tables, and persistence sink hooks for LLM and Gemini Decision 2."""
from __future__ import annotations

from datetime import datetime, timezone
import inspect
import logging
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

# Official Gemini Decision 2 list pricing: $0.10 / 1M input tokens, $0.00 / 1M output tokens
GEMINI_DECISION_PRICING_PER_1M: tuple[float, float] = (0.10, 0.0)
# Historical TypeSafe Jev pricing preserved for legacy log/cost attribution
JEV_PRICING_PER_1M: tuple[float, float] = (0.042, 0.0)

# OpenAI-compatible Codex / GPT-6.x / 5.6 model pricing per 1M (input_usd, output_usd)
LLM_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-6.2-astra": (2.50, 10.00),
    "gpt-6.2-sol": (1.25, 5.00),
    "gpt-6.1-terra": (1.00, 4.00),
    "gpt-reserve": (0.50, 2.00),
    "gpt-6.1-sol": (1.25, 5.00),
    "gpt-6-astra": (2.50, 10.00),
    "gpt-6-sol": (1.00, 4.00),
    "gpt-6-luna": (0.25, 1.00),
    "gpt-5.6-sol": (1.00, 4.00),
    "gpt-5.6-terra": (0.80, 3.20),
    "gpt-5.6-luna": (0.20, 0.80),
    "codex-auto-review": (1.25, 5.00),
}

LLM_MODEL_LABELS: dict[str, str] = {
    "gpt-6.2-astra": "GPT-6.2-Astra (Flagship Reasoning)",
    "gpt-6.2-sol": "GPT-6.2-Sol (Balanced Fast Reasoning)",
    "gpt-6.1-terra": "GPT-6.1-Terra (Efficient Multimodal)",
    "gpt-reserve": "GPT-Reserve (Low-Cost Fast)",
    "gpt-6.1-sol": "GPT-6.1-Sol",
    "gpt-6-astra": "GPT-6-Astra",
    "gpt-6-sol": "GPT-6-Sol",
    "gpt-6-luna": "GPT-6-Luna",
    "gpt-5.6-sol": "GPT-5.6-Sol",
    "gpt-5.6-terra": "GPT-5.6-Terra",
    "gpt-5.6-luna": "GPT-5.6-Luna",
    "codex-auto-review": "Codex Auto Review",
}


class AiUsageEvent(BaseModel):
    provider: Literal["llm", "jev"]
    model: str
    call_type: Literal["match_eval", "healthcheck", "disambiguate"]
    match_id: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0
    question_count: int = 0
    cost_usd: float = 0.0
    cost_source: Literal["api", "estimated"] = "estimated"
    latency_ms: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


UsageSink = Callable[[AiUsageEvent], Any]
_USAGE_SINKS: list[UsageSink] = []
_IN_MEMORY_RECENT: list[AiUsageEvent] = []
_MAX_IN_MEMORY = 200


def get_model_pricing_per_1m(provider: str, model: str) -> tuple[float, float]:
    p = provider.strip().lower()
    m = (model or "").strip().lower()
    if m.startswith("gemini-decision"):
        return GEMINI_DECISION_PRICING_PER_1M
    if m.startswith("jev"):
        return JEV_PRICING_PER_1M
    if p == "jev":
        return GEMINI_DECISION_PRICING_PER_1M
    if m in LLM_MODEL_PRICING_PER_1M:
        return LLM_MODEL_PRICING_PER_1M[m]
    if "astra" in m:
        return (2.50, 10.00)
    if "luna" in m:
        return (0.25, 1.00)
    if "reserve" in m:
        return (0.50, 2.00)
    if "terra" in m:
        return (1.00, 4.00)
    return (1.25, 5.00)


def estimate_usage_cost(
    provider: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    *,
    cached_input_tokens: int = 0,
    api_cost_usd: float | None = None,
) -> tuple[float, Literal["api", "estimated"]]:
    if api_cost_usd is not None and api_cost_usd >= 0.0:
        return round(float(api_cost_usd), 8), "api"
    in_rate, out_rate = get_model_pricing_per_1m(provider, model)
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    if provider.strip().lower() == "jev":
        in_cost = (in_tok * in_rate) / 1_000_000.0
    else:
        cached_tok = min(in_tok, max(0, int(cached_input_tokens)))
        uncached_tok = in_tok - cached_tok
        # Cached prompt tokens billed at 25% of standard input rate on Codex/OpenAI endpoints
        in_cost = (uncached_tok * in_rate + cached_tok * (in_rate * 0.25)) / 1_000_000.0
    out_cost = (out_tok * out_rate) / 1_000_000.0
    return round(in_cost + out_cost, 8), "estimated"


def extract_api_reported_cost(body: dict[str, Any], headers: Any = None) -> float | None:
    usage = body.get("usage") if isinstance(body, dict) else None
    if isinstance(usage, dict):
        for k in ("cost", "cost_usd", "total_cost"):
            if usage.get(k) is not None:
                try:
                    return float(usage[k])
                except (TypeError, ValueError):
                    pass
    if isinstance(body, dict) and body.get("cost_usd") is not None:
        try:
            return float(body["cost_usd"])
        except (TypeError, ValueError):
            pass
    if headers is not None:
        for hk in ("x-litellm-response-cost", "x-response-cost", "x-openai-cost"):
            hv = headers.get(hk)
            if hv is not None:
                try:
                    return float(hv)
                except (TypeError, ValueError):
                    pass
    return None


def register_usage_sink(sink: UsageSink) -> None:
    if sink not in _USAGE_SINKS:
        _USAGE_SINKS.append(sink)


def unregister_usage_sink(sink: UsageSink) -> None:
    if sink in _USAGE_SINKS:
        _USAGE_SINKS.remove(sink)


def clear_usage_sinks() -> None:
    _USAGE_SINKS.clear()


def get_recent_in_memory_usage() -> list[AiUsageEvent]:
    return list(_IN_MEMORY_RECENT)


async def emit_usage_event(event: AiUsageEvent) -> None:
    _IN_MEMORY_RECENT.append(event)
    if len(_IN_MEMORY_RECENT) > _MAX_IN_MEMORY:
        del _IN_MEMORY_RECENT[: len(_IN_MEMORY_RECENT) - _MAX_IN_MEMORY]
    for sink in list(_USAGE_SINKS):
        try:
            res = sink(event)
            if inspect.isawaitable(res):
                await res
        except Exception as exc:
            logger.warning("AI usage sink callback error: %s", exc)
