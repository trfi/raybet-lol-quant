# Raybet LOL Pre-Match Quant & Betting Desk API Contract

## Design Rationale & Constraints

- Single Source of Truth: Both backend FastAPI routes (backend/app/) and frontend React clients (frontend/src/api/) conform to this JSON contract.
- Currency Unit (K): Monetary amounts (balance_k, stake_k, kelly_stake_k, max_stake_k, min_stake_k, potential_payout_k, profit_k, bankroll_k) represent thousands of VND matching Raybet UI (for example 206 = 206 K = 206,000 VND; 34 = 34 K).
- Safety-First Dry-Run Default: Bet placement requires explicit mode ("dry_run" | "live") matching dry_run and confirm_live guards. Live execution is rejected unless armed and odds drift is within tolerance.
- Zero Secret Leakage: Responses never include raw JWTs, passwords, proxy credentials, Gemini Decision API keys (GEMINI_API_KEY), or LLM keys; secrets appear masked (****) or as boolean/status indicators.
- Base URL & Proxy: Frontend calls /api/* relative paths; Vite dev proxy forwards /api to http://127.0.0.1:8000.

---

## 1. System Status, Health, Config, Diagnostics & Ops

### GET /api/system/status
Returns account balance, provider health, scheduler state, safety defaults, and KPIs.
- account: `{ username, balance_k, currency: "VND_K", session_valid, token_expires_in_sec, last_synced_at }`
- providers: `{ raybet, lol_stats, jev, llm }`, each `{ status: "healthy" | "degraded" | "offline" | "unconfigured", latency_ms, message, last_check_at }` (`jev` is powered by Google Gemini Decision 2 `gemini-decision-2` while retaining wire key `jev` for backward compatibility; `llm` remains `healthy` when `PredictionEngine` intentionally skips it for cost control on `low_reliability` or `no_actionable_candidate` matches, transitioning to `degraded` only when an attempted call fails/falls back)
- scheduler: `{ enabled, running, interval_minutes, last_run_at, next_run_at, resume_at, auto_resume_before_match_enabled, auto_resume_before_match_hours, auto_pause_no_match_enabled, auto_pause_no_match_hours, next_upcoming_match_label, next_upcoming_match_at, current_stage: "idle" | "scraping_raybet" | "fetching_lol_stats" | "running_quant_jev_llm" | "saving_signals" | "error", progress_pct, last_run_summary }`
- safety: `{ dry_run_default: true, allow_live_execution: false, max_single_stake_k, max_odds_drift_pct }`
- kpis: `{ upcoming_matches, total_markets_analyzed, active_signals, tier_s_signals, avg_top_win_prob, avg_top_ev_pct }`

### POST /api/pipeline/run & GET /api/pipeline/events (SSE)
- POST /api/pipeline/run: Request `{ "force_refresh_stats": false, "include_props": true }` -> Response (`200`/`202`) `{ "run_id", "status": "started", "started_at", "message" }`.
- GET /api/pipeline/events: `text/event-stream` emitting `{ "run_id", "stage", "progress_pct", "message", "matches_found", "signals_generated", "timestamp" }`.

### GET /api/config & PATCH /api/config
Reads or updates SQLite runtime settings. Masked secret fields (`proxy_url`, `proxy_urls[*]`, `proxy_pool_status[*].proxy`, `telegram_bot_token`) display `****`; untouched `****` entries on PATCH preserve stored credentials. Proxy entries accept `http://user:pass@host:port`, `socks5://...`, `host:port:user:pass`, or `host:port`. `scheduler_resume_at` accepts a future UTC ISO-8601 timestamp (pausing `scheduler_enabled` until that time, then automatically enabling and scanning once) or `null` / `""` to clear; enabling `scheduler_enabled` automatically clears it, and past timestamps fail PATCH with `422` (while stale timers are dropped on config import). `scheduler_auto_resume_before_match_enabled` (bool, default `false`) and `scheduler_auto_resume_before_match_hours` (float `0.25`-`48.0`, default `3.0`) persist a lightweight watcher rule that checks public Raybet match listings every 5 minutes while auto-scan is paused and automatically turns auto-scan back on (triggering an immediate scan) when a qualifying pro match enters the lead window. `scheduler_auto_pause_no_match_enabled` (bool, default `false`) and `scheduler_auto_pause_no_match_hours` (float `0.5`-`168.0`, default `12.0`) persist the companion rule that automatically pauses `scheduler_enabled` after a healthy scheduled scan finds no qualifying pro matches within the configured horizon (clamped >= `scheduler_auto_resume_before_match_hours` when both are enabled).

```json
{
  "proxy_url": "http://demo_user:****@192.0.2.10:8080",
  "proxy_urls": ["http://demo_user:****@192.0.2.10:8080"],
  "proxy_pool_status": [{ "index": 0, "proxy": "http://demo_user:****@192.0.2.10:8080", "is_active": true, "healthy": true, "failure_count": 0, "cooldown_remaining_sec": 0, "last_error": "", "last_error_at": null, "last_test": { "ok": true, "latency_ms": 180, "exit_ip": "192.0.2.10", "error": "", "tested_at": "2026-12-11T03:00:00Z" } }],
  "proxy_enabled": false, "scan_interval_minutes": 5, "scheduler_enabled": true, "scheduler_resume_at": null,
  "scheduler_auto_resume_before_match_enabled": false, "scheduler_auto_resume_before_match_hours": 3.0,
  "scheduler_auto_pause_no_match_enabled": false, "scheduler_auto_pause_no_match_hours": 12.0,
  "bankroll_k": 206.0, "kelly_fraction": 0.25, "max_single_stake_k": 50.0,
  "min_win_prob": 0.60, "min_ev_pct": 2.0, "max_odds_drift_pct": 3.0, "allow_live_execution": false,
  "llm_model": "gpt-6.2-astra", "llm_fallback_enabled": true, "llm_fallback_model": "",
  "llm_fallback_configured": true, "llm_fallback_base_url": "https://fallback.example.invalid/v1",
  "auto_bet_enabled": false, "auto_bet_mode": "dry_run", "daily_max_stake_k": 200.0, "daily_stop_loss_k": 100.0,
  "auto_bet_allowed_tiers": ["S", "A"], "auto_bet_skip_low_reliability": true,
  "auto_bet_min_reliability": 0.40, "auto_bet_min_win_prob": 0.62, "auto_bet_min_ev_pct": 3.0,
  "correlation_haircut_enabled": true, "correlation_haircut_factor": 0.7,
  "auto_bet_min_mins_before_start": 0, "auto_bet_max_hours_before_start": 0.0,
  "auto_sync_bankroll": false, "bankroll_min_floor_k": 50.0, "bankroll_max_cap_k": 2000.0,
  "steam_move_threshold_pct": 5.0, "steam_move_window_min": 30, "steam_block_adverse_autobet": true,
  "telegram_enabled": false, "telegram_bot_token": "****1234", "telegram_chat_id": "",
  "telegram_notify_on_bet": true, "telegram_notify_on_expiry": true, "telegram_notify_on_risk": true,
  "telegram_notify_new_matches": false, "new_match_scan_interval_minutes": 10,
  "telegram_daily_digest_enabled": true, "telegram_commands_enabled": false,
  "socketcluster_enabled": false, "snapshot_retention_days": 21
}
```

### GET /api/config/llm-models & GET /api/usage/ai
- GET /api/config/llm-models: `{ current_model, available_models: [{ id, label, input_price_per_1m_usd, output_price_per_1m_usd, is_default }], fallback_enabled, fallback_configured, fallback_base_url, fallback_current_model, fallback_available_models }`.
- GET /api/usage/ai: `{ total_cost_usd, total_tokens, total_calls, last_24h_cost_usd, by_provider: { llm, jev }, by_model: [{ provider, model, calls, input_tokens, output_tokens, total_tokens, question_count, cost_usd }], recent_logs: [{ id, created_at, provider, model, call_type, match_id, input_tokens, output_tokens, total_tokens, question_count, cost_usd, cost_source, latency_ms }] }` (50 newest logs).

### System Probe, Proxy & Backup Endpoints
- POST /api/system/refresh-auth: Validates Raybet session/balance and all 4 providers (`force_ai_ping=True` on Gemini Decision 2 / `jev`), returning `{ account, providers }`. Explicit auth failure always forces `session_valid: false`.
- POST /api/system/proxies/reset: Resets all cooldowns/failure counts; returns `{ status: "ok", proxy_pool_status }`.
- POST /api/system/proxies/{index}/test: Probes proxy at 0-based `index` (`404` if out of range); returns `{ ok, index, proxy, latency_ms, exit_ip, message, proxy_pool_status }`.
- POST /api/system/proxies/{index}/select: Switches active proxy to `index` (`404` if out of range) and syncs LolStatsService; returns `{ status: "ok", active_index, active_proxy, message, proxy_pool_status }`.
- POST /api/system/llm/test: Request `{ "provider": "primary" | "fallback", "model"?: string }` -> `{ ok, provider_slot, configured, model, resolved_model, latency_ms, status_code, message }`.
- POST /api/system/providers/{provider_name}/check: Validates single provider (`raybet`, `lol_stats`, `jev`, `llm`; `400` otherwise) and returns `{ provider, health, account, providers }`.
- POST /api/system/backup: Triggers online SQLite `.backup` + `PRAGMA optimize` (pruning backups > 7 days); returns `{ ok, backup_path, filename, size_bytes, pruned_count, created_at, message }`.
- GET /api/system/backup/download: Creates a fresh online SQLite backup and streams it as `application/x-sqlite3` (`Content-Disposition: attachment; filename="raybet_backup_YYYYMMDD_HHMMSS.sqlite3"`). Protected by `DashboardAuthMiddleware`.
- POST /api/system/backup/restore: Accepts raw SQLite 3 binary body (`application/octet-stream`, max 200 MB) with query param `safe_mode` (bool, default `true`). Rejects active pipeline scans (`409`), non-SQLite/corrupt files, or databases lacking Raybet core tables (`400`). Automatically saves a pre-restore backup of the current database before atomic swap, reloads runtime settings, and when `safe_mode=true` forces `allow_live_execution=false`, `auto_bet_enabled=false`, `auto_bet_mode="dry_run"`, `telegram_commands_enabled=false`, and `socketcluster_enabled=false` (with `dry_run_default=true` always enforced). Returns `{ ok, safe_mode, pre_restore_backup, restored_size_bytes, safe_overrides_applied, tables_restored, config, message }`.
- GET /api/system/config/export: Downloads persisted runtime UI settings (`app_settings`) as JSON (`Content-Disposition: attachment; filename="raybet_config_YYYYMMDD_HHMMSS.json"`) with masked secret fields (`secrets_masked: true`); never exposes raw tokens, proxy passwords, or `data/` credential files.
- POST /api/system/config/import: Request `{ "settings": { ... }, "safe_mode": true }`. Validates through `ConfigPatchRequest`, preserves existing local credentials when masked `****` values are submitted, applies safe-mode overrides when `safe_mode=true` (`dry_run_default=true` always enforced), persists to SQLite `app_settings`, and returns `{ ok, safe_mode, applied_keys, ignored_keys, safe_overrides_applied, skipped_masked_secrets, config, message }`.

### GET /api/diagnostics/daily-review
Auth-protected (`401` when `DASHBOARD_PASSWORD` is active). Query param: `days` (int, default `30`, `1`-`90`). All `error_message`, `reason_vi`, and wire/i18n discovery strings are secret-scrubbed (`scrub_sensitive_text`).

```json
{
  "generated_at": "2026-12-09T03:55:00Z",
  "window_days": 30,
  "pipeline_runs_24h": { "total": 288, "completed": 286, "failed": 2, "running": 0, "avg_duration_sec": 18.42, "recent_errors": [{ "run_id": "run_20261209_031500", "started_at": "2026-12-09T03:15:00Z", "error_message": "Upstream timeout" }] },
  "autobet_decisions_24h": { "total": 94, "by_outcome": { "placed": 6, "skipped": 82, "blocked": 6 }, "top_skip_block_reasons": [{ "reason_vi": "Bỏ qua do độ tin cậy dữ liệu thấp (15% < 40%)", "count": 48, "outcome": "skipped" }] },
  "market_snapshots_stats": { "total_rows": 14820, "rows_24h": 1240, "opening_count": 3100, "closing_count": 2840 },
  "actionable_unmodeled_markets": [{ "market_type": "unknown_prop", "market_name_vi": "Mục tiêu mới", "count": 6 }],
  "bets_totals": {
    "live": { "total": 42, "settled": 38, "pending": 4, "won": 25, "lost": 12, "void": 1 },
    "dry_run": { "total": 265, "settled": 240, "pending": 25, "won": 162, "lost": 74, "void": 4 },
    "all": { "total": 307, "settled": 278, "pending": 29 }
  },
  "active_meta_radar": {
    "total_active_matches": 8, "outright_count": 1, "locked_patch_count": 6, "unknown_patch_count": 2,
    "stage_counts": { "early_swiss_group": 5, "knockout_playoffs": 3 },
    "avg_main_reliability": 0.81, "avg_prop_reliability": 0.56,
    "unknown_patch_tournaments": ["Regional Qualifier"],
    "cold_start_matches": [{ "match_id": "901283", "tournament_name": "Worlds", "match_label": "T1 vs BLG", "main_reliability": 0.85, "prop_reliability": 0.36 }]
  },
  "settlement_health": {
    "total_pending_count": 1, "outright_pending_count": 1, "stale_regular_pending_count": 0,
    "stale_regular_pending_items": [{ "bet_id": "bet_1", "match_label": "A vs B", "market_name_vi": "Đội thắng", "mode": "dry_run", "placed_at": "2026-12-08T10:00:00Z", "start_time": "2026-12-08T12:00:00Z", "hours_pending": 19.5 }]
  },
  "quant_family_clv": {
    "by_family": { "main_series": {}, "kill_player_props": {}, "duration_objectives": {}, "champion_outright": {} },
    "by_round_band": { "full_series": {}, "early_maps_r1_r2": {}, "fearless_late_r3_r5": {}, "outright": {} },
    "by_vig_band": { "normal_vig_le_7_5": {}, "high_vig_gt_7_5": {}, "unknown_vig": {} },
    "by_bo_format": { "bo1": {}, "bo3_bo5": {}, "outright": {} }
  },
  "raybet_schema_discovery": {
    "exotic_and_outright_wire_samples": [{ "match_id": "901999", "tournament_name": "Worlds", "bo_type": 0, "odds_group_id": 44900, "tag": "o.select", "round_key": "outright", "round_label": "Chung cuộc", "market_name_en": "Tournament Winner", "market_name_vi": "Đội vô địch", "resolved_market_type": "outright_winner", "has_stat_prob": false, "selection_count": 8, "sample_selections": [{ "raw_name": "T1", "raw_value": "T1", "name_vi": "T1", "line": null, "side": "", "team_id": 101, "decimal_odds": 3.4 }] }],
    "unresolved_champion_selections": [{ "tournament_name": "Worlds", "market_name_en": "Most Picked Champion", "market_type": "most_picked_champion", "raw_name": "Aurora", "name_vi": "Aurora" }],
    "unmapped_i18n_lol_templates": [{ "en_key": "Voidgrubs Slain", "vi_value": "Số Sâu Hư Không bị hạ" }]
  }
}
```

Additive diagnostics field notes:
- `actionable_unmodeled_markets`: Top 20 unmodeled market pairs (`stat_prob IS NULL`), excluding intentional non-modelable RNG/exotic props (`kills_odd_even`, `dragon_attribute_rng`, `baron_form_rng`, `baron_buff_prop`, `baron_stolen_prop`, `dragon_stolen_prop`, `atakhan_form_rng`, `atakhan_location_rng`, `atakhan_slain_time_prop`, `elder_dragon_prop`, `first_dragon_time_prop`, `first_high_ground_tower_location_prop`, `first_inhibitor_location_prop`, `both_teams_first_2_towers`, `both_teams_first_2_dragons`, `both_teams_rift_herald`, `first_blood_role_prop`, `first_blood_assists_prop`, `triple_kill_occur`) and side-gated Blue/Red first-objective selections pending side confirmation.
- `active_meta_radar`: Summarizes active `pre_match` patch lock coverage, stage distribution, mean `main_reliability` vs `prop_reliability`, up to 10 `unknown_patch_tournaments`, and up to 10 `cold_start_matches` (`main_rel >= 0.50` while `prop_rel < 0.45`).
- `settlement_health`: Separates pending `outright` futures from stale regular bets (`> 12h` post-`start_time`, falling back to `> 18h` post-`placed_at` only when `start_time` is unknown), listing up to 10 `stale_regular_pending_items` with `start_time`.
- `quant_family_clv`: Unbounded window aggregation over non-cancelled bets; each bucket contains `{ decided, won, lost, hit_rate, staked_k, profit_k, roi_pct, avg_clv_pct, clv_samples, brier_score }`. Vig-band classification reads `BetLedgerRecord.overround_pct_at_bet`, falling back to `PredictionRecord.overround_pct` and persisted `MarketSnapshotRecord.overround` nearest `placed_at` so archived matches do not collapse into `unknown_vig`.
- `raybet_schema_discovery`: Captures up to 15 unique exotic/outright wire templates (`exotic_and_outright_wire_samples`, up to 5 `sample_selections` each), up to 20 `unresolved_champion_selections`, and up to 30 `unmapped_i18n_lol_templates` from `get_cached_i18n_vi()` (comparing whitespace-stripped keys `k.strip()` against mapped catalogs), excluding Dota 2 / Honor of Kings / AoV-Wild Rift / daytime noise (`hero`, `dire`, `radiant`, `safelane`, `primary attribute`, `abyssal dragon`, `dark dragon`, `Ban ngày` / `Daytime`) and matching LoL keywords like `ban` on English word boundaries.

---

## 2. Top High-Winrate Pre-Match Signals

### GET /api/signals
Query parameters: `min_win_prob` (default `0.55`), `min_ev_pct` (default `0.0`), `market_category` (`"all" | "main" | "prop"`), `tiers` (default `"S,A,B"`), `match_id`, `sort_by` (`"score" | "win_prob" | "ev_pct" | "start_time"`), `search`, `tournament`, `hide_low_data` (`false`).

```json
{
  "generated_at": "2026-12-09T02:24:40Z",
  "total": 6,
  "items": [
    {
      "signal_id": "sig_901283_r1_totalkills_u27_5",
      "match_id": "901283",
      "tournament": "LOL Caster and Host Championship",
      "bo_format": "BO3",
      "team_a": "OIG", "team_b": "WEG",
      "start_time": "2026-12-09T16:00:00+07:00",
      "round_label": "R1",
      "market_id": "mkt_44102", "selection_id": "sel_881204",
      "market_type": "total_kills_ou", "market_category": "prop",
      "market_name_vi": "Giết địch tổng số", "selection_name_vi": "<27.5", "line": 27.5,
      "decimal_odds": 1.71, "odds_updated_at": "2026-12-09T02:24:35Z",
      "win_prob": 0.684, "implied_prob_raw": 0.5848, "implied_prob_devig": 0.5501,
      "overround_pct": 6.32, "edge_pct": 13.39, "ev_pct": 16.96,
      "tier": "S", "kelly_stake_k": 34.0, "min_stake_k": 10.0, "max_stake_k": 3333.0,
      "stat_prob": 0.672, "jev_prob": 0.695, "llm_prob": 0.680,
      "data_reliability": 0.82, "data_reliability_label": "high",
      "reasoning_vi": "Nhịp độ giao tranh chậm; Xỉu 27.5 mạng đạt ~68.4% vượt xác suất khử biên 55.0%.",
      "warnings": [], "already_placed": false, "placed_modes": []
    }
  ]
}
```

Field enums:
- `bo_format`: `"BO1" | "BO2" | "BO3" | "BO5" | "OUTRIGHT"` (`"OUTRIGHT"` when `bo_type == 0`, with `round_label: "Chung cuộc"`).
- `tier`: `"S" | "A" | "B" | "SKIP"`
- `market_category`: `"main"` (match/series winner, exact score, map handicap, total maps) or `"prop"` (kills, early-game, objectives, duration, player, champion, outright).
- `data_reliability_label`: `"high" | "medium" | "low"` (`jev_prob` and `llm_prob` may be `null` when degraded/skipped).

---

## 3. Pre-Match & Completed LOL Matches + Full Market Explorer

### GET /api/matches
Query parameters: `status` (default `"pre_match"`; supports `"pre_match"`, `"completed"` for `started`/`live`/`finished`/`cancelled`, specific status, or `"all"`), `search` (case-insensitive team/tournament filter), `has_bets` (`false`; when `true` returns only matches with non-cancelled bets), `limit` (`1`-`200`), `offset` (`>= 0`). Pre-match lists sort soonest-first; completed lists sort newest-first.

Returns `{ "updated_at": string, "total": number, "has_more": boolean, "items": MatchSummary[] }`:

```json
{
  "match_id": "901283",
  "tournament": "Worlds 2026 Swiss",
  "bo_format": "BO3",
  "tournament_patch": "16.18",
  "tournament_stage": "early_swiss_group",
  "status": "pre_match",
  "start_time": "2026-12-09T16:00:00+07:00",
  "team_a": { "name": "T1", "logo_url": null, "resolved_name": "T1", "elo": 1680, "recent_win_rate": 0.70, "match_odds": 1.65 },
  "team_b": { "name": "BLG", "logo_url": null, "resolved_name": "Bilibili Gaming", "elo": 1665, "recent_win_rate": 0.65, "match_odds": 2.20 },
  "market_count": 121, "signal_count": 3, "best_tier": "S", "best_win_prob": 0.684,
  "data_reliability": 0.82, "is_low_data_warning": false,
  "home_score": null, "away_score": null, "round_scores": {}, "result_synced_at": null,
  "bet_count": 0, "bet_profit_k": null, "live_bet_count": 0, "dry_run_bet_count": 0, "live_bet_profit_k": null, "dry_run_bet_profit_k": null,
  "prediction_summary": { "total_signals": 3, "decided": 0, "won": 0, "lost": 0, "void": 0, "hit_rate": null, "by_tier": { "S": { "total": 1, "won": 0, "lost": 0, "void": 0 } } }
}
```

Notes: `bo_format` supports `"OUTRIGHT"` (`bo_type == 0`); `tournament_patch` and `tournament_stage` are optional backward-compatible fields. When a match has both `live` and `dry_run` bets, `live_bet_profit_k` and `dry_run_bet_profit_k` report each mode separately and `bet_profit_k` tracks `live_bet_profit_k` so real-money and virtual P&L are never summed together. For archived matches, `signal_count`, `best_tier`, `best_win_prob`, and `prediction_summary` are derived from `MatchRecord.archived_predictions_json` crossed against synced selection outcomes while the active `predictions` table remains pre-match only.

### GET /api/matches/{match_id}
Returns full match detail across rounds (`Toàn trận` / `full`, `Chung cuộc` / `outright`, `R1`..`R5`), all markets with model overlays (falling back to archived pre-match predictions for completed matches) and synced per-selection `outcome` (`"won" | "lost" | "void" | null`), `placed_bets` (`BetLedgerItem[]`), odds movement points, and historical analytics (with backward-compatible optional `prop_reliability`, `tournament_meta`, `champion_meta`, and expanded `team_comparison` fields):

```json
{
  "match": { "...": "MatchSummary schema above" },
  "rounds": [
    {
      "round_key": "full",
      "round_label": "Toàn trận",
      "markets": [
        {
          "market_id": "mkt_44001", "market_type": "match_winner", "market_category": "main",
          "market_name_vi": "Đội thắng", "is_suspended": false, "overround_pct": 6.34,
          "selections": [
            {
              "selection_id": "sel_880001", "name_vi": "T1", "line": null, "decimal_odds": 1.65,
              "implied_prob_devig": 0.5712, "win_prob": 0.590, "ev_pct": -2.65, "edge_pct": 1.88,
              "tier": "SKIP", "kelly_stake_k": 0.0, "signal_id": null,
              "stat_prob": 0.595, "jev_prob": 0.585, "llm_prob": 0.590, "reasoning_vi": null, "warnings": [], "outcome": null
            }
          ]
        }
      ]
    }
  ],
  "odds_movement": [
    { "timestamp": "2026-12-09T01:30:00Z", "team_a_odds": 1.70, "team_b_odds": 2.12, "total_kills_line": 28.5, "total_kills_under_odds": 1.78 }
  ],
  // Queried via list_match_odds_movement_snapshots (full-match main line-less winner and R1/Toàn trận 2-team total-kills rows, newest 2000 rows reversed) so BO5 prop volume never truncates closing prices; if more than 50 timestamps exist, index 0 (opening) and the latest 49 points are returned. team_a_odds / team_b_odds match full-match match_winner rows only, and total_kills_line excludes single-team, pre-10m, player/support, and non-kill totals. selection.warnings (and /api/signals warnings) include Vietnamese Sharp Steam alerts when direct or side-propagated sharp steam hits.
  "historical_stats": {
    "data_reliability": 0.82,
    "prop_reliability": 0.59,
    "sample_games_a": 24,
    "sample_games_b": 28,
    "warnings": [],
    "tournament_meta": {
      "tournament_name": "Worlds 2026 Swiss",
      "patch_version": "16.18",
      "patch_source": "tournament_games",
      "stage": "early_swiss_group",
      "is_fearless_draft": true,
      "games_played": 16,
      "effective_stage_games": 12.4,
      "meta_maturity": 0.72,
      "blue_side_wr": 0.562,
      "avg_total_kills": 27.8,
      "avg_duration_min": 31.4,
      "avg_total_dragons": 4.9,
      "avg_total_barons": 1.35,
      "avg_total_towers": 12.8
    },
    "champion_meta": {
      "sample_games": 16,
      "unique_champions_picked": 44,
      "top_picks": [{ "champion": "Orianna", "picks": 9, "bans": 4, "wins": 6, "pick_rate": 0.562, "ban_rate": 0.25, "presence_rate": 0.812, "posterior_pick_prob": 0.51, "posterior_ban_prob": 0.24 }],
      "top_bans": [{ "champion": "Aurora", "picks": 2, "bans": 13, "wins": 1, "pick_rate": 0.125, "ban_rate": 0.812, "presence_rate": 0.938, "posterior_pick_prob": 0.14, "posterior_ban_prob": 0.76 }]
    },
    "h2h": {
      "total_matches": 4, "team_a_wins": 2, "team_b_wins": 2, "avg_total_kills": 26.8,
      "recent_results": [{ "date": "2026-10-14", "tournament": "MSI", "score": "3 - 2", "winner": "T1", "avg_kills": 27.4 }]
    },
    "team_comparison": {
      "team_a": {
        "win_rate_last_10": 0.70, "blue_side_wr": 0.75, "red_side_wr": 0.62,
        "avg_kills_for": 14.6, "avg_kills_against": 10.1, "avg_total_kills": 24.7,
        "pre_10m_kills": 3.1, "first_to_5_kills_rate": 0.64, "first_to_10_kills_rate": 0.68,
        "avg_game_duration_min": 30.4, "support_avg_kills": 1.1, "max_player_kills_avg": 7.2, "max_player_deaths_avg": 4.3,
        "patch_version": "16.18", "patch_games_count": 6, "in_tournament_games": 4, "effective_sample_size": 21.4,
        "region_code": "LCK", "region_elo_offset": 85.0, "champion_pool_depth": 0.86,
        "support_kill_aggression": 1.12, "early_agency_score": 0.67,
        "avg_dragons_for": 2.9, "avg_dragons_against": 1.9, "first_dragon_rate": 0.62,
        "avg_barons_for": 0.85, "avg_barons_against": 0.45, "first_baron_rate": 0.64,
        "avg_towers_for": 7.6, "avg_towers_against": 4.1, "first_tower_rate": 0.66,
        "rest_hours": 52.0, "maps_played_last_72h": 2, "is_marquee_brand": true,
        "top_champions": ["Azir", "Gnar", "Kalista"]
      },
      "team_b": { "...": "Same TeamMetrics schema for Team B" }
    },
    "kill_distribution": [{ "bucket": "<20", "prob_pct": 18.2 }, { "bucket": "20-24", "prob_pct": 29.5 }, { "bucket": "25-27", "prob_pct": 20.7 }, { "bucket": "28-32", "prob_pct": 19.4 }, { "bucket": ">32", "prob_pct": 12.2 }],
    "player_props": [{ "team": "T1", "player_name": "Faker", "role": "MID", "avg_kills": 4.8, "avg_deaths": 2.6, "kill_share_pct": 28.4 }]
  },
  "placed_bets": []
}
```

### POST /api/matches/{match_id}/sync-result
Fetches latest score, per-map scores, match status (`finished` / `cancelled` / `started`), and per-selection settlement outcomes (including voided unplayed maps on finished series) from public Raybet `GET /v2/odds` (with `match_type=4` fallback; zero AI calls), persists them on `matches`, settles any newly resolved pending bets for `match_id`, and returns `{ "ok": boolean, "updated": boolean, "status": string, "home_score": number | null, "away_score": number | null, "settled_bets_count": number, "message": string, "detail": MatchDetailResponse }` (`404` if unknown `match_id`).

---

## 4. 1-Click Bet Preview, Execution & Dry-Run Lifecycle

- POST /api/bets/preview: Request `{ match_id, market_id, selection_id, expected_odds, stake_k, signal_id }` -> Response `{ match_id, market_id, selection_id, market_name_vi, selection_name_vi, round_label, expected_odds, live_odds, odds_drift_pct, odds_changed, is_suspended, min_stake_k, max_stake_k, account_balance_k, stake_k, potential_payout_k, potential_profit_k, updated_ev_pct, can_place, warnings }`.
- POST /api/bets/place: Request `{ match_id, market_id, selection_id, signal_id, stake_k, expected_odds, max_odds_drift_pct, mode: "dry_run" | "live", dry_run: boolean, confirm_live: boolean }` -> Response (`200`) `{ bet_id, raybet_order_id, mode, status, match_label, round_label, market_name_vi, selection_name_vi, stake_k, executed_odds, potential_payout_k, win_prob_at_bet, ev_pct_at_bet, placed_at, message }`. Errors: `403` (live locked / unconfirmed), `409` (odds drift > tolerance or suspended), `400` (stake out of bounds / insufficient balance).
- POST /api/bets/{bet_id}/cancel: Cancels `pending` Dry-Run bets (`400` on live or non-pending; `404` if missing), returning updated `BetLedgerItem`.
- POST /api/bets/{bet_id}/settle: Request `{ "status": "won" | "lost" | "void" }` settles a `pending` Dry-Run bet and returns updated `BetLedgerItem` (`400` if live or not pending).
- POST /api/bets/bulk-delete: Request `{ "bet_ids": string[] }` (1-500 IDs) hard-deletes selected Dry-Run bets (any status) and settled/non-pending LIVE bets, cascading deletion of matching `outcome="placed"` rows in `auto_bet_decisions` and pruning the Auto-Bet in-memory decision cache. Atomically rejects with `400` if any requested bet is a `pending` LIVE bet (`404` if none exist). Response `{ ok, deleted_count, deleted_bet_ids, deleted_decisions_count, not_found_ids }`.

---

## 5. Bet Ledger & Backtest Calibration

### GET /api/bets & GET /api/bets/export.csv
- GET /api/bets (`mode`: `"all" | "dry_run" | "live"`, `status`: `"all" | "pending" | "won" | "lost" | "void" | "cancelled"`):
  - `mode_counts`: `{ all, live, dry_run }` (total counts across modes for the selected `status`, used to auto-default Ledger to `LIVE` when LIVE bets exist).
  - `summary`: `{ total_bets, pending_bets, won_bets, lost_bets, void_bets, hit_rate, total_staked_k, net_profit_k, roi_pct, avg_odds, avg_clv_pct, clv_sample_count }`.
  - `breakdowns`: `{ by_tier, by_category, by_market_type, by_tournament, by_source }`, each row `{ key, label, bets, won, lost, hit_rate, staked_k, profit_k, roi_pct, avg_clv_pct }`.
  - `equity_curve` (grouped in `Asia/Ho_Chi_Minh` UTC+7): `[{ date, cumulative_profit_k, cumulative_roi_pct, bets_count }]`.
  - `items`: `[{ bet_id, raybet_order_id, mode, status, match_id, market_id, selection_id, match_label, tournament, round_label, market_type, market_category, source, market_name_vi, selection_name_vi, stake_k, executed_odds, closing_odds, closing_devig_prob, clv_pct, potential_payout_k, profit_k, win_prob_at_bet, ev_pct_at_bet, tier, placed_at, settled_at }]`.
- GET /api/bets/export.csv: UTF-8-BOM `text/csv` attachment (`raybet_bets.csv`) with UTC+7 timestamps, CLV%, source, and P&L.

### GET /api/backtest/latest & POST /api/backtest/run
POST accepts `{ "mode": "walk_forward" | "replay", "bet_mode": "all" | "live" | "dry_run", "max_matches": 200 }`. In `replay` mode, `bet_mode` filters settled ledger rows by mode and deduplicates per `(match_id, selection_id)` (preferring `live` over `dry_run` when `bet_mode == "all"`) so dual-mode bets are not double-counted. Returns `{ run_id, mode, bet_mode, created_at, sample_matches, sample_bets, brier_score, log_loss, overall_hit_rate, overall_roi_pct, max_drawdown_pct, avg_clv_pct, clv_sample_count, suggested_temperature, suggested_weights, suggested_calibration, tier_breakdown: [{ tier, bets, hit_rate, avg_odds, roi_pct, profit_k }], calibration_bins: [{ bin_label, predicted_avg, actual_win_rate, count }] }`.

---

## 6. VPS Dashboard Authentication & Health

- GET /api/health: Unauthenticated Docker/Dokploy probe returning `{"status": "ok"}`.
- GET /api/auth/status: Unauthenticated check returning `{"auth_required": boolean, "authenticated": boolean}`.
- POST /api/auth/login: Request `{"password": string}` -> `{"token": string, "expires_in_sec": 604800}`. When `auth_required` is true, `/api/*` (except `/api/health` and `/api/auth/*`) requires `Authorization: Bearer <token>` (or `?token=` for SSE).

---

## 7. 24/7 Auto-Bet Engine & Bankroll Safety Locks

### GET /api/autobet/status & POST /api/autobet/run
GET returns live lock metrics (per UTC+7 day for `auto_bet_mode`), capped recent decision total (`decisions_total`, up to 3000), and up to 200 newest recent decisions (`recent_decisions`); POST triggers an immediate Auto-Bet pass under the global lock and returns the updated status. Repeated `skipped` or `blocked` decisions for the same `(match_id, selection_id or selection_label, mode, outcome)` update in place (latest timestamp, odds, stake, win_prob, ev_pct, and reason) instead of appending duplicate rows, while `placed` decisions are always recorded. Anti-duplicate checks run before quality/time-window locks so already-placed bets never append late time-window skips. Stored and displayed decisions are capped at the 3000 newest rows.

```json
{
  "enabled": false,
  "mode": "dry_run",
  "active_locks": {
    "anti_duplicate": "strict_selection_and_market",
    "daily_max_stake_k": 200.0, "today_staked_k": 68.0, "daily_cap_remaining_k": 132.0, "daily_cap_reached": false,
    "daily_stop_loss_k": 100.0, "today_realized_pnl_k": -34.0, "stop_loss_tripped": false,
    "allowed_tiers": ["S", "A"], "skip_low_reliability": true, "min_reliability": 0.40,
    "correlation_haircut_enabled": true, "correlation_haircut_factor": 0.7,
    "time_window_min_mins": 0, "time_window_max_hours": 0.0
  },
  "paused_reason": null,
  "today_date_vn": "2026-12-09",
  "today_auto_bets_count": 2,
  "decisions_total": 148,
  "recent_decisions": [
    {
      "timestamp": "2026-12-09T03:45:10Z", "match_id": "901283", "market_id": "mkt_1", "selection_id": "sel_1",
      "match_name": "OIG vs WEG", "selection_label": "R1 • Giết địch tổng số: <27.5", "tier": "S",
      "odds": 1.71, "stake_k": 34.0, "win_prob": 0.65, "ev_pct": 11.15,
      "mode": "dry_run", "outcome": "skipped", "reason_code": "low_reliability",
      "reason_vi": "Bỏ qua do độ tin cậy dữ liệu thấp (15% < 40%)",
      "correlation_group": "tempo_short:R1"
    }
  ]
}
```

### GET /api/autobet/decisions
Returns paginated Auto-Bet decisions from the 3000 newest rows in SQLite ordered newest-first (`timestamp DESC, id DESC`). Query parameters: `page` (int, default `1`, `>= 1`), `page_size` (int, default `25`, `10`-`100`), `outcome` (`"all" | "placed" | "skipped" | "blocked"`, default `"all"`). Out-of-range `page` clamps to `[1, total_pages]`, and `counts` always reports totals across all outcomes within the 3000-row window.

```json
{
  "page": 1,
  "page_size": 25,
  "total": 148,
  "total_pages": 6,
  "outcome": "all",
  "counts": { "all": 148, "placed": 12, "skipped": 130, "blocked": 6 },
  "items": [
    {
      "timestamp": "2026-12-09T03:45:10Z", "match_id": "901283", "market_id": "mkt_1", "selection_id": "sel_1",
      "match_name": "OIG vs WEG", "selection_label": "R1 • Giết địch tổng số: <27.5", "tier": "S",
      "odds": 1.71, "stake_k": 34.0, "win_prob": 0.65, "ev_pct": 11.15,
      "mode": "dry_run", "outcome": "skipped", "reason_code": "low_reliability",
      "reason_vi": "Bỏ qua do độ tin cậy dữ liệu thấp (15% < 40%)",
      "correlation_group": "tempo_short:R1"
    }
  ]
}
```

### GET /api/autobet/skipped-analysis & POST /api/autobet/skipped-analysis/sync-results
- GET `/api/autobet/skipped-analysis`: Evaluates counterfactual win/loss/void outcomes and hypothetical P&L/ROI for unplaced (`skipped` and `blocked`) Auto-Bet decisions against `matches.settlement_results_json`. Excludes `duplicate` skips and any selection/market subsequently placed (in non-cancelled `bet_ledger` or `placed` decisions), and deduplicates across `skipped`/`blocked` by `(match_id, selection_id or selection_label, mode)` keeping the newest record. Legacy rows missing `selection_id`, `win_prob`, or `ev_pct` resolve metadata from active predictions, `archived_predictions_json`, `raw_markets_json`, and `reason_vi`.
  - Query parameters: `days` (`"7" | "30" | "all"`, default `"all"`), `mode` (`"all" | "dry_run" | "live"`, default `"all"`), `stake_mode` (`"kelly" | "flat"`, default `"kelly"`, flat = `100 K`), `reason` (canonical `reason_code` including `decision_risk`, or `"all"`), `result` (`"all" | "settled" | "won" | "lost" | "void" | "pending"`), `page` (`>= 1`), `page_size` (`10`-`100`).
  - Response: `{ filters, thresholds, summary, by_reason, win_prob_buckets, ev_buckets, result_counts, page, page_size, total, total_pages, items }`. `summary`, `by_reason`, `win_prob_buckets`, and `ev_buckets` reflect the global `(days, mode, stake_mode)` slice; `win_prob_buckets` and `ev_buckets` mark `below_threshold` and `crosses_threshold` against active `auto_bet_min_win_prob` / `auto_bet_min_ev_pct`.
- POST `/api/autobet/skipped-analysis/sync-results?days=7|30|all`: Triggers read-only Raybet `/v2/odds` result sync (zero AI calls) for unresolved matches referenced by skipped/blocked decisions, including overdue `pre_match`, `started`, and `finished` matches missing `settlement_results_json`. Returns `{ ok, checked, updated, finished, message }`.

---

## 8. Telegram Alerts & Hot Raybet Session Updater

- POST /api/notifications/telegram/test: Sends Vietnamese test message to `telegram_chat_id`; returns `{ "ok": true, "message": string }`.
- GET /api/notifications/new-matches/status: Returns independent new-match watcher state `{ enabled, telegram_enabled, watcher_enabled, running, interval_minutes, last_checked_at, next_run_at, known_matches_count, last_new_count, last_filtered_count, last_status, last_message, last_error }`.
- POST /api/notifications/new-matches/check: Triggers an immediate lightweight Raybet `/v2/match` scan (decoupled from Auto-Scan and AI providers) to baseline or notify newly listed pre-match LOL matches; returns `{ ok, status, baseline_initialized, notified, new_matches_count, filtered_showmatch_count, new_matches, message, watcher }`.
- POST /api/system/credentials/raybet: Request `{ local_storage_json?, user_token?, jwt?, device_id? }`. Validates live against GET /v2/user before persisting to data/localStorage.json without echoing secrets; returns `{ ok, username, balance_k, session_valid, message }`.
