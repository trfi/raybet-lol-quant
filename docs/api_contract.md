# Raybet LOL Pre-Match Quant & Betting Desk API Contract

## Design Rationale & Constraints

- **Single Source of Truth**: Both backend FastAPI routes (`backend/app/`) and frontend React clients (`frontend/src/api/`) strictly conform to this JSON contract.
- **Currency Unit (`K`)**: All monetary amounts (`balance_k`, `stake_k`, `kelly_stake_k`, `max_stake_k`, `min_stake_k`, `potential_payout_k`, `profit_k`, `bankroll_k`) represent thousands of VND matching Raybet UI (for example `206` = `206 K` = 206,000 VND; `34` = `34 K`).
- **Safety-First Dry-Run Default**: Bet placement requires explicit `mode` (`"dry_run"` or `"live"`) plus matching `dry_run` boolean and `confirm_live` guard. The backend rejects live execution unless explicitly armed and odds drift is within tolerance.
- **Zero Secret Leakage**: API responses never include raw JWTs, passwords, proxy credentials, TypeSafe Jev API keys, or LLM API keys (primary or fallback). Only masked status indicators (`configured`, `healthy`, `expires_in_sec`, `****` proxy masks) are exposed.
- **Base URL & Proxy**: Frontend calls `/api/*` relative paths; Vite dev proxy forwards `/api` to `http://127.0.0.1:8000`.

---

## 1. System Status, Health & Pipeline Control

### `GET /api/system/status`
Returns account balance, provider health, scheduler state, and active safety mode.

```json
{
  "server_time": "2026-12-09T02:25:00Z",
  "account": {
    "username": "truongfiu",
    "balance_k": 206.0,
    "currency": "VND_K",
    "session_valid": true,
    "token_expires_in_sec": 3420,
    "last_synced_at": "2026-12-09T02:24:40Z"
  },
  "providers": {
    "raybet": {
      "status": "healthy",
      "latency_ms": 210,
      "message": "Connected to rbvn6.com",
      "last_check_at": "2026-12-09T02:24:40Z"
    },
    "lol_stats": {
      "status": "healthy",
      "latency_ms": 480,
      "message": "Leaguepedia + Oracle's Elixir cache active",
      "last_check_at": "2026-12-09T02:24:40Z"
    },
    "jev": {
      "status": "healthy",
      "latency_ms": 620,
      "message": "TypeSafe Jev jev-latest ready",
      "last_check_at": "2026-12-09T02:24:40Z"
    },
    "llm": {
      "status": "healthy",
      "latency_ms": 840,
      "message": "Reasoning model online",
      "last_check_at": "2026-12-09T02:24:40Z"
    }
  },
  "scheduler": {
    "enabled": true,
    "running": false,
    "interval_minutes": 5,
    "last_run_at": "2026-12-09T02:20:00Z",
    "next_run_at": "2026-12-09T02:25:00Z",
    "current_stage": "idle",
    "progress_pct": 100,
    "last_run_summary": "Scanned 3 matches, 242 markets, 6 signals"
  },
  "safety": {
    "dry_run_default": true,
    "allow_live_execution": false,
    "max_single_stake_k": 100.0,
    "max_odds_drift_pct": 3.0
  },
  "kpis": {
    "upcoming_matches": 3,
    "total_markets_analyzed": 242,
    "active_signals": 6,
    "tier_s_signals": 2,
    "avg_top_win_prob": 0.692,
    "avg_top_ev_pct": 8.4
  }
}
```

Provider `status` enum: `"healthy" | "degraded" | "offline" | "unconfigured"`.
Scheduler `current_stage` enum: `"idle" | "scraping_raybet" | "fetching_lol_stats" | "running_quant_jev_llm" | "saving_signals" | "error"`.

### `POST /api/pipeline/run`
Manually triggers a full pre-match scrape + historical enrichment + Quant/Jev/LLM analysis cycle.

Request:
```json
{
  "force_refresh_stats": false,
  "include_props": true
}
```

Response (`202 Accepted` or `200 OK`):
```json
{
  "run_id": "run_20261209_022510",
  "status": "started",
  "started_at": "2026-12-09T02:25:10Z",
  "message": "Đã kích hoạt quét & phân tích kèo LOL trước trận"
}
```

### `GET /api/pipeline/events` (Server-Sent Events)
Streams real-time pipeline status updates (`text/event-stream`). Each `data:` JSON payload:

```json
{
  "run_id": "run_20261209_022510",
  "stage": "running_quant_jev_llm",
  "progress_pct": 65,
  "message": "Đang đánh giá Jev & LLM cho trận OIG vs WEG (R1)",
  "matches_found": 3,
  "signals_generated": 4,
  "timestamp": "2026-12-09T02:25:22Z"
}
```

