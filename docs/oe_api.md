# Oracle's Elixir Fast API (oe-api)

## Purpose & Architecture

oe-api is a standalone Rust (Axum + SQLite WAL) microservice in oe-api/ serving pre-match League of Legends historical data from Oracle's Elixir public CSV exports. It runs as a separate Dokploy application alongside raybet-desk on the shared dokploy-network internal network.

The service follows a Raybet-First, Reusable-Ready design:
- Raybet fast-path: POST /api/v1/raybet/match-bundle replaces multi-file CSV scanning in Python with a single indexed SQLite round-trip (target < 10 ms) returning team history, tournament games, and raw patch champion priors, while GET /api/v1/raybet/backtest-games streams historical records via keyset cursor pagination.
- General REST & AI discovery: full /api/v1/lol/* endpoints, Scalar interactive docs at GET /docs, OpenAPI 3.1 schema at GET /openapi.json, and a machine-readable endpoint manifest at GET /ai/endpoints.json.
- Cold-start isolation: Axum binds HTTP immediately on boot; GET /health serves from an in-memory ArcSwap snapshot with zero database locks while initial sync populates SQLite in the background.

## 256 MB RAM & SQLite WAL Design Decisions

Empirical measurements on 2025 + 2026 OE CSVs (20,010 games / 240,120 rows) showed ~214 MiB DB size, ~121 MiB WAL peaks, and ~76 MiB per raw CSV. Staying under a strict 256 MB container memory limit on 0.5-1 vCPU required specific allocator, pool, and ingestion constraints:

1. Global mimalloc override (oe-api/src/main.rs):
   - rusqlite bundles sqlite3.c, which allocates ~4.3 KB page buffers via C malloc/free. Standard Rust global allocators do not intercept C FFI calls, leaving freed SQLite pages trapped in glibc ptmalloc2 thread arenas instead of returning to the OS.
   - Compiling with mimalloc (override feature) forces both Rust and C SQLite allocations through mimalloc so PRAGMA shrink_memory actually unmaps RSS back to the container budget.

2. Bounded Tokio runtime & dedicated SQLite threads (oe-api/src/db/mod.rs):
   - Running synchronous rusqlite (with busy_timeout = 5000) directly on Tokio worker threads stalls the async reactor and starves /health or streaming downloads on 0.5-1 vCPU containers. All SQLite access runs on dedicated threads via tokio-rusqlite, with Tokio capped to worker_threads(2) and max_blocking_threads(4).
   - Connection bootstrap order is strict: the single Write connection opens first (READ_WRITE | CREATE), checks PRAGMA user_version (SCHEMA_USER_VERSION = 3). Existing user_version == 2 databases with all 7 base tables migrate in-place (creating team_ratings, updating PRAGMA user_version = 3, and populating team_ratings on startup if games is non-empty without wiping synced data), while user_version 0 (non-empty), 1, >3, or missing core tables trigger clean recreation from CSV. It then enables WAL (journal_mode=WAL, synchronous=NORMAL, mmap_size=0, foreign_keys=OFF), applies DDL, and runs an initial checkpoint before opening the 2-connection Read Pool (query_only=ON).
   - Cache split & soft ceiling: Read Pool uses cache_size=-16000 (32 MiB total) and temp_store=MEMORY; Write connection uses cache_size=-32000 during swaps and temp_store=FILE with SQLITE_TMPDIR=/app/data/tmp so large sorts never exhaust RAM. sqlite3_soft_heap_limit64(96 MiB) caps global SQLite heap usage.

3. Separate-file ATTACH staging swap (oe-api/src/db/ingest.rs):
   - Streaming CSV rows directly into oe.sqlite3 would bloat the live WAL and hold write locks during parsing. Instead, csv_stream parses 12-row games into /app/data/tmp/staging_{year}.sqlite3, unlinks the temporary CSV immediately to reclaim ~76 MiB disk before swapping, and precomputes entity_directory in staging outside the main write lock (avoiding a ~3.7 s lock stall).
   - A short BEGIN IMMEDIATE transaction attaches staging, deletes matching rows by source_year or overlapping game_id, inserts with ON CONFLICT DO NOTHING (recording conflict_rows), replaces entity_directory, and updates sync_files/sync_runs (pruned to 50 rows).
   - Post-commit maintenance detaches and deletes staging, retries PRAGMA wal_checkpoint(TRUNCATE) up to 5 times if busy==1, and runs PRAGMA optimize and PRAGMA shrink_memory. Startup cleans orphaned tmp/* files and marks interrupted 'running' sync_runs as 'aborted'.

4. Global Glicko-2 & Early/Objective Rating Pass (oe-api/src/db/ratings.rs):
   - Domestic-only Elo pools cannot compare cross-region strength, and running rating math inside SQLite write transactions would stall API reads on 0.5-1 vCPU containers. compute_team_ratings / compute_team_ratings_for_staging run in two O(teams) streaming passes outside BEGIN IMMEDIATE (precomputed in staging with PRAGMA temp_store = FILE during ingest_csv_file and prune_rolling_years_if_needed, then swapped atomically into team_ratings).
   - Pass 1 (chronological ORDER BY date_utc ASC, game_id ASC) runs Mark Glickman 2012 Glicko-2 (mu0=1500.0, rd0=200.0, vol0=0.06, tau=0.5, scale=173.7178) using a bounded GD@15 margin-of-victory effective score s_eff = clamp(won + 0.12 * tanh(gd15 / 3500.0), 0.05, 0.95) (clamping won to [0.05, 0.95] when GD@15 is NULL so partial leagues share the same scale), a 1.25x effective step weight on international bridge tournaments (MSI, WLDs, FST, EWC) to anchor regional ladders on one global scale, and inactivity RD inflation min(300.0, hypot(rd, 12.0 * sqrt(months_inactive))) applied both before each match gap in-loop and relative to the DB's latest date_utc.
   - Pass 2 (reverse-chronological over games JOIN team_game_stats, capped at 40 recent games per team) computes NULL-safe win_rate_ahead_15 (gold_diff_at_15 > 0), comeback_rate_behind_15 (gold_diff_at_15 < 0), ahead_15_games, behind_15_games, avg_gd15, avg_gd10, avg_xpd15, avg_csd15, first_herald_rate, avg_void_grubs, avg_turret_plates, avg_inhibitors_for, avg_inhibitors_against, avg_elemental_drakes, and avg_elders.

5. source_year vs season_year lifecycle separation (oe-api/src/db/schema.rs):
   - Real OE CSVs contain cross-year rows (2025 CSV holds 248 year=2026 games; 2026 CSV holds 3 year=2025 and 191 year=2027 games). Keying swap deletes on CSV year would wipe valid prior-year rows and trigger PRIMARY KEY collisions.
   - All fact tables store source_year (derived from CSV filename) separately from season_year (CSV year column), ensuring atomic per-file swaps.

6. Schema invariants & covering indexes:
   - player_game_stats keys on (game_id, participant_id) (strictly 1..10) rather than player names to avoid collisions on partial/non-Latin rows.
   - game_drafts keys on (game_id, side, action, slot) and omits empty/NA ban/pick slots. Covering index idx_drafts_meta_cover (patch_prefix, action, champion_norm, won, game_id) cuts champion meta / patch prior queries from ~630 ms to < 5 ms using COUNT(DISTINCT game_id) to handle cross-side and within-side double bans accurately.
   - idx_games_date (date_utc DESC, game_id DESC) accelerates unfiltered /games, cursor-based /backtest-games, and latest-patch inference.
   - Optional fields removed mid-season (such as atakhans in 2026) remain SQL NULL when blank rather than 0. first_baron maps to 0 on complete games with 0 total barons and SQL NULL on partial games. riot_platform_game_id populates only when matching ^(?:LOLTMNT|ESPORTSTMNT) because LPL, DCup, and some Worlds games use custom series IDs.
   - Tier classification (LCK, LPL, LEC, LCS, CBLOL, LTA, LCP, WLDs, MSI, FST, EWC, etc.) intentionally lives only in Python; Rust stores raw league and league_norm.

## 3-Tier Google Drive Sync & Rollover Safety

Oracle's Elixir public Drive files frequently trigger 403 downloadQuotaExceeded on anonymous downloads and receive multiple updates per day. oe-api/src/sync/ implements a 3-tier pipeline:

1. Discovery: Queries Drive API v3 files.list (returning sha256Checksum in ~2 KB so every year in rolling:N checks checksums hourly at 0 download bytes, catching mid-year historical backfills). Without API credentials, falls back to scraping embeddedfolderview merged with OE_FILE_ID_OVERRIDES (pinning 2025 and 2026 IDs) and shifts polling to OE_ZERO_KEY_POLL_HOURS (default 6 h), freezing prior years only after Feb 15 when content_changed_at (updated solely on SHA-256 content changes, never on unchanged polls) has been unchanged for >= 21 days. Zero discovered files aborts sync without touching existing data.
2. Download tiers:
   - Tier 1 (OAuth2, recommended for 24/7): Exchanges GOOGLE_DRIVE_REFRESH_TOKEN for an access token and downloads via alt=media&acknowledgeAbuse=true (empirically bypassing downloadQuotaExceeded in ~3-4 s per 76 MiB). On 403 downloadQuotaExceeded, falls back automatically to files.copy -> stream -> finally files.delete.
   - Tier 2 (API Key / Zero-key): Tries API key alt=media, then drive.usercontent.google.com with a cookie store and HTML download-form uuid extraction. Persistent quota errors log quota_exceeded and preserve current DB state.
   - Tier 3 (Seed & Admin Import): Startup ingests any new CSV in OE_SEED_DIR (/app/data/seed); operators can also stream CSV or gzip uploads to POST /api/v1/sync/import.
3. Unconditional validation guards (enforced even when force=true): Rejects text/html responses (Drive error/HTML poisoning), enforces 30 s header/chunk read and 180 s total timeouts, verifies Content-Length and SHA-256 against Drive metadata, requires all 16 core CSV columns, validates 2 team rows + 1..10 player rows per game (aborting if dropped_games exceeds max(5, 2% of total) or game_count == 0), and blocks > 50% game-count drops vs existing year data unless force=true.
4. rolling:N rollover safety (oe-api/src/sync/mod.rs): Evaluates top N years present in Drive rather than wall-clock date, and retains the oldest window year (year - N) until the newest year commits with >= 100 games—preventing premature deletion of prior-season data on January 1.

## Cross-Language Parity: patch_prefix & normalize_name

Both Rust (oe-api/src/normalize.rs) and Python (backend/providers/lol_stats/) enforce identical normalization verified by shared golden fixture tests/fixtures/oe_contract_golden.json:

- canonical_patch_prefix: OE CSVs use Season-Major zero-padded strings ("15.01", "16.04") while Leaguepedia and Raybet use Year-Major ("25.1", "26.4"). Both languages parse (major, minor) (including "25.S1.2" -> (25, 2)), add +10 to majors in 15..24, and format "{major}.{minor}" without leading zeros while preserving patch_raw. Incoming ?patch= query parameters run through the same normalizer.
- normalize_name: Trims and lowercases first (mapping Vietnamese Đ -> đ), converts đ -> d, strips Unicode NFD combining marks (Mn), replaces parenthesized tags (...) with a single space, collapses non-alphanumeric runs to spaces, and trims. If the ASCII result is empty (e.g. CJK or Greek team names), falls back to NFKC lowercase preserving Unicode letters/numbers (\p{L}\p{N}) so distinct non-Latin teams never collide on empty strings; empty filters are omitted from SQL IN (...) clauses.
- Search scoring in GET /api/v1/lol/search ranks entity_directory by exact norm (1.0) > exact acronym (0.92, matching both initialisms and uppercase-preserved tokens like "WE Gold" -> "weg") > prefix (0.85) > substring (0.72), breaking ties by latest_date_utc DESC, games_count DESC.

## API Contract & Security Model

- Authentication (oe-api/src/auth.rs):
  - Always open: GET /health, GET /docs, GET /openapi.json, GET /ai/endpoints.json.
  - Standard /api/v1/* routes: Constant-time X-API-Key comparison (subtle::ConstantTimeEq after trim) when OE_API_KEY is non-empty; open on private dokploy-network when empty.
  - Admin routes (POST /api/v1/sync/trigger, POST /api/v1/sync/import, and force=true): Fail-closed (HTTP 403 ADMIN_DISABLED) when OE_ADMIN_API_KEY is empty unless OE_ALLOW_OPEN_ADMIN=true. Trigger evaluates checks in strict order: Auth (401/403) -> Body validation (400) -> Single-flight tokio::sync::Mutex try_lock_owned (409) -> 60 s manual cooldown (429 + Retry-After).
- Cold-start & health semantics:
  - While DB has 0 games (ready == false), GET /health returns HTTP 200 {"status": "warming_up", "ready": false} so Dokploy keeps the container alive, while all /api/v1/lol/* and /api/v1/raybet/* endpoints return HTTP 503 WARMING_UP with Retry-After: 15 so raybet-desk never mistakes startup for 0 historical games.
  - Consecutive sync failures (>= 3) or data_as_of older than OE_STALE_DAYS transition /health to status: "degraded" with last_error.
- Endpoint surface:
  - System & Sync: GET /health, GET /api/v1/sync/status, POST /api/v1/sync/trigger, POST /api/v1/sync/import
  - Docs & AI: GET /docs (Scalar UI), GET /openapi.json, GET /ai/endpoints.json
  - Discovery & Games: GET /api/v1/lol/search, GET /api/v1/lol/leagues, GET /api/v1/lol/patches, GET /api/v1/lol/games, GET /api/v1/lol/games/{game_id}
  - Teams, Players & Champions: GET /api/v1/lol/teams, GET /api/v1/lol/teams/{team}/games, GET /api/v1/lol/teams/{team}/summary, GET /api/v1/lol/teams/{team}/h2h/{opponent}, GET /api/v1/lol/players/{player}/form, GET /api/v1/lol/players/{player}/champion-pool, GET /api/v1/lol/champions/meta
  - Raybet Fast-Path: POST /api/v1/raybet/match-bundle, GET /api/v1/raybet/backtest-games
- Envelopes & payload caps:
  - /api/v1/* responses use { success, data, meta } (with optional pagination) on success and { success: false, error: { type, code, message } } on errors (including Axum extractor rejections).
  - Hard caps prevent 256 MB OOM: /lol/games and /lol/teams/{team}/games cap limit at 200 (include_players=true) or 1000 (false); /raybet/match-bundle caps limit_per_team <= 200, tournament_limit <= 300, aliases <= 32; /raybet/backtest-games caps limit <= 2000 (include_players=false default).
- Raybet fast-path contract (/api/v1/raybet/match-bundle & /api/v1/raybet/backtest-games):
  - tournament_lookback_days applies exclusively to tournament_games—never to team_a_games or team_b_games—preserving Raybet's > 180-day inactivity confidence decay.
  - tournament_games omits player lists (players=[]) to keep payloads compact.
  - When patch is omitted, Rust resolves patch in priority order: tournament_games[:12] -> latest team_*_games -> latest DB patch, and returns raw-count patch_champion_priors ({ patch, total_pick_games, total_ban_games, champions: [{ champion, picks, bans, wins }] }) so Beta-Binomial math remains in Python. Empty team_*_aliases supports OUTRIGHT tournament queries.
  - Extended wire DTOs (synced with tests/fixtures/oe_contract_golden.json): both match-bundle and backtest-games return extended RaybetGameRecordDto fields—optional ints (preserving SQL NULL as JSON null vs real 0) for blue/red inhibitors, elemental_drakes, elders, heralds, void_grubs, turret_plates, deaths_at_10, gold_diff_at_10_blue, kills_at_15, deaths_at_15, xp_diff_at_15_blue, cs_diff_at_15_blue, plus first_herald_side, first_midtower_side, and first_to_three_towers_side (defaulting to "unknown")—and extended RaybetPlayerStatDto optional telemetry (dpm, damage_share, cspm, vision_score, kills_at_10, gold_diff_at_15).
  - Global ratings & team summary: match-bundle resolves team_a_rating and team_b_rating (TeamRatingSummaryDto from team_ratings across alias norms ordered by last_game_date DESC, games_rated DESC so rebranded organizations prefer their active name). GET /api/v1/lol/teams/{team}/summary exposes global_elo, global_rd, games_rated, win_rate_ahead_15, comeback_rate_behind_15, ahead_15_games, behind_15_games, avg_gd15, avg_gd10, avg_xpd15, avg_csd15, first_herald_rate, avg_void_grubs, avg_turret_plates, avg_inhibitors_for, avg_inhibitors_against, avg_elemental_drakes, and avg_elders.

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| OE_HOST / OE_PORT | 0.0.0.0 / 8080 | HTTP bind address and port |
| OE_DB_PATH | /app/data/oe.sqlite3 | Persistent SQLite WAL path (local dev: oe-api/.data/oe.sqlite3) |
| OE_SEED_DIR | /app/data/seed | Local CSV directory ingested at startup |
| SQLITE_TMPDIR | /app/data/tmp | Temporary directory for SQLite temp_store=FILE and staging DBs |
| OE_DRIVE_FOLDER_ID | 1gLSw0RLjBbtaNy0dgnGQDAZOHIgCe-HH | Public Oracle's Elixir Google Drive folder ID |
| OE_FILE_ID_OVERRIDES | 2025:1v6LR...,2026:1hnpb... | Pinned year:file_id pairs for zero-key fallback |
| OE_SYNC_YEARS | rolling:2 | Year selection policy (rolling:N, comma list, or all) |
| GOOGLE_DRIVE_CLIENT_ID / GOOGLE_DRIVE_CLIENT_SECRET / GOOGLE_DRIVE_REFRESH_TOKEN | empty | OAuth2 credentials enabling Tier-1 quota-bypass downloads |
| GOOGLE_DRIVE_API_KEY | empty | Optional Drive API v3 key for metadata/download checks |
| OE_POLL_INTERVAL_MINUTES / OE_ZERO_KEY_POLL_HOURS | 60 / 6 | Background poll cadence for API/OAuth2 vs zero-key mode |
| OE_STALE_DAYS | 4 | Days before stale data_as_of marks /health degraded (0 disables) |
| OE_API_KEY | empty | Shared X-API-Key protecting /api/v1/* when set |
| OE_ADMIN_API_KEY | empty | Required admin X-API-Key for sync trigger/import (empty = 403 fail-closed) |
| OE_ALLOW_OPEN_ADMIN | false | Explicit dev-only bypass for empty OE_ADMIN_API_KEY |
| OE_SYNC_COOLDOWN_SEC | 60 | Minimum interval between manual POST /api/v1/sync/trigger calls |
| OE_NO_DOTENV | false | Skips loading oe-api/.env when true (isolated test/smoke runs) |
