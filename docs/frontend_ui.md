# Raybet LOL Quant & 1-Click Betting Desk Frontend

## Architecture & Module Layout

The React + TypeScript + Vite + Tailwind CSS v4 frontend lives under `frontend/` and targets the REST + SSE contract documented in `docs/api_contract.md`. Vite proxies `/api` requests to `http://127.0.0.1:8000` during development.

- `frontend/src/types/api.ts`: Canonical TypeScript interfaces matching all REST, SSE, Auth, Auto-Bet, Telegram, and AI Usage payloads.
- `frontend/src/api/client.ts`: Typed fetch wrapper (`api`), `ApiError`, Bearer token storage (`raybet_dash_token`), automatic `401` interception (`onUnauthorized`), and SSE listener (`subscribePipelineEvents` appending `?token=` when authenticated).
- `frontend/src/utils/format.ts`: Currency formatting in Raybet `VND (K)` units (`formatK`), USD spend (`formatUsd`), token counts (`formatTokens`), percentages, decimal odds, Vietnamese timestamps, and tier/reliability badge helpers.
- `frontend/src/components/auth/LoginGate.tsx`: Password login screen rendered whenever `GET /api/auth/status` reports `auth_required && !authenticated` or any API call returns `401`.
- `frontend/src/components/layout/TopBar.tsx`: Global status header with `truongfiu` balance (`K`), clickable Auto-Bet status pill (`AUTO: TẮT` / `AUTO: DRY-RUN` / `AUTO: LIVE` / `STOP-LOSS DỪNG`), clickable AI spend badge (`AI: $X.XXXX`), provider health pills, Auto-Scan toggle, manual scan button, unmistakable DRY-RUN vs LIVE safety switch, Logout button (when VPS password auth is active), and a prominent red Raybet session-expired banner with 1-click jump to the Hot Token Updater.
- `frontend/src/components/modals/LiveModeConfirmModal.tsx`: Explicit safety dialog requiring the operator to type `LIVE` before unlocking live-betting UI mode, supporting backdrop click and `Escape` close.
- `frontend/src/components/modals/BetConfirmModal.tsx` and `frontend/src/components/modals/BetStakeControls.tsx`: 1-Click Pre-Bet Confirmation modal calling `POST /api/bets/preview`, quick stakes (`34 K`, `50 K`, `100 K`, `Kelly`), estimated payout/net profit, DRY-RUN vs LIVE warning banners, backdrop click and `Escape` close (blocked only during in-flight Live submission), and `POST /api/bets/place`.
- `frontend/src/components/signals/`: Tab 1 (`SignalsTab`, `KpiStrip`, `SignalsFilterBar`, `SignalCard`, `SignalsTable`, `ProbabilityBar`) displaying ranked high-winrate pre-match picks with winrate/EV/category/tier/view filters lifted to `App` and persisted in `localStorage` (`raybet_signals_filters_v1`), model probability comparison bars, Vietnamese reasoning, and data-reliability warnings.
- `frontend/src/components/explorer/`: Tab 2 (`MatchExplorerTab`, `MatchListSidebar`, `MatchMarketPanel`, `MatchStatsCharts`) providing split-view pre-match LOL exploration across rounds (`Toàn trận`, `R1..R5`), main & prop market overlays, kill distribution histogram, team tempo comparisons, odds movement chart, and player props table.
- `frontend/src/components/ledger/`: Tab 3 (`LedgerTab`, `LedgerCharts`, `BacktestTierTable`, `BetHistoryTable`) tracking Dry-Run paper slips vs Live slips, `Hủy lệnh` (`POST /api/bets/{bet_id}/cancel`) plus Dry-Run quick settle (`Thắng` / `Thua` via `POST /api/bets/{bet_id}/settle`), cumulative P&L equity curve, and walk-forward calibration charts.
- `frontend/src/components/settings/`: Tab 4 (`SettingsTab`, `AutoBetPanel`, `AutoBetLocksGrid`, `TelegramAndSessionPanel`, `ProviderDiagnostics`, `AiUsagePanel`) covering 24/7 Auto-Bet + 3 visual bankroll safety lock cards (Anti-Duplicate, Daily Max Stake & Stop-Loss progress bars, Tier & Reliability filter + recent decision log), Telegram Bot alert toggles & test trigger, Hot Raybet `localStorage.json` / `userToken` updater, LLM model selector, proxy/Kelly settings, provider diagnostics, and LLM + TypeSafe Jev token/USD spend tracking.

## Safety & UX Decisions

- **Dry-Run by Default**: `App` initializes manual `betMode` to `"dry_run"`; Auto-Bet LIVE toggle stays disabled until backend `allow_live_execution` is enabled.
- **Zero Secret Exposure**: The frontend never stores or embeds Raybet passwords, JWTs, Telegram tokens, or AI keys; `telegram_bot_token` comes masked from the backend and Raybet credential updates are write-only.
- **No Mock Fallback in Production**: Components strictly fetch from `/api/*` so connectivity, auth, or session-expiry states surface immediately.
