"""On-demand diagnostics service for individual proxies, LLM providers, and health checks."""
from __future__ import annotations

import time
from typing import Any

import httpx
from fastapi import HTTPException

from backend.app.services.usage_service import install_usage_sink
from backend.config import get_config_store, get_proxy_pool, mask_proxy_entry
from backend.db.engine import get_session
from backend.db.repository import save_proxy_test_results
from backend.engine.llm_client import LlmClient
from backend.notifications.telegram import get_telegram_notifier
from backend.proxy_pool import _sanitize_error_reason
from backend.scheduler.adapters import check_single_provider_health, get_lol_stats_service
from backend.scheduler.events import get_event_bus, iso_now

PROXY_TEST_ENDPOINTS: tuple[str, ...] = (
    "https://api.ipify.org?format=json",
    "https://httpbin.org/ip",
)
VALID_PROVIDERS = frozenset({"raybet", "lol_stats", "jev", "llm"})


def _extract_exit_ip(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            ip = str(data.get("ip") or data.get("origin") or "").strip()
            if ip:
                return ip.split(",")[0].strip()
    except Exception:
        pass
    return ""


async def test_proxy_by_index(index: int, *, timeout_sec: float = 10.0) -> dict[str, Any]:
    store = get_config_store()
    pool = get_proxy_pool()
    pool.sync_proxies(store.all_configured_proxies())
    try:
        raw_proxy = pool.get_proxy_by_index(index)
    except IndexError:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy proxy ở vị trí #{index + 1}")

    masked = mask_proxy_entry(raw_proxy)
    t0 = time.perf_counter()
    last_err = ""
    for url in PROXY_TEST_ENDPOINTS:
        try:
            async with httpx.AsyncClient(proxy=raw_proxy, timeout=timeout_sec) as client:
                resp = await client.get(url)
            ms = int((time.perf_counter() - t0) * 1000)
            if resp.status_code == 407:
                last_err = "HTTP 407 Proxy Authentication Required"
                break
            if resp.status_code == 200:
                exit_ip = _extract_exit_ip(resp)
                status_rows = pool.record_test_result(
                    raw_proxy,
                    ok=True,
                    latency_ms=ms,
                    exit_ip=exit_ip or None,
                    tested_at=iso_now(),
                )
                try:
                    async with get_session() as session:
                        await save_proxy_test_results(session, pool.export_test_results())
                except Exception:
                    pass
                ip_part = f" • IP {exit_ip}" if exit_ip else ""
                return {
                    "ok": True,
                    "index": index,
                    "proxy": masked,
                    "latency_ms": ms,
                    "exit_ip": exit_ip or None,
                    "message": f"Proxy #{index + 1} kết nối thành công ({ms} ms{ip_part}).",
                    "proxy_pool_status": status_rows,
                }
            last_err = f"HTTP {resp.status_code}"
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            break

    ms = int((time.perf_counter() - t0) * 1000)
    safe_err = _sanitize_error_reason(last_err) or "Kết nối thất bại"
    status_rows = pool.record_test_result(
        raw_proxy,
        ok=False,
        reason=safe_err,
        latency_ms=ms,
        tested_at=iso_now(),
    )
    try:
        async with get_session() as session:
            await save_proxy_test_results(session, pool.export_test_results())
    except Exception:
        pass
    return {
        "ok": False,
        "index": index,
        "proxy": masked,
        "latency_ms": ms,
        "exit_ip": None,
        "message": f"Proxy #{index + 1} lỗi: {safe_err}",
        "proxy_pool_status": status_rows,
    }


def select_proxy_by_index(index: int) -> dict[str, Any]:
    store = get_config_store()
    pool = get_proxy_pool()
    pool.sync_proxies(store.all_configured_proxies())
    try:
        raw_proxy = pool.get_proxy_by_index(index)
        status_rows = pool.select_active_index(index)
    except IndexError:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy proxy ở vị trí #{index + 1}")

    if store.settings.proxy_enabled:
        try:
            get_lol_stats_service(proxy_url=raw_proxy)
        except Exception:
            pass

    masked = mask_proxy_entry(raw_proxy)
    return {
        "status": "ok",
        "active_index": index,
        "active_proxy": masked,
        "message": f"Đã chuyển sang dùng Proxy #{index + 1} ({masked}).",
        "proxy_pool_status": status_rows,
    }


async def test_llm_provider(slot: str, model: str | None = None) -> dict[str, Any]:
    try:
        install_usage_sink()
    except Exception:
        pass
    client = LlmClient()
    return await client.test_provider(slot, model_override=model)


async def check_provider_individually(provider_name: str) -> dict[str, Any]:
    name = (provider_name or "").strip().lower()
    if name not in VALID_PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail=f"Nhà cung cấp không hợp lệ: {provider_name} (chỉ hỗ trợ raybet, lol_stats, jev, llm)",
        )

    bus = get_event_bus()
    account, health = await check_single_provider_health(name, force_ai_ping=True)
    bus.state.providers[name] = health

    if name == "raybet" and isinstance(account, dict):
        bus.state.account_balance_k = float(account.get("balance_k") or 0.0)
        bus.state.account_session_valid = bool(account.get("session_valid", False))
        bus.state.token_expires_in_sec = account.get("token_expires_in_sec")
        bus.state.account_last_synced_at = account.get("last_synced_at") or iso_now()

        notifier = get_telegram_notifier()
        if bus.state.account_session_valid:
            await notifier.notify_session_recovered(
                str(account.get("username") or "truongfiu"),
                bus.state.account_balance_k,
            )
        else:
            await notifier.notify_session_expired(health.message or "Phiên Raybet hết hạn")

    return {
        "provider": name,
        "health": health.to_dict(),
        "account": account,
        "providers": {k: v.to_dict() for k, v in bus.state.providers.items()},
    }
