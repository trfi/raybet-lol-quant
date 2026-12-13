"""FastAPI application entry point and lifespan manager."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.app.auth_guard import DashboardAuthMiddleware, auth_router
from backend.app.routes_autobet import router as autobet_router
from backend.app.routes_bets import router as bets_router
from backend.app.routes_markets import router as markets_router
from backend.app.routes_system import router as system_router
from backend.app.services.usage_service import install_usage_sink
from backend.config import get_config_store, get_proxy_pool
from backend.db.engine import close_db, get_session, init_db
from backend.db.repository import (
    load_proxy_test_results,
    load_runtime_settings,
    prune_non_prematch_predictions,
)
from backend.notifications.telegram import get_telegram_command_poller
from backend.providers.raybet.socket_listener import get_socket_listener
from backend.scheduler.adapters import check_all_providers_health
from backend.scheduler.events import get_event_bus
from backend.scheduler.pipeline import get_scheduler_manager


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await init_db()
    store = get_config_store()
    async with get_session() as session:
        saved = await load_runtime_settings(session)
        for key, val in saved.items():
            if hasattr(store.settings, key) and val is not None:
                setattr(store.settings, key, val)
        cached_proxy_tests = await load_proxy_test_results(session)
        await prune_non_prematch_predictions(session)

    pool = get_proxy_pool()
    pool.sync_proxies(store.all_configured_proxies())
    pool.load_test_results(cached_proxy_tests)

    # Always enforce safe defaults on startup
    store.settings.dry_run_default = True
    install_usage_sink()

    account, providers = await check_all_providers_health(force_ai_ping=False)
    bus = get_event_bus()
    bus.state.providers = providers
    bus.state.account_balance_k = float(account.get("balance_k") or 0.0)
    bus.state.account_session_valid = bool(account.get("session_valid", False))
    bus.state.token_expires_in_sec = account.get("token_expires_in_sec")
    bus.state.account_last_synced_at = account.get("last_synced_at")

    manager = get_scheduler_manager()
    manager.start()

    tg_poller = get_telegram_command_poller()
    tg_poller.start()

    socket_listener = get_socket_listener()
    socket_listener.start()
    try:
        yield
    finally:
        await socket_listener.stop()
        await tg_poller.stop()
        manager.shutdown()
        await close_db()


def create_app() -> FastAPI:
    cfg = get_config_store().settings
    app = FastAPI(
        title="Raybet LOL Pre-Match Quant & 1-Click Betting Desk",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.add_middleware(DashboardAuthMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth_router)
    app.include_router(system_router)
    app.include_router(markets_router)
    app.include_router(bets_router)
    app.include_router(autobet_router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    dist_dir = cfg.project_root / "frontend" / "dist"
    assets_dir = dist_dir / "assets"
    index_file = dist_dir / "index.html"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")
    if index_file.exists():
        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/") or full_path == "api":
                raise HTTPException(status_code=404, detail="Not Found")
            candidate = dist_dir / full_path
            if full_path and candidate.is_file() and dist_dir.resolve() in candidate.resolve().parents:
                return FileResponse(str(candidate))
            return FileResponse(str(index_file))

    return app


app = create_app()
