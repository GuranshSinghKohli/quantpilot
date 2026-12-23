---
name: QuantPilot
description: Calm technical bench for a data and AI systems project. Light by default with a dark theme, neutral surfaces, one blue accent, numbers in mono.
colors:
  light:
    bg: "#FAFAF9"
    surface: "#FFFFFF"
    raised: "#F5F5F4"
    border: "#E7E5E4"
    border-strong: "#D6D3D1"
    text: "#1C1917"
    muted: "#6B6760"
    accent: "#3B5BDB"
    accent-hover: "#3450C4"
    accent-ink: "#FFFFFF"
    positive: "#2F7D5B"
    negative: "#B4443C"
    warn: "#A16207"
  dark:
    bg: "#0F1115"
    surface: "#161A20"
    raised: "#1C2129"
    border: "#262B33"
    border-strong: "#363C46"
    text: "#E7E9EC"
    muted: "#8B93A1"
    accent: "#7C93F0"
    accent-hover: "#96A9F4"
    accent-ink: "#0F1115"
    positive: "#5FB38A"
    negative: "#E07A70"
    warn: "#D9A441"
chart:
  grounded: "accent (#3B5BDB light, #7C93F0 dark), circle marker, solid line"
  ungrounded: "#8A8580 light, #7A818C dark, square marker, dashed line"
  ok: "neutral mark (#57534E light, #AEB4BE dark)"
  format-error: "warn"
  infra: "negative"
  excluded: "#8A8580 light, #6A717D dark"
typography:
  ui: "Inter (next/font, --font-sans); headings 600, sentence case"
  numbers: "JetBrains Mono 400/500/600 (next/font, --font-mono), tabular-nums, numbers and code only"
  wordmark: "QuantPilot in Inter 600, letter-spacing -0.02em"
  scale: "tick 12 (axis ticks only), 14 secondary, 15-16 body, 20, 28, 40, fluid 24–52 page titles"
spacing: "4/8 px grid; content max width 1200 px"
radius: { control: "10px", card: "12px", pill: "9999px" }
motion: { fast: "150ms", base: "200ms", ease: "cubic-bezier(0.16, 1, 0.3, 1)" }
---

# QuantPilot design system

Applies to the shell and the three main pages: `/` (Overview), `/research` and `/lab`. The legacy pages (`/investigate`, `/dashboard`, `/companies`, `/investigations`) keep their layout, but their legacy Tailwind keys (`osd`, `readout`, `caution`, `hud`, `cyan`, `magenta`, `up`, `down`) now map to the same theme tokens, so they follow the light and dark themes too.

## Principles

- A reviewer should see the workflow, the evidence and the uncertainty. Charts show CIs; verdicts say "no clear effect" when an interval includes 0.
- Every number on a page comes from the committed snapshot JSON or an API response. Components format values; they never invent them.
- Accent blue identifies actions, focus, selection, the grounded series and the shared graph motif. Positive, negative and warn carry meaning (effect direction, verification status, errors) and are not decoration.
- Overview's `WorkflowAtlas` walks through Event → Entity → Relationship → Market → Research → Verification → Report. Its SVG terrain and node positions illustrate the workflow, not measurements. Each stage is a named button with a caption and previous/next controls. Eval Lab and Research use decorative `SignalField` paths and orbits outside the accessibility tree. No glow, neon, scanlines, grid or CRT backgrounds, pixel fonts, glitch text or mascots.
- Headings are Inter 600 in sentence case, never all caps. Letter-spaced labels are allowed only for tiny section eyebrows.
- Type scale: body text is 15–16 px, secondary text (labels, captions, notes, badges, tooltips, mono footnotes) is 14 px, and 12 px (`text-tick`) is used only for chart axis ticks. `frontend/lib/labPolish.test.ts` scans the redesigned components and fails on any 12 px text class or SVG text under 12 px.
- Verdicts are plain language: "Clear effect (95% CI)" when the interval does not include 0, "No clear effect" when it does. The chip is a focusable button whose tooltip gives the exact difference and CI.
- Controls use short colour and transform transitions. The atlas rises and traces its route once; the other hero illustrations settle with a 4.5 s path trace and tilt on hover or focus. Nothing loops or delays reading. `prefers-reduced-motion` keeps the illustrations static and disables transitions and smooth scrolling.

## Themes

Light is the default. The top bar has a theme toggle (`frontend/components/shell/ThemeToggle.tsx`, `aria-pressed` when dark). The choice is saved in `localStorage` under `qp-theme`; with no saved choice the page follows `prefers-color-scheme` and keeps following it if the system setting changes. An inline script in `<head>` (`THEME_INIT_SCRIPT` in `frontend/lib/theme.ts`) sets `data-theme` on `<html>` before first paint, so there is no flash. Every `localStorage` and `matchMedia` call is inside try/catch; if storage throws, the toggle still switches the theme for the session.

## Tokens

Tokens live in two places that must agree:

- `frontend/app/globals.css` defines `--qp-*` CSS variables in `:root` (light) and `:root[data-theme="dark"]`. Colours are RGB channels (`--qp-bg: 250 250 249`) so Tailwind opacity modifiers work (`bg-brand/10`).
- `frontend/tailwind.config.ts` maps them to class names: `bg`, `surface`, `raised`, `line`, `line-strong`, `fg`, `muted`, `brand` (`DEFAULT`, `hover`, `ink`), `positive`, `negative`, `warn`; font sizes `text-12` to `text-40`; `rounded-control`, `rounded-card`, `rounded-pill`; `shadow-subtle`, `shadow-pop`; `duration-fast`, `duration-base`; `max-w-content`.