### `GET /api/config` & `PATCH /api/config`
Reads or updates runtime settings (persisted in SQLite settings table; never returns raw secrets — `proxy_url`, every item in `proxy_urls`, `proxy_pool_status[*].proxy`, and `telegram_bot_token` are masked with `****` on GET, and untouched masked entries containing `****` are preserved on PATCH without overwriting stored credentials). Proxy entries accept `http://user:pass@host:port`, `socks5://user:pass@host:port`, `host:port:user:pass` (normalized and URL-encoded automatically), or `host:port`.

```json
{
  "proxy_url": "http://demo_user:****@192.0.2.10:8080",
  "proxy_urls": [
    "http://demo_user:****@192.0.2.10:8080",
    "socks5://demo_user:****@192.0.2.11:1080"
  ],
  "proxy_pool_status": [
    {
      "index": 0,
      "proxy": "http://demo_user:****@192.0.2.10:8080",
      "is_active": true,
      "healthy": true,
      "failure_count": 0,
      "cooldown_remaining_sec": 0,
      "last_error": ""
    }
  ],
  "proxy_enabled": false,
  "scan_interval_minutes": 5,
  "scheduler_enabled": true,
  "bankroll_k": 206.0,
  "kelly_fraction": 0.25,
  "max_single_stake_k": 50.0,
  "min_win_prob": 0.60,
  "min_ev_pct": 2.0,
  "max_odds_drift_pct": 3.0,
  "allow_live_execution": false,
  "llm_model": "gpt-6.2-astra",
  "llm_fallback_enabled": true,
  "llm_fallback_model": "",
  "llm_fallback_configured": true,
  "llm_fallback_base_url": "https://fallback.example.invalid/v1",
  "auto_bet_enabled": false,
  "auto_bet_mode": "dry_run",
  "daily_max_stake_k": 200.0,
  "daily_stop_loss_k": 100.0,
  "auto_bet_allowed_tiers": ["S", "A"],
  "auto_bet_skip_low_reliability": true,
  "auto_bet_min_reliability": 0.40,
  "auto_bet_min_win_prob": 0.62,
  "auto_bet_min_ev_pct": 3.0,
  "correlation_haircut_enabled": true,
  "correlation_haircut_factor": 0.7,
  "auto_bet_min_mins_before_start": 0,
  "auto_bet_max_hours_before_start": 0.0,
  "auto_sync_bankroll": false,
  "bankroll_min_floor_k": 50.0,
  "bankroll_max_cap_k": 2000.0,
  "steam_move_threshold_pct": 5.0,
  "steam_move_window_min": 30,
  "steam_block_adverse_autobet": true,
  "telegram_enabled": false,
  "telegram_bot_token": "****1234",
  "telegram_chat_id": "",
  "telegram_notify_on_bet": true,
  "telegram_notify_on_expiry": true,
  "telegram_notify_on_risk": true,
  "telegram_daily_digest_enabled": true,
  "telegram_commands_enabled": false,
  "socketcluster_enabled": false,
  "snapshot_retention_days": 21
}
```

### `GET /api/config/llm-models`
Lists available reasoning models from both the primary LLM endpoint (`data/llm-api.txt`) and the optional secondary failover LLM endpoint (`data/llm-api-2.txt`) alongside pricing metadata per 1M tokens.

```json
{
  "current_model": "gpt-6.2-astra",
  "available_models": [
    {
      "id": "gpt-6.2-astra",
      "label": "GPT-6.2 Astra",
      "input_price_per_1m_usd": 2.50,
      "output_price_per_1m_usd": 10.00,
      "is_default": true
    },
    {
      "id": "gpt-6.2-sol",
      "label": "GPT-6.2 Sol",
      "input_price_per_1m_usd": 0.60,
      "output_price_per_1m_usd": 2.40,
      "is_default": false
    }
  ],
  "fallback_enabled": true,
  "fallback_configured": true,
  "fallback_base_url": "https://fallback.example.invalid/v1",
  "fallback_current_model": "gpt-4o-mini",
  "fallback_available_models": [
    {
      "id": "gpt-4o-mini",
      "label": "gpt-4o-mini",
      "input_price_per_1m_usd": 0.0,
      "output_price_per_1m_usd": 0.0,
      "is_default": true
    }
  ]
}
```

### `GET /api/usage/ai`
Returns aggregated token usage, question count, and USD cost across LLM and TypeSafe Jev calls plus the 50 most recent API call logs.

