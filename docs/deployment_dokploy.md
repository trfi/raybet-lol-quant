# Dokploy 24/7 VPS Deployment Guide

## Architecture Summary

The production stack deploys two separate Dokploy Application services from the monorepo using Watch Paths so Rust and Python builds stay independent:

- raybet-desk (root Dockerfile): runs a single uvicorn process on port 8000 serving both the FastAPI REST/SSE backend (backend/app/main.py) and the pre-built React SPA static bundle (frontend/dist). A persistent host volume mounted at /app/data retains the SQLite WAL database (/app/data/runtime/raybet.sqlite3), LoL stats cache (/app/data/cache/), and hot-updated Raybet credentials (/app/data/localStorage.json) across container rebuilds. Root .dockerignore excludes oe-api/ so Rust build artifacts never bloat Python build contexts.
- oe-api (oe-api/Dockerfile): runs the Rust Oracle's Elixir API on port 8080 inside the shared dokploy-network internal Docker network (see docs/oe_api.md). Separating it from raybet-desk isolates its 256 MB memory ceiling, SQLite WAL storage, and hourly Google Drive sync from betting execution.

## Deploying on Dokploy

1. Push the Git repository to your private GitHub/GitLab repository (verify .gitignore excludes data/, .env, .venv/, frontend/node_modules/, oe-api/target/, oe-api/.data/, and oe-api/.env).
2. In Dokploy, create the raybet-desk Application Service (root Dockerfile, Watch Paths: backend/**, frontend/**, Dockerfile) or Compose Service (docker-compose.yml), and attach it to dokploy-network.
3. Configure a persistent Volume mount for raybet-desk: host path ./data (or a Dokploy named volume) mounted to /app/data.
4. Set required Environment Variables on raybet-desk based on .env.example:
   - DASHBOARD_PASSWORD: strong operator password (mandatory on any public VPS; enables HMAC-signed Bearer token auth across /api/* while keeping /api/health open for container probes)
   - RAYBET_LOCALSTORAGE_JSON (or RAYBET_USER_TOKEN, RAYBET_JWT, RAYBET_DEVICE_ID): initial Raybet session seed for a fresh container before any UI hot-update
   - LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, GEMINI_API_KEY (optional GEMINI_DECISION_BASE_URL=https://generativelanguage.googleapis.com, GEMINI_DECISION_MODEL=gemini-decision-2, DECISION_MAX_MARKETS_PER_BATCH=60, DECISION_MAX_INPUT_TOKENS=12000, DECISION_CONFIDENCE_WEIGHTING_ENABLED=false, DECISION_ALLOW_LARGE_CHOICE=false): primary AI provider credentials loaded strictly from environment variables (never from /app/data/*.txt). Remove legacy TYPESAFE_API_KEY, JEV_BASE_URL, and JEV_MODEL variables from Dokploy before deploying.
   - LLM_FALLBACK_ENABLED=true, LLM_FALLBACK_BASE_URL, LLM_FALLBACK_API_KEY, LLM_FALLBACK_MODEL: optional Secondary LLM Provider #2 for automatic failover when Provider #1 fails (env vars only)
   - PROXY_ENABLED=false, PROXY_URL, PROXY_URLS: optional network proxy settings (static, rotating, or semicolon-separated failover backup list supporting http://user:pass@host:port, socks5://user:pass@host:port, host:port:user:pass such as 192.0.2.10:8080:demo_user:demo_pass, or host:port)
   - OE_API_URL=http://oe-api:8080, OE_API_KEY, OE_API_TIMEOUT_SEC=2.5: connects raybet-desk directly to oe-api over dokploy-network (OraclesElixirSource bypasses PROXY_URL/ProxyPoolManager)
   - TELEGRAM_ENABLED=true, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID: 24/7 Telegram alerts for session expiry, auto-bets, settlements, and bankroll risk locks
   - TZ=Asia/Ho_Chi_Minh: aligns daily stake caps and stop-loss reset boundaries to Vietnam midnight (UTC+7)
   - DRY_RUN_DEFAULT=true, ALLOW_LIVE_EXECUTION=false, AUTO_BET_ENABLED=false, AUTO_BET_MODE=dry_run: safe initial startup defaults
5. Expose raybet-desk port 8000 behind Dokploy's Traefik HTTPS reverse proxy with automatic Let's Encrypt TLS.
6. Verify container health using GET /api/health (returns HTTP 200 {"status": "ok"}).

### Deploying oe-api (Separate Dokploy Application)

1. Create a second Dokploy Application pointing to the same repository with Build Path / Context oe-api, Dockerfile oe-api/Dockerfile, and Watch Paths oe-api/**.
2. Attach the container to the same dokploy-network so raybet-desk reaches http://oe-api:8080 without traversing public Traefik or proxies (leave port 8080 internal unless external REST/Scalar /docs access is required).
3. Enforce resource and disk limits: set Memory Limit to 256 MB (oe-api relies on mimalloc override and bounded SQLite pools) and mount a persistent volume (>= 2 GB recommended, >= 1 GB minimum) at /app/data (for oe.sqlite3, WAL peaks, and /app/data/tmp staging).
4. Set oe-api Environment Variables (based on oe-api/.env.example; see docs/oe_api.md for full list):
   - OE_SYNC_YEARS=rolling:2: tracks the latest 2 Drive seasons safely across year rollovers
   - GOOGLE_DRIVE_CLIENT_ID, GOOGLE_DRIVE_CLIENT_SECRET, GOOGLE_DRIVE_REFRESH_TOKEN: recommended 24/7 OAuth2 credentials to bypass anonymous Google Drive downloadQuotaExceeded limits
   - OE_API_KEY: shared X-API-Key matching raybet-desk OE_API_KEY
   - OE_ADMIN_API_KEY: strong admin X-API-Key protecting POST /api/v1/sync/trigger and POST /api/v1/sync/import (fail-closed 403 if omitted)
5. Configure Container Healthcheck to run oe-api healthcheck (debian:bookworm-slim omits curl/wget, and /health stays HTTP 200 warming_up during cold-start sync so Dokploy does not restart the container while initial CSVs load).

## 24/7 Operations Without SSH

### Refreshing Expired Raybet Tokens
Raybet's login endpoint requires Cloudflare Turnstile / GeeTest CAPTCHA, so automated password login is intentionally never attempted. When the Raybet merchant userToken expires after several days:
1. The scheduled scan detects session_valid=false or CaptchaRequiredError and fires a Telegram SESSION_EXPIRED alert (deduplicated with a 30-minute cooldown).
2. Log in to rbvn6.com in a local browser, copy localStorage.json (or userToken + JWT), open the Dashboard -> Tab 4 -> Raybet Session Updater, and submit via POST /api/system/credentials/raybet.
3. The backend validates live against GET /v2/user, writes /app/data/localStorage.json atomically, resets the alert cooldown, and sends a Telegram recovery confirmation.

### Arming 24/7 Auto-Bet Safely
1. Start with AUTO_BET_ENABLED=true and AUTO_BET_MODE=dry_run to validate signal flow, auto-settlement, Telegram notifications, and daily locks with zero financial risk.
2. Verify all 3 hard backend locks in GET /api/autobet/status:
   - Anti-duplicate: blocks repeat bets on the same (match_id, market_id) or (match_id, selection_id) while allowing distinct qualifying markets in the same match.
   - Daily stake cap and stop-loss: computed per Asia/Ho_Chi_Minh (UTC+7) day for the active mode; halts immediately and alerts Telegram if realized P&L <= -daily_stop_loss_k or remaining daily cap < 34 K.
   - Quality gate: enforces Tier S/A whitelist, min winrate, min EV%, and low-reliability/showmatch exclusion.
3. Only after Dry-Run validation, unlock allow_live_execution and switch auto_bet_mode to live.
