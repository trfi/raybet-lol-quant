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

Why two cobalts: the brand cobalt #0047AB is 2.34:1 on the background, below WCAG AA for text and below 3:1 for UI marks, but white on it is 8.44:1. So #0047AB is used only as a fill: behind white text, or as a probability bar whose value is always printed beside it. #6E9DE6 (6.2:1 or better on every surface) carries accent text, focus outlines and thin markers.

Why red is reserved: red means real money. The LIVE fill was darkened to #d0343a so white labels reach 4.96:1; red-on-dark text uses #ff8a8a. Losses reuse the same pale red, profits are plain white with a "+", so P&L reads by sign without introducing green. Tiers are shown by letter weight (S cobalt, A white, B dim), not by colored badges.

Charts take their palette from frontend/src/components/charts/chartTheme.ts (primary #6e9de6, secondary #c8c8d0) so Explorer and Ledger stay consistent; it duplicates token hex values because Recharts needs literal colors.

## Type

- Saira (UI text) and Saira Condensed (display numbers, headings), self-hosted via @fontsource with the Vietnamese subset, so diacritics render offline and inside the container.
- Numbers use the `num` utility (tabular figures) so columns of odds and stakes align.
- Minimum body size 13 px; meta text 12.5 px uses muted or dim only where contrast stays AA.

## Shape and motion

- `slant` (parallelogram) for primary actions and mode toggles; `cut-corner` / `cut-corner-lg` for cards; no rounded corners except status dots.
- Motion is limited to the drawer slide-in, modal fade and bar width transitions; `prefers-reduced-motion` disables them globally in index.css.

## Interaction rules

- Tap targets are at least 44 px on screens below md (Button `sm`, Segmented and filter controls grow to `min-h-11`).
- Focus is a 2 px cobalt-text outline from the base layer; components must not remove it.
- Toggle groups use `aria-pressed`; selected rows and nav items use `aria-current`.
- Modal (components/ui/Modal.tsx) traps focus, closes on Escape and restores focus. Drawer moves focus to its heading and returns it on close; below the lg breakpoint it covers the screen, so it also becomes an aria-modal dialog with the same Tab trap (components/ui/focusTrap.ts). On desktop it stays a non-modal side panel so the list beside it remains usable. A Modal opened over the drawer owns Escape and Tab until it closes.
- Every data view uses StateView for loading, empty and error-with-retry.
- UI copy is Vietnamese with English quant terms (EV, Kelly, CLV, Tier) and contains no em dashes.