Utilities in `globals.css`: `.num` (mono, tabular figures) for every number, `.ease-out-expo` for transitions. Focus is a 2 px accent outline with a 2 px offset on every interactive element.

## Contrast (WCAG 2.2 AA, both themes)

`frontend/lib/contrast.test.ts` reads both token blocks from `globals.css` and fails the build if any pair drops below the threshold:

| Pair | Minimum |
| --- | --- |
| text and muted on bg, surface, raised | 4.5:1 |
| accent, positive, negative and warn on bg, surface, raised | 4.5:1 |
| accent-ink on accent and accent-hover (primary button) | 4.5:1 |
| chart marks (grounded, ungrounded, outcomes, effect, axis) and the focus ring on bg and surface | 3:1 (non-text) |

Coloured badges have a tinted border and coloured text but no fill. A 6% tint put light-theme positive text on its badge below 4.5:1, so the test also checks that no coloured badge tone sets a background.

`frontend/qa/capture-lab.mjs` captures `/`, `/research` (offline) and `/lab` at 1440 and 390 px in both themes and runs axe-core (WCAG 2.0–2.2 A/AA plus best practice) on each.

`frontend/qa/check-bench.mjs` checks alignment and overflow at seven widths from 320 to 1440 px, both motion preferences, expanded Lab sections and legacy navigation and accessibility. Run against a local production preview from `frontend/` with `SHOT_BASE=http://127.0.0.1:3000 node qa/check-bench.mjs`. Both scripts accept `BROWSER_CHANNEL=chrome`; `SHOT_DIR` redirects the captures to a review directory.

## Charts

- Grounded is the accent blue with a circle marker and a solid line; ungrounded is neutral grey with a square marker and a dashed line. The two greys and blues also differ in lightness, but the shape and dash are what keep the arms distinct without colour; a DOM test checks the marker shapes and the legend dash.
- Forest plot: opens on gpt-4o-mini with four rows (hallucinated sells, hold rate, trade validity, shared-rules validity); "Show all metrics" reveals the rest, and the model toggle stays. Filled marker and a coloured "Clear effect (95% CI)" chip (positive when grounding helps, negative when it hurts) when the interval does not include 0; hollow marker and a neutral "No clear effect" chip otherwise. The zero line is dashed and the axis is shared across model views. Each row is focusable and has a tooltip with arm rates, the difference, the CI and n.
- Daily trend: the line is a trailing 5-session average (drawn once 3 of the 5 days have data); the daily values are faint dots (35% opacity) that keep the circle and square shapes, with a `<title>` giving the rate and n. A note under the chart says "Line = 5-day average".
- Session replay: the play button advances through the selected model and metric's sorted session dates, stops on the last date and never starts automatically. The crosshair, date, per-arm rate, sample size and trailing mean follow the same selection. The range input supports touch and keyboard inspection. Missing observations stay `n/a`; zero is a measured value. The replay reads aggregated daily observations, not individual trades.
- Cycle outcomes: ok is a neutral mark, format errors are warn, infrastructure losses are negative, excluded is grey; segments are separated by a 1 px gap.
- Charts are hand-built SVG and HTML; there is no chart library. SVG colours use the same CSS variables, so charts switch with the theme.

## Components (`frontend/components/ui/`)

| Component | Use |
| --- | --- |
| `Card` | Surface container: 1 px border, 12 px radius, subtle shadow |
| `StatTile` | Label, big number, delta chip (pp and 95% CI), verdict, optional `Sparkline`, footnote |
| `SegmentedControl` | Single choice with radio-group semantics; Tab enters, arrow keys and Home/End move; the selected segment uses the accent |
| `Tooltip` | Hover or focus opens, Escape or blur closes; the trigger gets `aria-describedby` |
| `Badge`, `Dot` | Status labels: neutral, accent, positive, negative or warn |
| `Callout` | Inline info, warn, error or success message with an icon |
| `Disclosure` | Collapsed-by-default card on `<details>` with a header, a one-line hint and Show/Hide; content stays in the page |
| `EmptyState`, `ErrorState` | Calm states with an explanation and next actions |
| `Skeleton` | Loading placeholders; pulse, static under reduced motion |
| `SectionHeader` | Section title with an anchor link that appears on hover or focus |
| `CodeBlock` | Commands with a copy button; keyboard-scrollable |
| `Button`, `ButtonLink` | Primary (accent), secondary and ghost |

Shell (`frontend/components/shell/AppShell.tsx`): skip link, left rail with the wordmark, icons and labels at `md` and up, a bottom bar on mobile, a sticky top bar with the page title (the wordmark on mobile), the data-source chip and the theme toggle. The chip dot is positive green only when a live API answered; static snapshot, checking and offline are grey.

Lab-specific parts live in `frontend/components/lab/` (forest plot, trend chart, outcome bars, audit gap bars, twin-test diagram, sortable twin table, sticky section nav).

## Eval Lab layout

Sections are 80 px apart (112 px from `lg`), and a desktop viewport shows at most two charts; `qa/capture-lab.mjs` scrolls the page at 1440×900 and fails if more than two `[data-chart]` elements are in view (the KPI row counts as one). The results, forest plot, daily trend and self-audit are always open. Cycle outcomes, the twin-test diagram and the twin table are collapsed behind `Disclosure` headers. The audit stays expanded because it is the story of the run.
