"""Live LLM model catalog fetcher enriched with per-1M-token USD pricing metadata."""
from __future__ import annotations

import time
from typing import Any

import httpx

from backend.config import get_config_store, load_llm_credentials, load_llm_fallback_credentials
from backend.engine.usage_tracker import LLM_MODEL_LABELS, get_model_pricing_per_1m
from backend.proxy_pool import get_proxy_pool, is_proxy_error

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

_MODELS_CACHE: tuple[float, str, list[dict[str, Any]]] | None = None
_FALLBACK_MODELS_CACHE: tuple[float, str, str, list[dict[str, Any]]] | None = None
_MODELS_CACHE_TTL_SEC = 180.0


def _format_model_entry(
    model_id: str,
    display_name: str = "",
    description: str = "",
    *,
    default_model: str = DEFAULT_LLM_MODEL,
) -> dict[str, Any]:
    in_price, out_price = get_model_pricing_per_1m("llm", model_id)
    base_label = display_name.strip() or LLM_MODEL_LABELS.get(model_id) or model_id
    label = f"{base_label} — {description.strip()}" if description and base_label == display_name.strip() else base_label
    return {
        "id": model_id,
        "label": label,
        "input_price_per_1m_usd": in_price,
        "output_price_per_1m_usd": out_price,
        "is_default": bool(default_model and model_id == default_model),
    }


def _fallback_models() -> list[dict[str, Any]]:
    return [_format_model_entry(mid) for mid in PREFERRED_LLM_MODELS]


def _resolve_proxy_candidates(proxy_url: str | None) -> list[str | None]:
    if not proxy_url:
        return [None]
    pool = get_proxy_pool()
    ordered = pool.get_ordered_proxies()
    if not ordered:
        ordered = get_config_store().effective_proxies()
    if proxy_url in ordered:
        return list(ordered)
    return [proxy_url, *(p for p in ordered if p != proxy_url)]


async def _fetch_models_payload(base_url: str, api_key: str, proxy_url: str | None = None) -> Any | None:
    pool = get_proxy_pool()
    proxies = _resolve_proxy_candidates(proxy_url)
    for current_proxy in proxies:
        client_kwargs: dict[str, Any] = {"timeout": 10.0}
        if current_proxy:
            client_kwargs["proxy"] = current_proxy
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.get(
                    f"{base_url}/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
            if resp.status_code == 407:
                raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
            if current_proxy:
                pool.report_success(current_proxy)
            if resp.status_code != 200:
                return None
            return resp.json()
        except Exception as exc:
            if current_proxy and is_proxy_error(exc):
                pool.report_failure(current_proxy, str(exc))
                continue
            return None
    return None


def _parse_model_entries(raw_json: Any, *, default_model: str = DEFAULT_LLM_MODEL) -> list[dict[str, Any]]:
    if isinstance(raw_json, dict):
        raw_items = raw_json.get("data") or raw_json.get("models") or []
    elif isinstance(raw_json, list):
        raw_items = raw_json
    else:
        raw_items = []

    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_items:
        if isinstance(item, str):
            mid = item.strip()
            disp = ""
            desc = ""
        elif isinstance(item, dict):
            mid = str(item.get("id") or "").strip()
            meta = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            disp = str(meta.get("display_name") or item.get("display_name") or "")
            desc = str(meta.get("description") or item.get("description") or "")
        else:
            continue
        if not mid or mid in seen:
            continue
        seen.add(mid)
        parsed.append(_format_model_entry(mid, disp, desc, default_model=default_model))
    return parsed


async def list_available_llm_models(
    proxy_url: str | None = None,
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    global _MODELS_CACHE
    creds = load_llm_credentials(data_dir=get_config_store().settings.data_dir)
    if not creds.is_configured:
        return _fallback_models()

    base_url = creds.base_url.rstrip("/")
    if (
        not force_refresh
        and _MODELS_CACHE is not None
        and (time.time() - _MODELS_CACHE[0]) < _MODELS_CACHE_TTL_SEC
        and _MODELS_CACHE[1] == base_url
    ):
        return [dict(x) for x in _MODELS_CACHE[2]]

    raw_json = await _fetch_models_payload(base_url, creds.api_key, proxy_url=proxy_url)
    if raw_json is None:
        return _fallback_models()

    parsed = _parse_model_entries(raw_json, default_model=DEFAULT_LLM_MODEL)
    if not parsed:
        return _fallback_models()

    rank = {m: i for i, m in enumerate(PREFERRED_LLM_MODELS)}
    parsed.sort(key=lambda x: (rank.get(x["id"], 999), x["id"]))
    _MODELS_CACHE = (time.time(), base_url, parsed)
    return [dict(x) for x in parsed]


async def list_available_fallback_llm_models(
    proxy_url: str | None = None,
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    global _FALLBACK_MODELS_CACHE
    creds = load_llm_fallback_credentials(data_dir=get_config_store().settings.data_dir)
    if not creds.is_configured:
        return []

    base_url = creds.base_url.rstrip("/")
    default_mid = (getattr(creds, "model", "") or "").strip()
    if (
        not force_refresh
        and _FALLBACK_MODELS_CACHE is not None
        and (time.time() - _FALLBACK_MODELS_CACHE[0]) < _MODELS_CACHE_TTL_SEC
        and _FALLBACK_MODELS_CACHE[1] == base_url
        and _FALLBACK_MODELS_CACHE[2] == default_mid
    ):
        return [dict(x) for x in _FALLBACK_MODELS_CACHE[3]]

    raw_json = await _fetch_models_payload(base_url, creds.api_key, proxy_url=proxy_url)
    parsed = _parse_model_entries(raw_json, default_model=default_mid) if raw_json is not None else []

    if default_mid and not any(entry["id"] == default_mid for entry in parsed):
        parsed.insert(0, _format_model_entry(default_mid, default_model=default_mid))

    if parsed:
        parsed.sort(key=lambda x: (0 if default_mid and x["id"] == default_mid else 1, x["id"]))
        _FALLBACK_MODELS_CACHE = (time.time(), base_url, default_mid, parsed)
    return [dict(x) for x in parsed]