```json
{
  "total_cost_usd": 0.0482,
  "total_tokens": 18420,
  "total_calls": 14,
  "last_24h_cost_usd": 0.0315,
  "by_provider": {
    "llm": {
      "calls": 8,
      "input_tokens": 14200,
      "output_tokens": 4220,
      "total_tokens": 18420,
      "cost_usd": 0.0412
    },
    "jev": {
      "calls": 6,
      "input_tokens": 0,
      "output_tokens": 0,
      "total_tokens": 0,
      "question_count": 48,
      "cost_usd": 0.0070
    }
  },
  "by_model": [
    {
      "provider": "llm",
      "model": "gpt-6.2-astra",
      "calls": 8,
      "input_tokens": 14200,
      "output_tokens": 4220,
      "total_tokens": 18420,
      "question_count": 0,
      "cost_usd": 0.0412
    },
    {
      "provider": "jev",
      "model": "jev-1.14.0",
      "calls": 6,
      "input_tokens": 0,
      "output_tokens": 0,
      "total_tokens": 0,
      "question_count": 48,
      "cost_usd": 0.0070
    }
  ],
  "recent_logs": [
    {
      "id": 14,
      "created_at": "2026-12-09T03:10:12Z",
      "provider": "llm",
      "model": "gpt-6.2-astra",
      "call_type": "match_eval",
      "match_id": "38483527",
      "input_tokens": 1850,
      "output_tokens": 520,
      "total_tokens": 2370,
      "question_count": 0,
      "cost_usd": 0.0098,
      "cost_source": "estimated",
      "latency_ms": 1420
    }
  ]
}
```

### `POST /api/system/refresh-auth`
Validates Raybet session/balance and tests connectivity for all 4 providers (passing `force_ai_ping=True` to Jev healthcheck). Returns updated `account` and `providers` objects. Note: when live validation explicitly fails (`account_session_valid = false`), `GET /api/system/status` always returns `session_valid: false` and never masks it with on-disk credential presence.

### `POST /api/system/proxies/reset`
Resets all proxy cooldowns, failure counters, and `last_error` fields in `ProxyPoolManager`, returning the active proxy index to `0`.

Response (`200 OK`):
```json
{
  "status": "ok",
  "proxy_pool_status": [
    {
      "index": 0,
      "proxy": "http://demo_user:****@192.0.2.10:8080",
      "is_active": true,
      "healthy": true,
      "failure_count": 0,
      "cooldown_remaining_sec": 0,
      "last_error": ""
    }
  ]
}
```

### `POST /api/system/proxies/{index}/test`
Tests outbound connectivity, latency, and exit IP through the configured proxy at 0-based `index` without exposing raw credentials or hijacking the active proxy when a backup succeeds. Returns `404` if `index` is out of range.

Response (`200 OK`):
```json
{
  "ok": true,
  "index": 0,
  "proxy": "http://demo_user:****@192.0.2.10:8080",
  "latency_ms": 145,
  "exit_ip": "192.0.2.10",
  "message": "Proxy #1 kết nối thành công (145 ms • IP 192.0.2.10).",
  "proxy_pool_status": []
}
```

### `POST /api/system/proxies/{index}/select`
Manually selects the proxy at 0-based `index` as the active proxy in `ProxyPoolManager` (clearing any cooldown on that entry) and syncs the active proxy into the cached `LolStatsService`. Returns `404` if `index` is out of range.

Response (`200 OK`):
```json
{
  "status": "ok",
  "active_index": 1,
  "active_proxy": "http://demo_user:****@192.0.2.11:8080",
  "message": "Đã chuyển sang dùng Proxy #2 (http://demo_user:****@192.0.2.11:8080).",
  "proxy_pool_status": []
}
```

### `POST /api/system/llm/test`
Sends a lightweight JSON chat-completion probe against either LLM Provider #1 (`"primary"`) or Provider #2 (`"fallback"`) using an optional `model` override.

Request:
```json
{
  "provider": "primary",
  "model": "gpt-6.2-sol"
}
```

Response (`200 OK`):
```json
{
  "ok": true,
  "provider_slot": "primary",
  "configured": true,
  "model": "gpt-6.2-sol",
  "resolved_model": "gpt-6.2-sol",
  "latency_ms": 620,
  "status_code": 200,
  "message": "Provider #1 hoạt động tốt (gpt-6.2-sol • 620 ms)."
}
```

### `POST /api/system/providers/{provider_name}/check`
Independently validates a single provider (`raybet`, `lol_stats`, `jev`, or `llm`), updates `PipelineState.providers[provider_name]` (plus Raybet account balance/session and Telegram notifications when `provider_name == "raybet"`), and returns `{provider, health, account, providers}`. Returns `400` for unknown provider names.

### `POST /api/system/backup`
Triggers an immediate SQLite online backup (`sqlite3 .backup` + `PRAGMA optimize`, pruning backups older than 7 days) under `backups/` next to the active SQLite database.

Response (`200 OK`):
```json
{
  "ok": true,
  "backup_path": "/app/data/runtime/backups/raybet_backup_20261209_033000.sqlite3",
  "filename": "raybet_backup_20261209_033000.sqlite3",
  "size_bytes": 245760,
  "pruned_count": 0,
  "created_at": "2026-12-09T03:30:00Z",
  "message": "Đã sao lưu SQLite thành công (raybet_backup_20261209_033000.sqlite3)"
}
```

### `GET /api/diagnostics/daily-review`
Read-only operational diagnostics summary protected by `DashboardAuthMiddleware` (returns `401` when `DASHBOARD_PASSWORD` is configured and no valid Bearer token is provided). Never queries `app_settings` or exposes credentials; all `error_message` and `reason_vi` strings are scrubbed of proxy passwords, Telegram bot tokens, Bearer tokens, and query secrets.

