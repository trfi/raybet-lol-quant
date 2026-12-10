# Design system ("Broadcast")

Dark-only esports-broadcast look: condensed italic display type, slanted and cut-corner shapes, one cobalt accent. Tokens are declared once in the `@theme` block of frontend/src/index.css and used as Tailwind utilities (`bg-panel`, `text-cobalt-text`, ...). Primitives live in frontend/src/components/ui/.

## Color

| Token | Value | Use |
|---|---|---|
| bg / panel / raise | #0a0a0c / #121216 / #1a1a20 | page, cards, hover and nested surfaces |
| line / line-2 | #26262e / #383842 | dividers, input borders, inactive bar segments |
| fg / muted / dim | #f4f4f6 / #a4a4b0 / #8a8a96 | text tiers; dim is the floor for readable text |
| cobalt | #0047ab | fills only: primary buttons, selected states, probability bars next to their printed value |
| cobalt-text | #6e9de6 | accent text, focus ring, thin rules and markers |
| live / live-text / live-deep | #d0343a / #ff8a8a / #1c0b0b | LIVE mode only: danger fills, LIVE text, LIVE surfaces |
| neg | #ff8a8a | losses and failed states |
| pos | #3ccfbf | realized profit, positive ROI/CLV, won bets, healthy providers, the active proxy, Auto-Bet running in Dry-Run, high data reliability (≥ 72%, the backend's "high" label), passed tests, successful saves and placed bets |

Why two cobalts: the brand cobalt #0047AB is 2.34:1 on the background, below WCAG AA for text and below 3:1 for UI marks, but white on it is 8.44:1. So #0047AB is used only as a fill: behind white text, or as a probability bar whose value is always printed beside it. #6E9DE6 (6.2:1 or better on every surface) carries accent text, focus outlines and thin markers.

Why red is reserved: red means real money. The LIVE fill was darkened to #d0343a so white labels reach 4.96:1; red-on-dark text uses #ff8a8a. Losses reuse the same pale red. Tiers are shown by letter weight (S cobalt, A white, B dim), not by colored badges.

Why teal for gains: profit, positive ROI/CLV, won bets and healthy providers use #3CCFBF (10.2:1 on bg, 9.0:1 on raise). A plain green such as #5FD08A was rejected because under deuteranopia simulation it is nearly indistinguishable from #FF8A8A, while teal keeps a blue component that stays apart from the red. The "+"/"−" sign remains the primary cue. Teal is text and small marks only (white on it is under 2:1), and it is not used for signal EV/Edge: every signal is positive by construction, so coloring them would flood the Signals view.

Charts take their palette from frontend/src/components/charts/chartTheme.ts (primary #6e9de6, secondary #c8c8d0, pos/neg for P&L) so Explorer and Ledger stay consistent; it duplicates token hex values because Recharts needs literal colors. The cumulative P&L curve is split at zero (teal above, pale red below) with a bounding-box gradient; when the curve never crosses zero it uses a solid color instead, because a gradient on a flat, zero-height line does not render.

## Type

- Saira (UI text) and Saira Condensed (display numbers, headings), self-hosted via @fontsource with the Vietnamese subset, so diacritics render offline and inside the container.
- Numbers use the `num` utility (tabular figures) so columns of odds and stakes align.
- Minimum body size 13 px; meta text 12.5 px uses muted or dim only where contrast stays AA.

## Shape and motion

- `slant` (parallelogram) for primary actions and mode toggles; `cut-corner` / `cut-corner-lg` for cards; no rounded corners except status dots.
- Motion is limited to the drawer slide-in, modal fade, bar width transitions, the skeleton pulse (bones use line on panel and line-2 on raise; raise on panel was too faint to read as content) and the sidebar collapse (200ms width, labels fade in 150ms, icons stay on one 28px axis so nothing jumps); `prefers-reduced-motion` disables them globally in index.css.

## Interaction rules

- Tap targets are at least 44 px on screens below md (Button `sm`, Segmented and filter controls grow to `min-h-11`).
- Focus is a 2 px cobalt-text outline from the base layer; components must not remove it.
- Toggle groups use `aria-pressed`; selected rows and nav items use `aria-current`.
- Modal (components/ui/Modal.tsx) traps focus, closes on Escape and restores focus. Drawer moves focus to its heading and returns it on close; below the lg breakpoint it covers the screen, so it also becomes an aria-modal dialog with the same Tab trap (components/ui/focusTrap.ts). On desktop it stays a non-modal side panel so the list beside it remains usable. A Modal opened over the drawer owns Escape and Tab until it closes.
- Every data view uses StateView for loading, empty and error-with-retry.
- UI copy is Vietnamese with English quant terms (EV, Kelly, CLV, Tier) and contains no em dashes. Navigation and page titles are Vietnamese (Tín hiệu, Trận đấu, Sổ lệnh, Cài đặt); Auto-Bet keeps its product name.
