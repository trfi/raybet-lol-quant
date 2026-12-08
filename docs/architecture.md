# Raybet LOL Pre-Match Quant & 1-Click Betting Backend Architecture

## System Overview

The backend is a modular async Python stack built on FastAPI, SQLAlchemy 2.0 (async SQLite in WAL mode), and APScheduler. It coordinates four layers without coupling HTTP handlers to data scraping or quantitative modeling:

1. Configuration and credential loading: backend/config.py, backend/credentials.py
2. Persistent SQLite storage: backend/db/engine.py, backend/db/models.py, backend/db/repository.py
3. Notifications and 24/7 Auto-Bet engine: backend/notifications/telegram.py, backend/autobet/locks.py, backend/autobet/settlement.py, backend/autobet/engine.py
4. Background pre-match pipeline and SSE event bus: backend/scheduler/events.py, backend/scheduler/adapters.py, backend/scheduler/normalizer.py, backend/scheduler/pipeline.py
5. FastAPI HTTP, Auth, and SSE server: backend/app/main.py, backend/app/auth_guard.py, backend/app/schemas.py, backend/app/serializers.py, backend/app/match_serializer.py, backend/app/routes_system.py, backend/app/routes_markets.py, backend/app/routes_bets.py, backend/app/routes_autobet.py, backend/app/services/bet_service.py, backend/app/services/ledger_service.py, backend/app/services/backtest_service.py, backend/app/services/usage_service.py

## Why These Design Decisions Were Made

### Safe Credential Isolation
Raybet session tokens, login credentials, TypeSafe Jev API keys, and LLM API keys live locally in data/localStorage.json, data/account-login.txt, data/typesafe-api-key.txt, and data/llm-api.txt. The loaders load_raybet_credentials, load_llm_credentials, and load_jev_credentials read these files server-side only. API routes expose masked status indicators via RuntimeConfigStore.public_config_dict and mask_proxy_url so raw keys, JWTs, and proxy passwords never enter API responses or the frontend bundle.

### SQLite WAL Mode Persistence
SQLite with PRAGMA journal_mode=WAL, synchronous=NORMAL, foreign_keys=ON, and busy_timeout=5000 (configured in _configure_sqlite_pragma) allows the background APScheduler scan pipeline to write match records, market odds snapshots, and prediction signals concurrently while the FastAPI server serves dashboard reads and SSE streams without database lock contention.

### Strict Dry-Run Default and 1-Click Execution Guardrails
The connected Raybet account holds real VND(K) balance. To prevent unintended real-money wagers:
- Startup lifespan forces dry_run_default=True and defaults allow_live_execution=False.
- Every bet preview (preview_bet) re-checks live odds, market suspension status, min/max stake bounds, and configured max_single_stake_k caps.
- Bet placement (place_bet) rejects live requests with HTTP 403 unless all four gates hold simultaneously: mode equals live, dry_run is False, confirm_live is True, and runtime allow_live_execution is True.
- Odds drift exceeding max_odds_drift_pct or suspended markets fail fast with HTTP 409 before any order submission.
- Dry-Run bets are persisted to bet_ledger with mode=dry_run and never invoke live order placement.

### Decoupled Pipeline Scheduling and Real-Time SSE Progress
PreMatchPipeline executes under an asyncio lock so overlapping scheduled intervals and manual POST /api/pipeline/run triggers never corrupt state or hammer upstream APIs. Stage transitions (scraping_raybet, fetching_lol_stats, running_quant_jev_llm, saving_signals, idle) are broadcast via PipelineEventBus to GET /api/pipeline/events (Server-Sent Events) with periodic heartbeats for browser reliability.

### Provider Adapters and Graceful Degradation
backend/scheduler/adapters.py isolates upstream module interfaces for backend/providers/raybet, backend/providers/lol_stats, and backend/engine. Each provider reports independent health status (healthy, degraded, offline, unconfigured) and latency so temporary degradation in one data or AI provider does not crash the dashboard or hide cached pre-match signals.

## API Surface Summary

Full JSON schemas are specified in docs/api_contract.md. Key endpoints:
- GET /health and GET /api/health: unauthenticated liveness probes for Docker/Dokploy
- GET /api/auth/status and POST /api/auth/login: HMAC-signed Bearer authentication middleware (backend/app/auth_guard.py) enforced whenever DASHBOARD_PASSWORD is set
- GET /api/system/status: account balance, 4-provider health, scheduler state, safety settings, and dashboard KPIs
- POST /api/system/refresh-auth and POST /api/system/credentials/raybet: live session validation, 4-provider checks, and hot Raybet localStorage/token updates without container restart
- GET /api/autobet/status and POST /api/autobet/run: 24/7 Auto-Bet state, 3 bankroll safety locks (anti-duplicate per market/selection, UTC+7 daily max stake and daily stop-loss, Tier S/A and data-reliability filters), and manual evaluation trigger
- POST /api/notifications/telegram/test: Telegram Bot alert connectivity test (backend/notifications/telegram.py)
- POST /api/pipeline/run: asynchronous manual scan trigger
- GET /api/pipeline/events: Server-Sent Events progress stream
- GET /api/config and PATCH /api/config: persisted runtime configuration (proxy, interval, bankroll, Kelly, risk caps, live arming, llm_model)
- GET /api/config/llm-models: dynamic LLM model catalog with per-1M token pricing metadata from backend/engine/llm_client.py
- GET /api/usage/ai: aggregated LLM and TypeSafe Jev token usage, question counts, USD spend totals, 24h cost, per-model breakdown, and recent 50 API call logs persisted in ai_usage_logs via backend/app/services/usage_service.py
- GET /api/signals: ranked pre-match bet recommendations filterable by win probability, EV, market category, and tier
- GET /api/matches and GET /api/matches/{match_id}: upcoming pre-match LOL slate and full per-round market explorer with odds movement and historical stats
- POST /api/bets/preview, POST /api/bets/place, GET /api/bets, POST /api/bets/{bet_id}/cancel, POST /api/bets/{bet_id}/settle: 1-click bet verification, guarded execution, Dry-Run cancellation (rejecting Live or settled bets with HTTP 400), and paper/live ROI ledger
- GET /api/backtest/latest and POST /api/backtest/run: walk-forward calibration metrics and tier breakdown

## Startup Tooling

start.ps1 launches uvicorn backend.app.main:app on port 8000 using .venv/Scripts/python.exe and starts the Vite frontend dev server in frontend/ on port 5173, stopping both child processes cleanly on exit. Pass -BackendOnly to launch only the FastAPI server.
