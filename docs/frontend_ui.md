# Frontend UI

React 19 + TypeScript + Vite + Tailwind CSS v4 under frontend/, consuming the REST + SSE contract in docs/api_contract.md. Vite proxies /api to http://127.0.0.1:8000 in development. Visual tokens and their rationale live in docs/design_system.md.

## Shell and routing

- frontend/src/routing.ts: hash routes `#/signals`, `#/matches/<id>`, `#/autobet`, `#/ledger`, `#/settings/<section>` (sections: autobet, llm, proxy, telegram, system; unknown falls back to autobet). Hash routing needs no server rewrite rules, so the single-container FastAPI static mount keeps working, and every view, match and settings section is deep-linkable (the session-expired banner links to `#/settings/telegram`, the TopBar AI cost to `#/settings/llm`).
- frontend/src/App.tsx: auth gate (a 401 shows LoginGate; any other auth-status failure shows a retryable error and never the app shell, so the desk fails closed), status polling (15 s) plus SSE pipeline events, persisted signal filters, manual DRY-RUN/LIVE mode, and the right-hand bet drawer. Route changes close the mobile nav and scroll main to top; leaving Signals/Matches closes the drawer unless a LIVE order is in flight.
- components/layout/: Sidebar (nav, Settings sub-links, AutoBetSummary), TopBar (provider health, auto-scan control with server-synced scan/resume countdown or upcoming-match watch indicator that pauses immediately when running and opens AutoScanModal when paused to resume, schedule a one-shot timer, or configure auto-resume before upcoming matches and auto-pause when no matches are scheduled, Quét ngay, balance, AI cost, DRY-RUN/LIVE switch), StatusBanners (session expired, striped LIVE banner).
- Collapsed sidebar (lg and up only, choice kept in localStorage `raybet_nav_collapsed`, toggled by the rail button or Ctrl+B / Cmd+B, the shortcut editors use for the side panel): a 56px icon rail that gives the desk more width on long sessions. Labels become hover/focus tooltips; the Signals count and Auto-Bet state move into the tooltip, and Auto-Bet keeps a status cue on its icon so the always-visible state check survives without the AutoBetSummary card: a dot for off/Dry-Run, a text badge (LIVE or DỪNG) for alert states, because the striped LIVE banner only covers manual LIVE mode and color alone is not enough. Settings sub-links open as a flyout on hover or keyboard focus (a mouse click drops focus, so the flyout closes once the pointer leaves), because the Settings page has no in-page section nav; touch devices at lg width get neither hover cue and should use the expanded rail. Below lg the sidebar is the slide-in menu and always shows full labels.
- The Settings sub-links fold behind a chevron next to Settings (choice kept in localStorage `raybet_nav_settings_open`, open by default) so the main nav stays short once the operator knows the sections. The fold does not apply to the collapsed rail's flyout.

## Views

- Signals (components/signals/): the top signal is a VS block, the rest are two-column strips. Tier and category stay inline; win/EV thresholds, sort, tournament, search and hide-low-data fold into "Bộ lọc khác". There is no table/cards toggle: one layout keeps the scan path predictable.
- Matches (components/explorer/): match list plus detail with round and category tabs. Selecting a market tile opens the same bet drawer as a signal. Stats reuse the shared chart theme (components/charts/chartTheme.ts).
- Auto-Bet (components/autobet/): monitoring only: today's P&L, stop-loss room, daily cap, active locks (translating internal codes like `strict_selection_and_market` into Vietnamese labels), server-paginated and outcome-filterable decision log (`GET /api/autobet/decisions`, 25/50/100 per page with outcome counts), and "Chạy ngay". From 2xl the log is one row per decision under column headers so a full day of decisions fits on screen; below 2xl it stacks, because at 1280px the columns are too narrow and every row wrapped anyway. Configuration lives in Settings so there is one place that writes Auto-Bet config.
- Ledger (components/ledger/): summary, equity and calibration charts, responsive bet list, breakdowns, backtest. Settle/cancel controls only render for pending Dry-Run bets because the API rejects them for LIVE.
- Settings (components/settings/): five routed sections over one config draft held in SettingsTab, so unsaved edits survive switching sections. A sticky save bar appears only when the draft differs from the last saved config; saving writes all sections. SystemOpsPanel under System includes the auto-scan toggle, one-shot resume timer (quick +1/+3/+6h presets, custom hours input, and custom datetime picker via utils/schedule.ts), persistent auto-resume before upcoming matches (default 3h, customizable 0.25-48h), and persistent auto-pause when no matches fall inside the configured horizon (default 12h, customizable 0.5-168h), staying synchronized when auto-scan is changed from TopBar. ProxySettingsPanel merges proxy configuration and live pool status into one immediate-action table (index, type, host & port, status with inline cooldown/prior-failure reason and timestamp, persisted last test result OK/latency/IP with one-shot update flash, and per-row Dùng/Test/Sửa/Xóa, plus enable toggle, pool reset, and wide ProxyImportModal/ProxyEditModal/ProxyDeleteModal in ProxyModals.tsx with SOCKS5/HTTP/HTTPS selector and multi-format parsing in utils/proxy.ts). Telegram test, new-match watcher manual check, Raybet session update, proxy management/test/select/reset, provider checks, backups and data import act immediately and never go through the draft. Shared form controls are in components/settings/fields.tsx.

## Bet flow

Selecting a signal or market opens BetDrawerContent (components/betslip/): probability ladder (Raybet de-vig, Quant, Jev, LLM, Ensemble), reasoning, warnings, then BetSlip.

1. Edit: quick stakes 34/50/100/Kelly, payout at analysis odds.
2. Review: POST /api/bets/preview for live odds, drift, suspension, updated EV and balance.
3. Confirm: POST /api/bets/place with `mode`, `dry_run = !isLive`, `confirm_live = isLive`, `expected_odds` from the preview and the configured `max_odds_drift_pct`.

Preview and place are separate steps so the operator always sees the live odds they are confirming. Confirm stays disabled while the preview's `can_place` is false (suspended, drift over the limit, or stake outside the min/safe-cap range); the backend still re-checks the same conditions on place (HTTP 409 for drift/suspension, 400 for stake).

## Safety decisions

- DRY-RUN is the default manual mode. Switching to LIVE requires typing LIVE in LiveModeConfirmModal; the backend still enforces its four-gate check (docs/architecture.md).
- Destructive or money-moving actions confirm in a modal: arming LIVE, running Auto-Bet while it is in LIVE mode, cancelling a Dry-Run bet, restoring SQLite. Safe Import defaults to on.
- The Auto-Bet LIVE mode button stays disabled while the draft has `allow_live_execution` off.
- The drawer cannot be closed while a LIVE order is submitting.
- Secrets never reach the browser: Telegram token and proxy passwords arrive masked, Raybet credential updates are write-only.
- No mock fallback: views fetch /api/* only, and every data view has loading, empty and error (with retry) states.

First loads render a skeleton shaped like the finished view (components/ui/Skeleton.tsx primitives, one *Skeleton file per view) so the layout does not jump when data lands; refetches keep the old content dimmed instead of flashing back to a skeleton. The pre-login auth check and action progress (bet preview, tests) stay as text because they have no layout to preview.
