# Raybet LOL Pre-Match Quant & Betting Desk

Async full-stack application for pre-match League of Legends odds ingestion, hybrid quant + Gemini Decision 2 + LLM prediction, 1-click guarded betting, and 24/7 Auto-Bet execution.

Stack: Python FastAPI + SQLAlchemy 2.0 (async SQLite WAL) + APScheduler (`backend/`), React 19 + TypeScript + Vite + Tailwind CSS v4 (`frontend/`), single-container Docker/Dokploy deployment (`Dockerfile`, `docker-compose.yml`).

## Critical Safety & Security Rules

1. **No Real-Money Betting During Dev/Test**: The connected Raybet account holds real VND(K) balance. Never place live bets, trigger live order endpoints, or toggle `allow_live_execution` against a live account while developing, debugging, or testing.
2. **Preserve Execution Guardrails**: Never weaken startup safety defaults (`dry_run_default=True`, `allow_live_execution=False`), the 4-gate live check in `place_bet` (`mode == "live"`, `dry_run is False`, `confirm_live is True`, runtime `allow_live_execution is True`), odds-drift/suspension HTTP 409 checks, or the 24/7 Auto-Bet bankroll/stop-loss/anti-duplicate locks in `backend/autobet/locks.py`.
3. **Strict Secret Isolation**: `data/` (Raybet `localStorage.json`, `account-login.txt`, `rotate-proxy.txt`, runtime SQLite/cache) and `.env` (API keys: `GEMINI_API_KEY`, `LLM_API_KEY`, `LLM_FALLBACK_API_KEY`, `TELEGRAM_BOT_TOKEN`, `OE_API_KEY`, `DASHBOARD_PASSWORD`) are gitignored and hold live credentials. API keys are loaded strictly from `.env` / environment variables (never from `data/`). Never read, print, log, commit, or expose raw contents of `data/` or `.env`. All credential access must go through server-side loaders in `backend/credentials.py`, with API responses masked.
4. **Protect Runtime State**: Do not modify or wipe `data/runtime/raybet.sqlite3` during automated tests; tests must use isolated temporary databases and mocked upstream providers.

## Commands (Windows PowerShell)

- **Backend tests**: `.venv\Scripts\python.exe -m pytest`
- **Frontend typecheck & production build**: `cd frontend; npm run build` (runs `tsc -b && vite build`)
- **Run local dev stack** (FastAPI `:8000` + Vite `:5173`): `.\start.ps1` (pass `-BackendOnly` for API only)
- **Production container**: `Dockerfile` builds `frontend/dist` and runs `uvicorn backend.app.main:app` on port `8000` with persistent `/app/data` volume.

## Repository Layout

- `backend/app/` — FastAPI app, HMAC auth middleware, Pydantic schemas, serializers, `routes_*.py`, and `services/`
- `backend/autobet/` — 24/7 Auto-Bet engine, bankroll safety locks, and settlement tracking
- `backend/db/` — async SQLite WAL engine, ORM models, and repository layer
- `backend/engine/` — hybrid quant model, Gemini Decision 2 client, LLM client, calibration, and Kelly sizing
- `backend/providers/` — Raybet sportsbook/wallet client (`raybet/`) and LoL esports stats providers (`lol_stats/`)
- `backend/scheduler/` — APScheduler pre-match pipeline, provider adapters, normalizer, and SSE event bus
- `backend/notifications/` — Telegram alert integration
- `frontend/src/` — React + TypeScript UI and API/SSE clients (`frontend/src/api/`)
- `oe-api/` — standalone Rust Oracle's Elixir API (`axum` + SQLite WAL + 3-tier Google Drive sync + Global Glicko-2)
- `tests/` — pytest suites (`test_api.py`, `test_engine.py`, `test_lol_stats.py`, `test_raybet.py`)
- `docs/` — authoritative design and contract documentation

## Documentation Routing (Read Before Editing)

Consult the relevant file in `docs/` before modifying a subsystem, and update it when behavior or contracts change:

- `docs/architecture.md` — backend layers, SQLite WAL pragmas, dry-run/live guardrails, SSE pipeline, auth
- `docs/api_contract.md` — canonical REST & SSE JSON contract shared by `backend/app/` and `frontend/src/api/`
- `docs/prediction_engine.md` — probability modeling, Jev/LLM fusion, EV, tiering, and Quarter-Kelly sizing
- `docs/raybet_api.md` — reverse-engineered Raybet (rbvn6.com) dual-service API and mirror handling
- `docs/lol_data_sources.md` — LoL esports data providers, caching, and team/player entity resolution
- `docs/oe_api.md` — standalone Rust Oracle's Elixir service, SQLite WAL schema, 3-tier Drive sync, and Global Glicko-2
- `docs/frontend_ui.md` — React desk structure, state flow, and UI conventions
- `docs/design_system.md` — Broadcast color/type tokens, contrast rationale, and interaction rules
- `docs/deployment_dokploy.md` — Dokploy VPS deployment, Docker Compose config, volumes, and healthchecks

## Working Conventions

- Keep HTTP routing (`backend/app/routes_*.py`), business logic (`backend/app/services/`), persistence (`backend/db/`), external providers (`backend/providers/`), and modeling (`backend/engine/`) strictly decoupled.
- Keep `backend/app/` schemas/routes and `frontend/src/api/` clients in lockstep with `docs/api_contract.md`.
- For Dokploy/Docker Compose tasks, load the corresponding workspace skill (`dokploy-docker-compose`) when available.
- **Autonomous Local Commits Only (No Auto-Push)**: Manage git commits proactively—stage only task-scoped files (never `data/` or `.env`) and create clean conventional commits once changes are verified. Never run `git push` unless the user explicitly asks to push (pushing to `main` triggers Dokploy auto-deploy).
- **Commit Granularity**: One commit per feature or coherent change, so the history reads as a list of features. While the branch is unpushed, fold follow-up fixes, tweaks and doc updates for work already committed on that branch into its commit (`git commit --amend`, or `git commit --fixup` plus a non-interactive autosquash) instead of adding small fix-up commits. Unrelated work still gets its own commit. Never rewrite commits that are already pushed.
