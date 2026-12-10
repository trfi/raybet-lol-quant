# Raybet LOL Quant & 1-Click Betting Desk Frontend

## Architecture & Module Layout

The React 19 + TypeScript + Vite + Tailwind CSS v4 frontend lives under frontend/ and targets the REST + SSE contract documented in docs/api_contract.md. Vite proxies /api requests to http://127.0.0.1:8000 during development.

- frontend/src/types/api.ts: Canonical TypeScript interfaces matching all REST, SSE, Auth, Auto-Bet (Option 1 haircut, time window, steam guard), Multi-Proxy Pool, Secondary LLM Provider #2, CLV/breakdowns, Replay Backtest, Telegram, AI Usage, TournamentMetaSnapshot, ChampionMetaSummary, ChampionPresenceItem, HistoricalStats (with prop_reliability), and expanded TeamMetrics / TeamComparisonStats payloads.
- frontend/src/api/client.ts: Typed fetch wrapper (api), ApiError, Bearer token storage (raybet_dash_token), automatic 401 interception, SSE listener (subscribePipelineEvents), authenticated file downloads (downloadBetsCsv, downloadConfigJson, downloadSqliteBackup), config JSON import (importConfigJson), SQLite backup restore (restoreSqliteBackup), proxy pool controls, LLM provider probes, single-provider health checks, and on-demand SQLite backup trigger.
- frontend/src/utils/format.ts: Currency formatting in Raybet VND (K) units (formatK), USD spend, token counts, percentages, decimal odds, CLV helpers, Vietnamese timestamps, live countdowns (formatCountdown), and tier/reliability badge helpers.
- frontend/src/App.tsx: Root shell managing auth, persisted signal filters (including sortBy and hideLowData), SSE-driven scan completion (with 90s disconnect fallback), and DRY-RUN/LIVE modal coordination.
- frontend/src/components/auth/LoginGate.tsx: Password login gate triggered by auth_required && !authenticated or HTTP 401.
- frontend/src/components/layout/TopBar.tsx: Global header showing account balance (K), clickable Auto-Bet status pill, AI spend badge, provider health pills, Auto-Scan toggle with live server-synced countdown to scheduler.next_run_at, manual scan button, DRY-RUN vs LIVE safety switch, Logout button, and Raybet session-expired alert banner.
- frontend/src/components/modals/LiveModeConfirmModal.tsx: Safety confirmation requiring the operator to type LIVE before unlocking live-betting UI mode.
- frontend/src/components/modals/BetConfirmModal.tsx and BetStakeControls.tsx: 1-Click Pre-Bet Confirmation modal calling POST /api/bets/preview, quick stakes (34 K, 50 K, 100 K, Kelly), payout/profit preview, safety banners, and POST /api/bets/place.
- frontend/src/components/signals/: Tab 1 (SignalsTab, KpiStrip, SignalsFilterBar, SignalCard, SignalsTable, ProbabilityBar) displaying ranked high-winrate pre-match picks, OUTRIGHT / CHUNG CUỘC badges when bo_format === "OUTRIGHT", already_placed badges, probability comparisons, Vietnamese reasoning, and reliability warnings.
- frontend/src/components/explorer/: Tab 2 (MatchExplorerTab, MatchListSidebar, MatchMarketPanel, MatchStatsCharts, TournamentMetaCard) providing split-view exploration across rounds (Toàn trận, Chung cuộc, R1..R5) and OUTRIGHT badge support in match lists and headers:
  - TournamentMetaCard.tsx (embedded at the top of MatchStatsCharts.tsx whenever tournament_meta, champion_meta, or team patch/region/pool fields exist, with null guards for older cached matches):
    * Header badges: Locked Tournament Patch (Patch 16.xx), Vietnamese stage label (Play-Ins, Đầu Swiss-Bảng, Giữa-Cuối Giải, Knockout Bo5), Fearless Draft badge, and split reliability pills (Kèo chính vs Độ chín Kèo phụ).
    * Tournament baseline strip: Tournament games played, Blue-side Winrate, Avg Kills, Avg Duration, Avg Dragons, Avg Barons, and Avg Towers.
    * Team Meta & Readiness comparison: Region tag, patch games played, Champion Pool Depth %, Early Agency %, rest hours / 72h map load (highlighting < 36h fatigue in amber), and signature champion chips.
    * Champion Meta table/chips: Top priority picks (Pick% vs Ban%) alongside top most-banned OP champions to visually separate Pick Rate from Presence.
- frontend/src/components/ledger/: Tab 3 (LedgerTab, LedgerCharts, LedgerBreakdownPanel, BacktestTierTable, BetHistoryTable) tracking Dry-Run vs Live slips, CLV KPIs, CSV export, Walk-Forward vs Replay backtest toggle, 5-tab breakdowns, UTC+7 cumulative equity curve, and calibration charts.
- frontend/src/components/settings/: Tab 4 (SettingsTab, AutoBetPanel, AutoBetLocksGrid, AutoBetAdvancedGuards, LlmProvidersPanel, ProxySettingsPanel, RiskAndLiveConfigFields, SystemOpsPanel, DataSyncPanel, TelegramAndSessionPanel, ProviderDiagnostics, AiUsagePanel) configuring 24/7 Auto-Bet locks, correlation haircut, pre-start window, steam guard, bankroll sync, SocketCluster, SQLite backup, VPS-to-local Config JSON & SQLite Export/Import with Safe Import guard, Telegram alerts, Hot Raybet session updater, Primary/Fallback LLM providers, multi-proxy pool, and AI spend logs.

## Safety & UX Decisions

- Dry-Run by Default: App initializes manual betMode to dry_run; Auto-Bet LIVE toggle stays disabled until backend allow_live_execution is enabled.
- Zero Secret Exposure: The frontend never stores or embeds Raybet passwords, JWTs, Telegram tokens, or AI keys; secret fields arrive masked and Raybet credential updates are write-only.
- No Mock Fallback in Production: Components strictly fetch from /api/* so connectivity, auth, or session-expiry states surface immediately.