Query parameters:
- `days` (int, default `30`, validated `1`–`90`): lookback window for `bets_totals`.

Response (`200 OK`):
```json
{
  "generated_at": "2026-12-09T03:55:00Z",
  "window_days": 30,
  "pipeline_runs_24h": {
    "total": 288,
    "completed": 286,
    "failed": 2,
    "running": 0,
    "avg_duration_sec": 18.42,
    "recent_errors": [
      {
        "run_id": "run_20261209_031500",
        "started_at": "2026-12-09T03:15:00Z",
        "error_message": "Upstream timeout via http://user:****@192.0.2.10:8080"
      }
    ]
  },
  "autobet_decisions_24h": {
    "total": 94,
    "by_outcome": {
      "placed": 6,
      "skipped": 82,
      "blocked": 6
    },
    "top_skip_block_reasons": [
      {
        "reason_vi": "Bỏ qua do độ tin cậy dữ liệu thấp (15% < 40%)",
        "count": 48,
        "outcome": "skipped"
      }
    ]
  },
  "market_snapshots_stats": {
    "total_rows": 14820,
    "rows_24h": 1240,
    "opening_count": 3100,
    "closing_count": 2840
  },
  "unmodelable_markets_sample": [
    {
      "market_type": "exotic_prop",
      "market_name_vi": "Kèo phụ khác",
      "count": 14
    }
  ],
  "bets_totals": {
    "live": {
      "total": 42,
      "settled": 38,
      "pending": 4,
      "won": 25,
      "lost": 12,
      "void": 1
    },
    "dry_run": {
      "total": 265,
      "settled": 240,
      "pending": 25,
      "won": 162,
      "lost": 74,
      "void": 4
    },
    "all": {
      "total": 307,
      "settled": 278,
      "pending": 29
    }
  }
}
```

Field notes:
- `pipeline_runs_24h.recent_errors`: up to 10 newest failed/errored runs within the last 24 hours.
- `autobet_decisions_24h.top_skip_block_reasons`: top 15 `(reason_vi, outcome)` buckets for `skipped` / `blocked` decisions within 24 hours ordered by count descending.
- `unmodelable_markets_sample`: top 20 `(market_type, market_name_vi)` pairs where `stat_prob` is null ordered by count descending.
- `bets_totals`: unbounded SQL aggregation over non-cancelled bets (`status != "cancelled"`) placed within `window_days`.

---

## 2. Top High-Winrate Pre-Match Signals

### `GET /api/signals`
Query parameters:
- `min_win_prob` (float, default `0.55`, range `0.0`–`0.95`)
- `min_ev_pct` (float, default `0.0`)
- `market_category` (`"all" | "main" | "prop"`, default `"all"`)
- `tiers` (comma-separated `"S,A,B"`, default `"S,A,B"`)
- `match_id` (optional string)
- `sort_by` (`"score" | "win_prob" | "ev_pct" | "start_time"`, default `"score"`)
- `search` (optional substring match across teams, tournament, market, selection, round)
- `tournament` (optional tournament name filter)
- `hide_low_data` (boolean, default `false`, excludes `data_reliability < 0.4` or `data_reliability_label == "low"`)

