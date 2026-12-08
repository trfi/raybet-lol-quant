"""Live LLM model catalog fetcher enriched with per-1M-token USD pricing metadata."""
from __future__ import annotations

import time
from typing import Any

import httpx

from backend.config import load_llm_credentials
from backend.engine.usage_tracker import LLM_MODEL_LABELS, get_model_pricing_per_1m

DEFAULT_LLM_MODEL = "gpt-6.2-astra"
PREFERRED_LLM_MODELS: tuple[str, ...] = (
    "gpt-6.2-astra",
    "gpt-6.2-sol",
    "gpt-6.1-terra",
    "gpt-reserve",
    "gpt-6.1-sol",
    "gpt-6-astra",
    "gpt-6-sol",
    "gpt-6-luna",
)

_MODELS_CACHE: tuple[float, list[dict[str, Any]]] | None = None
_MODELS_CACHE_TTL_SEC = 180.0


def _format_model_entry(model_id: str, display_name: str = "", description: str = "") -> dict[str, Any]:
    in_price, out_price = get_model_pricing_per_1m("llm", model_id)
    base_label = display_name.strip() or LLM_MODEL_LABELS.get(model_id) or model_id
    label = f"{base_label} — {description.strip()}" if description and base_label == display_name.strip() else base_label
    return {
        "id": model_id,
        "label": label,
        "input_price_per_1m_usd": in_price,
        "output_price_per_1m_usd": out_price,
        "is_default": model_id == DEFAULT_LLM_MODEL,
    }


def _fallback_models() -> list[dict[str, Any]]:
    return [_format_model_entry(mid) for mid in PREFERRED_LLM_MODELS]


async def list_available_llm_models(
    proxy_url: str | None = None,
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    global _MODELS_CACHE
    if not force_refresh and _MODELS_CACHE is not None and (time.time() - _MODELS_CACHE[0]) < _MODELS_CACHE_TTL_SEC:
        return [dict(x) for x in _MODELS_CACHE[1]]

    creds = load_llm_credentials()
    if not creds.is_configured:
        return _fallback_models()

    base_url = creds.base_url.rstrip("/")
    client_kwargs: dict[str, Any] = {"timeout": 10.0}
    if proxy_url:
        client_kwargs["proxy"] = proxy_url

    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            resp = await client.get(
                f"{base_url}/models",
                headers={"Authorization": f"Bearer {creds.api_key}"},
            )
        if resp.status_code != 200:
            return _fallback_models()

        raw_items = resp.json().get("data") or []
        parsed: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            mid = str(item.get("id") or "").strip()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            disp = str(meta.get("display_name") or "")
            desc = str(meta.get("description") or "")
            parsed.append(_format_model_entry(mid, disp, desc))

        if not parsed:
            return _fallback_models()

        rank = {m: i for i, m in enumerate(PREFERRED_LLM_MODELS)}
        parsed.sort(key=lambda x: (rank.get(x["id"], 999), x["id"]))
        _MODELS_CACHE = (time.time(), parsed)
        return [dict(x) for x in parsed]
    except Exception:
        return _fallback_models()
