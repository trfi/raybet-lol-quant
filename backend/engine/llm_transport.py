"""Proxy-aware HTTP transport, chat completion compatibility retries, and endpoint probing for LLM providers."""
from __future__ import annotations

import time
from typing import Any

import httpx

from backend.config import get_config_store
from backend.engine.llm_prompts import record_llm_usage
from backend.proxy_pool import get_proxy_pool, is_proxy_error


def proxy_candidates() -> list[str | None]:
    proxies = get_config_store().effective_proxies()
    return list(proxies) if proxies else [None]


async def http_get_with_failover(url: str, *, headers: dict[str, str], timeout: float) -> httpx.Response:
    pool = get_proxy_pool()
    last_exc: Exception | None = None
    for current_proxy in proxy_candidates():
        client_kwargs: dict[str, Any] = {"timeout": timeout}
        if current_proxy:
            client_kwargs["proxy"] = current_proxy
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.get(url, headers=headers)
            if resp.status_code == 407:
                raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
            if current_proxy:
                pool.report_success(current_proxy)
            return resp
        except Exception as exc:
            last_exc = exc
            if current_proxy and is_proxy_error(exc):
                pool.report_failure(current_proxy, str(exc))
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise httpx.ConnectError("No available proxy for LLM GET request")


async def http_post_with_failover(
    url: str,
    *,
    headers: dict[str, str],
    json_body: dict[str, Any],
    timeout: float,
) -> httpx.Response:
    pool = get_proxy_pool()
    last_exc: Exception | None = None
    for current_proxy in proxy_candidates():
        client_kwargs: dict[str, Any] = {"timeout": timeout}
        if current_proxy:
            client_kwargs["proxy"] = current_proxy
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                resp = await client.post(url, headers=headers, json=json_body)
            if resp.status_code == 407:
                raise httpx.ProxyError("HTTP 407 Proxy Authentication Required")
            if current_proxy:
                pool.report_success(current_proxy)
            return resp
        except Exception as exc:
            last_exc = exc
            if current_proxy and is_proxy_error(exc):
                pool.report_failure(current_proxy, str(exc))
                continue
            raise
    if last_exc is not None:
        raise last_exc
    raise httpx.ConnectError("No available proxy for LLM POST request")


async def post_chat_completion(
    *,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: float,
    compat_retry: bool = False,
) -> tuple[httpx.Response | None, int]:
    url = f"{base_url}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    msgs = [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}]
    variants: list[dict[str, Any]] = [
        {"model": model, "messages": msgs, "response_format": {"type": "json_object"}, "reasoning_effort": "low"}
    ]
    if compat_retry:
        variants.append({"model": model, "messages": msgs, "response_format": {"type": "json_object"}})
        variants.append({"model": model, "messages": msgs})

    last_resp: httpx.Response | None = None
    total_ms = 0
    for idx, payload in enumerate(variants):
        t0 = time.perf_counter()
        resp = await http_post_with_failover(url, headers=headers, json_body=payload, timeout=timeout)
        total_ms = int((time.perf_counter() - t0) * 1000)
        last_resp = resp
        if resp.status_code == 200:
            return resp, total_ms
        if resp.status_code in (400, 422) and idx + 1 < len(variants):
            continue
        return resp, total_ms
    return last_resp, total_ms


async def probe_models_endpoint(base_url: str, api_key: str) -> tuple[bool, int | None, list[str], int, str]:
    t0 = time.perf_counter()
    try:
        resp = await http_get_with_failover(f"{base_url}/models", headers={"Authorization": f"Bearer {api_key}"}, timeout=12.0)
        ms = int((time.perf_counter() - t0) * 1000)
        if resp.status_code == 200:
            raw = resp.json()
            items = raw.get("data") or raw.get("models") or [] if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            ids = [str(m.get("id") if isinstance(m, dict) else m).strip() for m in items if (isinstance(m, dict) and m.get("id")) or isinstance(m, str)]
            return True, 200, [i for i in ids if i], ms, ""
        return False, resp.status_code, [], ms, f"HTTP {resp.status_code}"
    except Exception as exc:
        return False, None, [], int((time.perf_counter() - t0) * 1000), type(exc).__name__


async def run_provider_test(
    slot_norm: str,
    label: str,
    base_url: str,
    api_key: str,
    target_model: str,
    timeout_sec: float,
) -> dict[str, Any]:
    if not (base_url and api_key):
        return {
            "ok": False, "provider_slot": slot_norm, "configured": False, "model": target_model,
            "resolved_model": "", "latency_ms": 0, "status_code": None,
            "message": f"{label} chưa được cấu hình thông tin kết nối.",
        }
    t0 = time.perf_counter()
    try:
        resp, ms = await post_chat_completion(
            base_url=base_url, api_key=api_key, model=target_model,
            system_prompt="Reply with valid JSON only.", user_prompt='Return exactly {"ok": true}',
            timeout=min(18.0, timeout_sec), compat_retry=True,
        )
        if resp is None:
            return {"ok": False, "provider_slot": slot_norm, "configured": True, "model": target_model, "resolved_model": "", "latency_ms": ms, "status_code": None, "message": f"{label} không nhận được phản hồi."}
        if resp.status_code != 200:
            err_excerpt = ""
            try:
                eb = resp.json()
                if isinstance(eb, dict):
                    eo = eb.get("error")
                    err_excerpt = str(eo.get("message") or "") if isinstance(eo, dict) else str(eo or eb.get("detail") or eb.get("message") or "")
            except Exception:
                err_excerpt = (resp.text or "").strip()
            err_excerpt = err_excerpt[:140].strip()
            msg = f"{label} lỗi HTTP {resp.status_code}" + (f": {err_excerpt}" if err_excerpt else "")
            return {"ok": False, "provider_slot": slot_norm, "configured": True, "model": target_model, "resolved_model": "", "latency_ms": ms, "status_code": resp.status_code, "message": msg}
        body = resp.json()
        resolved = str(body.get("model") or target_model)
        await record_llm_usage(body, resp.headers, resolved, "", ms, call_type="healthcheck")
        choices = body.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return {"ok": False, "provider_slot": slot_norm, "configured": True, "model": target_model, "resolved_model": resolved, "latency_ms": ms, "status_code": 200, "message": f"{label} trả phản hồi không hợp lệ (thiếu choices)."}
        return {"ok": True, "provider_slot": slot_norm, "configured": True, "model": target_model, "resolved_model": resolved, "latency_ms": ms, "status_code": 200, "message": f"{label} hoạt động tốt ({resolved} • {ms} ms)."}
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        return {"ok": False, "provider_slot": slot_norm, "configured": True, "model": target_model, "resolved_model": "", "latency_ms": ms, "status_code": None, "message": f"{label} lỗi kết nối ({type(exc).__name__})."}
