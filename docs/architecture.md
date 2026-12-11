# Raybet LOL Pre-Match Quant & 1-Click Betting Backend Architecture

## System Overview

The backend is a modular async Python stack built on FastAPI, SQLAlchemy 2.0 (async SQLite in WAL mode), and APScheduler. It coordinates four layers without coupling HTTP handlers to data scraping or quantitative modeling:

1. Configuration, multi-proxy pool, and credential loading: backend/config.py, backend/credentials.py, backend/proxy_pool.py
2. Persistent SQLite storage: backend/db/engine.py, backend/db/models.py, backend/db/repository.py
3. Notifications and 24/7 Auto-Bet engine: backend/notifications/telegram.py, backend/autobet/locks.py, backend/autobet/settlement.py, backend/autobet/engine.py
4. Background pre-match pipeline, steam detector, and SSE event bus: backend/scheduler/events.py, backend/scheduler/adapters.py, backend/scheduler/normalizer.py, backend/scheduler/steam_detector.py, backend/scheduler/pipeline.py
5. FastAPI HTTP, Auth, and SSE server: backend/app/main.py, backend/app/auth_guard.py, backend/app/schemas.py, backend/app/serializers.py, backend/app/match_serializer.py, backend/app/routes_system.py, backend/app/routes_markets.py, backend/app/routes_bets.py, backend/app/routes_autobet.py, backend/app/services/bet_service.py, backend/app/services/ledger_service.py, backend/app/services/backtest_service.py, backend/app/services/usage_service.py, backend/app/services/diagnostics_service.py

## Why These Design Decisions Were Made

### Safe Credential Isolation & Multi-Proxy Failover Pool
Raybet session tokens, login credentials, TypeSafe Jev API keys, primary/fallback LLM API keys, and optional proxy lists live locally in data/localStorage.json, data/account-login.txt, data/typesafe-api-key.txt, data/llm-api.txt, data/llm-api-2.txt, and data/rotate-proxy.txt (or data/proxies.txt). The loaders load_raybet_credentials, load_llm_credentials, load_llm_fallback_credentials, load_proxy_file_entries, and load_jev_credentials read these files server-side only (falling back to environment variables on Dokploy). API routes expose masked status indicators via RuntimeConfigStore.public_config_dict and mask_proxy_entry so raw keys, JWTs, bot tokens, and proxy passwords never enter API responses, error logs, or the frontend bundle.
- Multi-Proxy Failover (backend/proxy_pool.py): normalize_proxy_entry accepts standard http/https/socks5/socks5h URLs, user:pass@host:port, host:port:user:pass (URL-encoding special characters/colons in passwords), and host:port. ProxyPoolManager maintains an ordered static/rotating/backup proxy pool with 300s failure cooldowns and credential-sanitized last_error tracking. RaybetClient, RateLimitedHttpClient (LoL Stats), TelegramNotifier / TelegramCommandPoller, and LlmClient automatically report proxy/407 errors and fail over to the next healthy proxy; POST /api/system/proxies/reset clears cooldowns on demand.

### SQLite WAL Mode Persistence, Migrations, Delta Snapshots & Online Backups
SQLite with PRAGMA journal_mode=WAL, synchronous=NORMAL, foreign_keys=ON, and busy_timeout=5000 (configured in _configure_sqlite_pragma) allows the background APScheduler scan pipeline to write match records, market odds snapshots, and prediction signals concurrently while the FastAPI server serves dashboard reads and SSE streams without database lock contention.
- Idempotent schema evolution: init_db runs _run_sqlite_migrations checking PRAGMA table_info before issuing ALTER TABLE statements, upgrading existing runtime databases without data loss.
- Delta snapshotting & retention: add_market_snapshots marks the first snapshot per selection as is_opening=True and skips unchanged odds (< 1e-4 diff) within 60 minutes to control DB growth. archive_stale_matches transitions departed pre-match fixtures to started, clears stale predictions, marks closing snapshots (is_closing=True), and stamps closing_odds / closing_devig_prob / clv_pct on matching BetLedgerRecord rows via stamp_closing_lines_for_match.
- Daily maintenance & online backups: APScheduler runs run_daily_db_maintenance at 03:30 Asia/Ho_Chi_Minh to prune non-opening/non-closing snapshots older than snapshot_retention_days and create a hot SQLite online backup via backup_sqlite_db (sqlite3 .backup + PRAGMA optimize, retaining 7 days). Operators can also trigger backups on demand via POST /api/system/backup.