Response:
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
      "team_a": "OIG",
      "team_b": "WEG",
      "start_time": "2026-12-09T16:00:00+07:00",
      "round_label": "R1",
      "market_id": "mkt_44102",
      "selection_id": "sel_881204",
      "market_type": "total_kills_ou",
      "market_category": "prop",
      "market_name_vi": "Giết địch tổng số",
      "selection_name_vi": "<27.5",
      "line": 27.5,
      "decimal_odds": 1.71,
      "odds_updated_at": "2026-12-09T02:24:35Z",
      "win_prob": 0.684,
      "implied_prob_raw": 0.5848,
      "implied_prob_devig": 0.5501,
      "overround_pct": 6.32,
      "edge_pct": 13.39,
      "ev_pct": 16.96,
      "tier": "S",
      "kelly_stake_k": 34.0,
      "min_stake_k": 10.0,
      "max_stake_k": 3333.0,
      "stat_prob": 0.672,
      "jev_prob": 0.695,
      "llm_prob": 0.680,
      "data_reliability": 0.82,
      "data_reliability_label": "high",
      "reasoning_vi": "Cả OIG và WEG có nhịp độ giao tranh đầu trận chậm (trung bình 23.4 mạng/ván trong 15 ván gần nhất). Mô hình Negative Binomial và Jev đều đánh giá xác suất Xỉu 27.5 mạng đạt ~68.4%, vượt xa xác suất khử biên của Raybet (55.0%).",
      "warnings": [],
      "already_placed": false,
      "placed_modes": []
    }
  ]
}
```

Field definitions:
- `tier`: `"S" | "A" | "B" | "SKIP"`
- `market_category`: `"main"` (Đội thắng, Tỷ số bản đồ chính xác, Điểm chấp bản đồ, Tổng số bản đồ lớn nhỏ) or `"prop"` (Điểm chấp số mạng giết địch, Giết địch tổng số, Trước phút 10:00, Đội đầu tiên 5/10 mạng, Cá nhân giết/chết cao nhất, Vị trí hỗ trợ, Tướng còn sống, etc.)
- `data_reliability_label`: `"high" | "medium" | "low"` (low flags showmatch/thin-sample teams)
- `jev_prob` and `llm_prob` may be `null` if a provider was temporarily degraded; UI renders graceful N/A indicators.

---

## 3. Pre-Match LOL Matches & Full Market Explorer

### `GET /api/matches`
Returns upcoming pre-match LOL matches with top-level summary and signal counts.

```json
{
  "updated_at": "2026-12-09T02:24:40Z",
  "items": [
    {
      "match_id": "901283",
      "tournament": "LOL Caster and Host Championship",
      "bo_format": "BO3",
      "status": "pre_match",
      "start_time": "2026-12-09T16:00:00+07:00",
      "team_a": {
        "name": "OIG",
        "logo_url": null,
        "resolved_name": "OIG",
        "elo": 1512,
        "recent_win_rate": 0.45,
        "match_odds": 2.12
      },
      "team_b": {
        "name": "WEG",
        "logo_url": null,
        "resolved_name": "WEG",
        "elo": 1598,
        "recent_win_rate": 0.65,
        "match_odds": 1.69
      },
      "market_count": 121,
      "signal_count": 3,
      "best_tier": "S",
      "best_win_prob": 0.684,
      "data_reliability": 0.82,
      "is_low_data_warning": false
    }
  ]
}
```

### `GET /api/matches/{match_id}`
Returns full match detail across all rounds (`Toàn trận`, `R1`, `R2`, `R3`, `R4`, `R5`), every main and prop market with model overlays, odds movement history, and historical team/player analytics.

```json
{
  "match": {
    "match_id": "901283",
    "tournament": "LOL Caster and Host Championship",
    "bo_format": "BO3",
    "status": "pre_match",
    "start_time": "2026-12-09T16:00:00+07:00",
    "team_a": {
      "name": "OIG",
      "logo_url": null,
      "resolved_name": "OIG",
      "elo": 1512,
      "recent_win_rate": 0.45,
      "match_odds": 2.12
    },
    "team_b": {
      "name": "WEG",
      "logo_url": null,
      "resolved_name": "WEG",
      "elo": 1598,
      "recent_win_rate": 0.65,
      "match_odds": 1.69
    },
    "market_count": 121,
    "signal_count": 3,
    "best_tier": "S",
    "best_win_prob": 0.684,
    "data_reliability": 0.82,
    "is_low_data_warning": false
  },
  "rounds": [
    {
      "round_key": "full",
      "round_label": "Toàn trận",
      "markets": [
        {
          "market_id": "mkt_44001",
          "market_type": "match_winner",
          "market_category": "main",
          "market_name_vi": "Đội thắng",
          "is_suspended": false,
          "overround_pct": 6.34,
          "selections": [
            {
              "selection_id": "sel_880001",
              "name_vi": "OIG",
              "line": null,
              "decimal_odds": 2.12,
              "implied_prob_devig": 0.4435,
              "win_prob": 0.410,
              "ev_pct": -13.08,
              "edge_pct": -3.35,
              "tier": "SKIP",
              "kelly_stake_k": 0.0,
              "signal_id": null,
              "stat_prob": 0.405,
              "jev_prob": 0.415,
              "llm_prob": 0.410,
              "reasoning_vi": null,
              "warnings": []
            },
            {
              "selection_id": "sel_880002",
              "name_vi": "WEG",
              "line": null,
              "decimal_odds": 1.69,
              "implied_prob_devig": 0.5565,
              "win_prob": 0.590,
              "ev_pct": -0.29,
              "edge_pct": 3.35,
              "tier": "SKIP",
              "kelly_stake_k": 0.0,
              "signal_id": null,
              "stat_prob": 0.595,
              "jev_prob": 0.585,
              "llm_prob": 0.590,
              "reasoning_vi": null,
              "warnings": []
            }
          ]
        }
      ]
    }
  ],
  "odds_movement": [
    {
      "timestamp": "2026-12-09T01:30:00Z",
      "team_a_odds": 2.05,
      "team_b_odds": 1.74,
      "total_kills_line": 28.5,
      "total_kills_under_odds": 1.78
    }
  ],
  "historical_stats": {
    "data_reliability": 0.82,
    "sample_games_a": 24,
    "sample_games_b": 28,
    "warnings": [],
    "h2h": {
      "total_matches": 4,
      "team_a_wins": 1,
      "team_b_wins": 3,
      "avg_total_kills": 24.8,
      "recent_results": [
        {
          "date": "2026-10-14",
          "tournament": "Summer Cup",
          "score": "1 - 2",
          "winner": "WEG",
          "avg_kills": 25.3
        }
      ]
    },
    "team_comparison": {
      "team_a": {
        "win_rate_last_10": 0.40,
        "blue_side_wr": 0.50,
        "red_side_wr": 0.33,
        "avg_kills_for": 11.4,
        "avg_kills_against": 13.8,
        "avg_total_kills": 25.2,
        "pre_10m_kills": 2.9,
        "first_to_5_kills_rate": 0.42,
        "first_to_10_kills_rate": 0.38,
        "avg_game_duration_min": 31.8,
        "support_avg_kills": 0.9,
        "max_player_kills_avg": 6.4,
        "max_player_deaths_avg": 5.1
      },
      "team_b": {
        "win_rate_last_10": 0.70,
        "blue_side_wr": 0.75,
        "red_side_wr": 0.62,
        "avg_kills_for": 14.6,
        "avg_kills_against": 10.1,
        "avg_total_kills": 24.7,
        "pre_10m_kills": 3.1,
        "first_to_5_kills_rate": 0.64,
        "first_to_10_kills_rate": 0.68,
        "avg_game_duration_min": 30.4,
        "support_avg_kills": 1.1,
        "max_player_kills_avg": 7.2,
        "max_player_deaths_avg": 4.3
      }
    },
    "kill_distribution": [
      { "bucket": "<20", "prob_pct": 18.2 },
      { "bucket": "20-24", "prob_pct": 29.5 },
      { "bucket": "25-27", "prob_pct": 20.7 },
      { "bucket": "28-32", "prob_pct": 19.4 },
      { "bucket": ">32", "prob_pct": 12.2 }
    ],
    "player_props": [
      {
        "team": "OIG",
        "player_name": "MidA",
        "role": "MID",
        "avg_kills": 4.8,
        "avg_deaths": 3.1,
        "kill_share_pct": 31.2
      }
    ]
  }
}
```

---

## 4. 1-Click Bet Preview & Execution

### `POST /api/bets/preview`
Re-queries Raybet live odds and stake limits for a selection before confirming a slip.

Request:
```json
{
  "match_id": "901283",
  "market_id": "mkt_44102",
  "selection_id": "sel_881204",
  "expected_odds": 1.71,
  "stake_k": 34.0,
  "signal_id": "sig_901283_r1_totalkills_u27_5"
}
```

Response:
```json
{
  "match_id": "901283",
  "market_id": "mkt_44102",
  "selection_id": "sel_881204",
  "market_name_vi": "Giết địch tổng số",
  "selection_name_vi": "<27.5",
  "round_label": "R1",
  "expected_odds": 1.71,
  "live_odds": 1.71,
  "odds_drift_pct": 0.0,
  "odds_changed": false,
  "is_suspended": false,
  "min_stake_k": 10.0,
  "max_stake_k": 3333.0,
  "account_balance_k": 206.0,
  "stake_k": 34.0,
  "potential_payout_k": 58.14,
  "potential_profit_k": 24.14,
  "updated_ev_pct": 16.96,
  "can_place": true,
  "warnings": []
}
```

### `POST /api/bets/place`
Places a simulated Dry-Run paper bet (`mode: "dry_run"`, `dry_run: true`) or executes a real 1-click Raybet bet (`mode: "live"`, `dry_run: false`, `confirm_live: true`).

Request:
```json
{
  "match_id": "901283",
  "market_id": "mkt_44102",
  "selection_id": "sel_881204",
  "signal_id": "sig_901283_r1_totalkills_u27_5",
  "stake_k": 34.0,
  "expected_odds": 1.71,
  "max_odds_drift_pct": 3.0,
  "mode": "dry_run",
  "dry_run": true,
  "confirm_live": false
}
```

Response (`200 OK`):
```json
{
  "bet_id": "bet_dry_20261209_022600",
  "raybet_order_id": null,
  "mode": "dry_run",
  "status": "placed_dry_run",
  "match_label": "OIG vs WEG",
  "round_label": "R1",
  "market_name_vi": "Giết địch tổng số",
  "selection_name_vi": "<27.5",
  "stake_k": 34.0,
  "executed_odds": 1.71,
  "potential_payout_k": 58.14,
  "win_prob_at_bet": 0.684,
  "ev_pct_at_bet": 16.96,
  "placed_at": "2026-12-09T02:26:00Z",
  "message": "Đã ghi nhận đơn Dry-Run 34 K @ 1.71 (Không trừ tiền thật)"
}
```

Error responses (`400` / `409` / `403`):
- `403`: Live execution requested while `allow_live_execution` is disabled or `confirm_live` is false.
- `409`: Live odds drifted beyond `max_odds_drift_pct` or market suspended; returns `detail` plus `live_odds`.
- `400`: Stake below `min_stake_k`, above `max_single_stake_k`, or exceeds account balance.

### `POST /api/bets/{bet_id}/cancel`
Cancels a `pending` Dry-Run bet (`mode == "dry_run"`), setting `status: "cancelled"`, `profit_k: 0.0`, and `settled_at` to current UTC timestamp. Cancelled bets are excluded from active exposure and P&L calculations.

Response (`200 OK`): returns the updated `BetLedgerItem` record with `status: "cancelled"`.
Error (`400 Bad Request`): returns a Vietnamese `detail` string when the bet is a Live Raybet order (Raybet API does not support cancelling accepted live orders) or is already settled/cancelled; `404 Not Found` if `bet_id` does not exist.

### `POST /api/bets/{bet_id}/settle`
Manually settles a `pending` Dry-Run bet (`mode == "dry_run"`) for paper-trading simulation and Daily Stop-Loss verification.

Request:
```json
{
  "status": "won"
}
```
Allowed `status`: `"won" | "lost" | "void"`. Computes `profit_k` (`round(stake_k * (executed_odds - 1), 2)` for `"won"`, `-stake_k` for `"lost"`, `0.0` for `"void"`), sets `settled_at`, and returns the updated `BetLedgerItem`. Returns HTTP `400` if the bet is `live` or not `pending`.

---

## 5. Bet Ledger & Backtest Calibration

### `GET /api/bets`
Query parameters: `mode` (`"all" | "dry_run" | "live"`), `status` (`"all" | "pending" | "won" | "lost" | "void" | "cancelled"`). `equity_curve` dates are grouped in `Asia/Ho_Chi_Minh` (`UTC+7`).

Response:
```json
{
  "summary": {
    "total_bets": 18,
    "pending_bets": 3,
    "won_bets": 11,
    "lost_bets": 4,
    "void_bets": 0,
    "hit_rate": 0.733,
    "total_staked_k": 612.0,
    "net_profit_k": 148.5,
    "roi_pct": 24.26,
    "avg_odds": 1.76,
    "avg_clv_pct": 2.85,
    "clv_sample_count": 12
  },
  "breakdowns": {
    "by_tier": [
      { "key": "S", "label": "Tier S", "bets": 8, "won": 6, "lost": 1, "hit_rate": 0.8571, "staked_k": 320.0, "profit_k": 98.4, "roi_pct": 35.14, "avg_clv_pct": 3.2 }
    ],
    "by_category": [],
    "by_market_type": [],
    "by_tournament": [],
    "by_source": []
  },
  "equity_curve": [
    {
      "date": "2026-12-01",
      "cumulative_profit_k": 24.1,
      "cumulative_roi_pct": 14.2,
      "bets_count": 3
    }
  ],
  "items": [
    {
      "bet_id": "bet_dry_20261209_022600",
      "raybet_order_id": null,
      "mode": "dry_run",
      "status": "pending",
      "match_id": "901283",
      "match_label": "OIG vs WEG",
      "tournament": "LOL Caster and Host Championship",
      "round_label": "R1",
      "market_type": "total_kills_ou",
      "market_category": "prop",
      "source": "manual",
      "market_name_vi": "Giết địch tổng số",
      "selection_name_vi": "<27.5",
      "stake_k": 34.0,
      "executed_odds": 1.71,
      "closing_odds": 1.65,
      "closing_devig_prob": 0.571,
      "clv_pct": 2.09,
      "potential_payout_k": 58.14,
      "profit_k": 0.0,
      "win_prob_at_bet": 0.684,
      "ev_pct_at_bet": 16.96,
      "tier": "S",
      "placed_at": "2026-12-09T02:26:00Z",
      "settled_at": null
    }
  ]
}
```

### `GET /api/bets/export.csv`
Query parameters: `mode` (`"all" | "dry_run" | "live"`), `status` (`"all" | ...`). Returns a UTF-8-BOM (`text/csv; charset=utf-8`) attachment (`raybet_bets.csv`) with UTC+7 timestamps, source, market metadata, closing odds, CLV%, and P&L.

### `GET /api/backtest/latest` & `POST /api/backtest/run`
`POST /api/backtest/run` accepts optional JSON `{ "mode": "walk_forward" | "replay", "max_matches": 200 }` (default `"walk_forward"`). `"replay"` evaluates actual settled ledger bets with closing-line CLV and scipy-optimized calibration suggestions (`suggested_calibration`, `suggested_temperature`, `suggested_weights`).

```json
{
  "run_id": "bt_20261209_020000",
  "mode": "walk_forward",
  "created_at": "2026-12-09T02:00:00Z",
  "sample_matches": 420,
  "sample_bets": 164,
  "brier_score": 0.184,
  "log_loss": 0.542,
  "overall_hit_rate": 0.677,
  "overall_roi_pct": 9.8,
  "max_drawdown_pct": 6.4,
  "avg_clv_pct": null,
  "clv_sample_count": 0,
  "suggested_temperature": null,
  "suggested_weights": null,
  "suggested_calibration": null,
  "tier_breakdown": [
    { "tier": "S", "bets": 38, "hit_rate": 0.763, "avg_odds": 1.66, "roi_pct": 18.4, "profit_k": 236.0 },
    { "tier": "A", "bets": 64, "hit_rate": 0.688, "avg_odds": 1.74, "roi_pct": 10.2, "profit_k": 195.0 },
    { "tier": "B", "bets": 62, "hit_rate": 0.613, "avg_odds": 1.81, "roi_pct": 3.5, "profit_k": 64.0 }
  ],
  "calibration_bins": [
    { "bin_label": "55-60%", "predicted_avg": 0.578, "actual_win_rate": 0.562, "count": 32 },
    { "bin_label": "60-65%", "predicted_avg": 0.625, "actual_win_rate": 0.641, "count": 48 },
    { "bin_label": "65-70%", "predicted_avg": 0.674, "actual_win_rate": 0.685, "count": 44 },
    { "bin_label": "70-80%", "predicted_avg": 0.742, "actual_win_rate": 0.750, "count": 28 },
    { "bin_label": "80%+", "predicted_avg": 0.835, "actual_win_rate": 0.833, "count": 12 }
  ]
}
```

---

## 6. VPS Dashboard Authentication & Health

### `GET /api/health`
Unauthenticated healthcheck endpoint for Docker/Dokploy probes. Returns `{"status": "ok"}`.

### `GET /api/auth/status`
Unauthenticated endpoint indicating whether `DASHBOARD_PASSWORD` is configured and whether the caller's `Authorization: Bearer <token>` header is valid.

```json
{
  "auth_required": true,
  "authenticated": false
}
```

### `POST /api/auth/login`
Verifies `DASHBOARD_PASSWORD` and issues a signed Bearer token (stored in browser `localStorage` under `raybet_dash_token`). When `auth_required` is true, all `/api/*` endpoints except `/api/health` and `/api/auth/*` require `Authorization: Bearer <token>` (or `?token=<token>` query param for SSE `GET /api/pipeline/events`), returning HTTP `401` if missing/invalid.

Request:
```json
{
  "password": "operator-password"
}
```

Response (`200 OK`):
```json
{
  "token": "signed_session_token",
  "expires_in_sec": 604800
}
```

---

## 7. 24/7 Auto-Bet Engine & 3 Bankroll Safety Locks

### `GET /api/autobet/status`
Returns current Auto-Bet state, live metrics for the 3 safety locks (evaluated per `Asia/Ho_Chi_Minh` UTC+7 day for the active `auto_bet_mode`), and recent execution/skip/block decisions.

```json
{
  "enabled": false,
  "mode": "dry_run",
  "active_locks": {
    "anti_duplicate": "strict_selection_and_market",
    "daily_max_stake_k": 200.0,
    "today_staked_k": 68.0,
    "daily_cap_remaining_k": 132.0,
    "daily_cap_reached": false,
    "daily_stop_loss_k": 100.0,
    "today_realized_pnl_k": -34.0,
    "stop_loss_tripped": false,
    "allowed_tiers": ["S", "A"],
    "skip_low_reliability": true,
    "min_reliability": 0.40,
    "correlation_haircut_enabled": true,
    "correlation_haircut_factor": 0.7,
    "time_window_min_mins": 0,
    "time_window_max_hours": 0.0
  },
  "paused_reason": null,
  "today_date_vn": "2026-12-09",
  "today_auto_bets_count": 2,
  "recent_decisions": [
    {
      "timestamp": "2026-12-09T03:45:10Z",
      "match_id": "901283",
      "match_name": "OIG vs WEG",
      "selection_label": "R1 • Giết địch tổng số: <27.5",
      "tier": "S",
      "odds": 1.71,
      "stake_k": 34.0,
      "mode": "dry_run",
      "outcome": "skipped",
      "reason_vi": "Bỏ qua do độ tin cậy dữ liệu thấp (15% < 40%)",
      "correlation_group": "kills_total:R1"
    }
  ]
}
```

### `POST /api/autobet/run`
Triggers an immediate Auto-Bet evaluation pass over current signals under the global execution lock and returns the updated `GET /api/autobet/status` payload.

---

## 8. Telegram Alerts & Hot Raybet Session Updater

### `POST /api/notifications/telegram/test`
Sends a Vietnamese test alert to the configured Telegram `chat_id` using `telegram_bot_token`.

Response:
```json
{
  "ok": true,
  "message": "Đã gửi tin nhắn thử tới Telegram thành công."
}
```

### `POST /api/system/credentials/raybet`
Hot-updates Raybet session credentials on a running 24/7 VPS without SSH or container restart. Validates against `GET /v2/user` before persisting to `data/localStorage.json` and never echoes raw tokens.

Request:
```json
{
  "local_storage_json": "{...}",
  "user_token": null,
  "jwt": null,
  "device_id": null
}
```

Response:
```json
{
  "ok": true,
  "username": "truongfiu",
  "balance_k": 206.0,
  "session_valid": true,
  "message": "Đã cập nhật & xác thực phiên Raybet thành công (Số dư: 206.0 K)."
}
```