### Strict Dry-Run Default, 1-Click Execution & Option 1 Auto-Bet Guardrails
The connected Raybet account holds real VND(K) balance. To prevent unintended real-money wagers:
- Startup lifespan forces dry_run_default=True and defaults allow_live_execution=False.
- Every bet preview (preview_bet) re-checks live odds, market suspension status, min/max stake bounds, and configured max_single_stake_k caps.
- Bet placement (place_bet) rejects live requests with HTTP 403 unless all four gates hold simultaneously: mode equals live, dry_run is False, confirm_live is True, and runtime allow_live_execution is True. Live and Auto-Bet stakes are floored to integer VND(K) (respecting the 34 K Raybet minimum) so wire payloads always match ledger stakes.
- Odds drift exceeding max_odds_drift_pct or suspended markets fail fast with HTTP 409 before any order submission.
- Dry-Run bets are persisted to bet_ledger with mode=dry_run and never invoke live order placement.
- 24/7 Auto-Bet (backend/autobet/engine.py, backend/autobet/locks.py) enforces Lock 1 (strict exact market/selection anti-duplicate), Lock 2 (UTC+7 daily max stake and stop-loss), Lock 3 (Tier whitelist, min Winrate/EV, and showmatch/low-reliability exclusion), plus optional Time-to-Start window and Adverse Steam Move guards. Option 1 Correlation Group Kelly Haircut never caps bet count per match so distinct qualifying prop markets all receive 100% Kelly; only 2nd+ bets in the same correlation group and direction receive a soft integer-floored haircut (factor ** count, clamped >= min_stake_k). All Auto-Bet decisions persist to auto_bet_decisions so logs survive restarts.

### Decoupled Pipeline Scheduling, Steam Detection, Telegram 2-Way & SSE Progress
PreMatchPipeline executes under an asyncio lock so overlapping scheduled intervals and manual POST /api/pipeline/run triggers never corrupt state or hammer upstream APIs. Per-match historical enrichment and Quant/Jev/LLM evaluation run concurrently under asyncio.Semaphore(3) with serialized SQLite writes. Stage transitions (scraping_raybet, fetching_lol_stats, running_quant_jev_llm, saving_signals, idle) are broadcast via PipelineEventBus to GET /api/pipeline/events (Server-Sent Events) with periodic heartbeats. SchedulerManager.sync_next_run_at keeps PipelineState.next_run_at synchronized with APScheduler on reschedule, after every PreMatchPipeline.run_once completion, and on APScheduler job execution/error/missed events.
- One-shot Auto-Scan Resume Timer: when auto-scan is paused with scheduler_resume_at set (persisted in SQLite app_settings), SchedulerManager.reschedule registers a one-shot APScheduler DateTrigger job (prematch_lol_auto_resume). At the target UTC time (or immediately on startup if the server was offline past the target time), _execute_scheduled_resume enables scheduler_enabled, clears scheduler_resume_at in SQLite, restores the periodic interval job, and triggers an immediate scan (trigger="scheduled_resume"). Manually enabling scheduler_enabled always clears any pending resume timer.
- Explicit session validity: PipelineState.account_session_valid defaults to None; once live health checks run, an explicit False is never masked by on-disk credential presence in GET /api/system/status.
- Steam Move detection: backend/scheduler/steam_detector.py compares fresh de-vigged probabilities (latest snapshot within max(15m, 1.5 * scan_interval) to eliminate ghost re-alerts) against the window_min baseline, caches adverse sharp moves (60-minute TTL) for Auto-Bet protection, collapses 2-way mirrors into 1 entry per market deduplicated by snapshot ID, filters Telegram delivery to primary rounds (Toàn trận / R1) on reliable matches (>= 0.40) or markets with active Tier S/A/B signals / pending bets, and sends 1 consolidated Telegram alert per match via notify_match_steam_batch (flagging adverse direction only when conflicting with user signals/bets).
- Auto-Sync Bankroll: when auto_sync_bankroll is enabled and live balance is positive, PreMatchPipeline clamps cfg.bankroll_k into [bankroll_min_floor_k, bankroll_max_cap_k] and persists runtime settings.
- Telegram Daily Digest & 2-Way Commands: APScheduler runs run_daily_telegram_digest at 23:55 Asia/Ho_Chi_Minh. When telegram_commands_enabled is True, TelegramCommandPoller long-polls getUpdates, strictly authorizes str(msg.chat.id) == str(cfg.telegram_chat_id), and handles /status, /pnl, /bets, /pause, and /resume.
- Opt-in SocketCluster listener: when socketcluster_enabled is True, backend/providers/raybet/socket_listener.py subscribes to private R.<user_id> settlement pushes (guess.win, guess.refund) to settle orders immediately via settle_single_bet_by_order_id.

### Provider Adapters and Graceful Degradation
backend/scheduler/adapters.py isolates upstream module interfaces for backend/providers/raybet, backend/providers/lol_stats, and backend/engine. Each provider reports independent health status (healthy, degraded, offline, unconfigured) and latency so temporary degradation in one data or AI provider does not crash the dashboard or hide cached pre-match signals.

## API Surface Summary

Full JSON schemas are specified in docs/api_contract.md. Key endpoints:
- GET /health and GET /api/health: unauthenticated liveness probes for Docker/Dokploy
- GET /api/auth/status and POST /api/auth/login: HMAC-signed Bearer authentication middleware (backend/app/auth_guard.py) enforced whenever DASHBOARD_PASSWORD is set
- GET /api/system/status: account balance, 4-provider health, scheduler state, safety settings, and dashboard KPIs
- POST /api/system/refresh-auth, POST /api/system/credentials/raybet, POST /api/system/proxies/reset, and POST /api/system/backup: live session validation (with force_ai_ping=True), 4-provider checks, hot Raybet localStorage/token updates, proxy pool cooldown reset, and on-demand SQLite online backup
- GET /api/autobet/status and POST /api/autobet/run: 24/7 Auto-Bet state, bankroll safety locks (anti-duplicate + Option 1 correlation haircut metadata, UTC+7 daily max stake and daily stop-loss, Tier/reliability/time-window/steam guards), persisted decision log, and manual evaluation trigger
- POST /api/notifications/telegram/test: Telegram Bot alert connectivity test (backend/notifications/telegram.py)
- POST /api/pipeline/run: asynchronous manual scan trigger
- GET /api/pipeline/events: Server-Sent Events progress stream
- GET /api/config and PATCH /api/config: persisted runtime configuration (ordered proxy_urls failover list, proxy_pool_status, interval, bankroll/auto-sync, Kelly, Option 1 haircut, time window, steam guard, Telegram digest/commands, SocketCluster, snapshot retention, risk caps, live arming, llm_model, llm_fallback_enabled, llm_fallback_model)
- GET /api/config/llm-models: dynamic primary & fallback LLM model catalogs with per-1M token pricing metadata from backend/engine/llm_models.py
- GET /api/usage/ai: aggregated LLM and TypeSafe Jev token usage, question counts, USD spend totals, 24h cost, per-model breakdown, and recent 50 API call logs persisted in ai_usage_logs via backend/app/services/usage_service.py
- GET /api/diagnostics/daily-review: auth-guarded read-only operational diagnostics (24h pipeline runs with credential-scrubbed errors, 24h Auto-Bet decision summary & top 15 reasons, market snapshot stats, top 20 unmodelable markets, and unbounded SQL bet totals) via backend/app/services/diagnostics_service.py without querying app_settings
- GET /api/signals: ranked pre-match bet recommendations filterable by win probability, EV, market category, tier, search, tournament, hide_low_data, and sort_by, annotated with already_placed / placed_modes
- GET /api/matches and GET /api/matches/{match_id}: upcoming pre-match LOL slate and full per-round market explorer with odds movement and historical stats
- POST /api/bets/preview, POST /api/bets/place, GET /api/bets, GET /api/bets/export.csv, POST /api/bets/{bet_id}/cancel, POST /api/bets/{bet_id}/settle: 1-click bet verification, guarded execution, Dry-Run cancellation (rejecting Live or settled bets with HTTP 400), UTC+7 equity curve, CLV summary, 5 performance breakdowns, and UTF-8-BOM CSV export
- GET /api/backtest/latest and POST /api/backtest/run: walk-forward historical simulation and real-odds replay backtest with CLV and calibration suggestions

## Startup Tooling

start.ps1 launches uvicorn backend.app.main:app on port 8000 using .venv/Scripts/python.exe and starts the Vite frontend dev server in frontend/ on port 5173, stopping both child processes cleanly on exit. Pass -BackendOnly to launch only the FastAPI server.
