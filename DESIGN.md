---
name: QuantPilot
description: Calm technical bench for a data and AI systems project. Neutral dark surfaces, one muted green accent, numbers in mono.
colors:
  bg: "#0B0D10"
  surface: "#12151A"
  raised: "#181C22"
  border: "rgba(255,255,255,0.08)"
  border-strong: "rgba(255,255,255,0.16)"
  text: "#E6E8EB"
  muted: "#8A93A0"
  accent: "#3ECF8E"
  accent-hover: "#5AD9A0"
  accent-ink: "#06140D"
  success: "#4CC38A"
  warn: "#E5A54B"
  error: "#F2777A"
  info: "#6CB4EE"
chart:
  grounded: "#56B4E9"
  ungrounded: "#E69F00"
  ok: "#009E73"
  format-error: "#CC79A7"
  infra: "#F0E442"
  excluded: "#5B6472"
typography:
  ui: "Inter (next/font, --font-sans)"
  numbers: "JetBrains Mono 400/500/600 (next/font, --font-mono), tabular-nums"
  wordmark: "Orbitron 700/900 (next/font, --font-wordmark), logo only"
  scale: [12, 14, 16, 20, 28, 40]
spacing: "4/8 px grid; content max width 1200 px"
radius: { control: "10px", card: "12px", pill: "9999px" }
motion: { fast: "150ms", base: "200ms", ease: "cubic-bezier(0.16, 1, 0.3, 1)" }
---

# QuantPilot design system

Applies to the shell and the three main pages: `/` (Overview), `/research` and `/lab`. The legacy pages (`/investigate`, `/dashboard`, `/companies`, `/investigations`) keep the older desk styling through the legacy Tailwind keys (`osd`, `readout`, `caution`, `hud`) and `DeskChrome`; they are not part of this system yet.

## Principles

- A reviewer should see the workflow, the evidence and the uncertainty. Charts show CIs; verdicts say "no clear effect" when an interval includes 0.
- Every number on a page comes from the committed snapshot JSON or an API response. Components format values; they never invent them.
- The accent green is for primary actions, focus rings and the "live" dot. Status colours carry meaning (success, warn, error, info) and are not decoration.
- Motion is functional only: 150–200 ms colour and transform transitions on hover, toggles and tab changes. `prefers-reduced-motion` turns transitions and smooth scrolling off.

## Tokens

Tokens live in two places that must agree:

- `frontend/app/globals.css` defines `--qp-*` CSS variables. Colours are RGB channels (`--qp-bg: 11 13 16`) so Tailwind opacity modifiers work (`bg-brand/10`).
- `frontend/tailwind.config.ts` maps them to class names: `bg`, `surface`, `raised`, `line`, `line-strong`, `fg`, `muted`, `brand` (`DEFAULT`, `hover`, `ink`), `success`, `warn`, `danger`, `info`; font sizes `text-12` to `text-40`; `rounded-control`, `rounded-card`, `rounded-pill`; `shadow-subtle`, `shadow-pop`; `duration-fast`, `duration-base`; `max-w-content`.

Utilities in `globals.css`: `.num` (mono, tabular figures) for every number, `.ease-out-expo` for transitions. Focus is a 2 px accent outline with a 2 px offset on every interactive element.

## Contrast (WCAG 2.2 AA)

`frontend/lib/contrast.test.ts` reads the tokens from `globals.css` and fails the build if any pair drops below the threshold:

| Pair | Minimum |
| --- | --- |
| text and muted on bg, surface, raised | 4.5:1 |
| accent and status colours on each surface and on their own 10% badge tint | 4.5:1 |
| accent-ink on accent and accent-hover (primary button) | 4.5:1 |
| chart marks (Okabe–Ito, effect, axis) on surface | 3:1 (non-text) |

`frontend/qa/capture-lab.mjs` also runs axe-core (WCAG 2.0–2.2 A/AA plus best practice) on `/`, `/research` and `/lab` at 1440 and 390 px.

## Charts

- Grounded is `#56B4E9` with a circle marker and a solid line; ungrounded is `#E69F00` with a square marker and a dashed line. The shape and dash keep the arms distinct without colour.
- Forest plot: filled marker and an "Effect" badge when the 95% CI excludes 0, hollow marker and "No clear effect" otherwise. The zero line is dashed. Each row is focusable and has a tooltip with arm rates, the difference, the CI and n.
- Charts are hand-built SVG and HTML; there is no chart library.

## Components (`frontend/components/ui/`)

| Component | Use |
| --- | --- |
| `Card` | Surface container: 1 px border, 12 px radius, subtle shadow |
| `StatTile` | Label, big number, delta chip (pp and 95% CI), verdict, optional `Sparkline`, footnote |
| `SegmentedControl` | Single choice with radio-group semantics; Tab enters, arrow keys and Home/End move |
| `Tooltip` | Hover or focus opens, Escape or blur closes; the trigger gets `aria-describedby` |
| `Badge`, `Dot` | Status labels in a tone |
| `Callout` | Inline info, warn, error or success message with an icon |
| `EmptyState`, `ErrorState` | Calm states with an explanation and next actions |
| `Skeleton` | Loading placeholders; pulse, static under reduced motion |
| `SectionHeader` | Section title with an anchor link that appears on hover or focus |
| `CodeBlock` | Commands with a copy button; keyboard-scrollable |
| `Button`, `ButtonLink` | Primary (accent), secondary and ghost |

Shell (`frontend/components/shell/AppShell.tsx`): skip link, left rail with icons and labels at `md` and up, a bottom bar on mobile, a sticky top bar with the page title and the data-source chip. The chip dot is green only when a live API answered; static snapshot, checking and offline are grey.

Lab-specific parts live in `frontend/components/lab/` (forest plot, trend chart, outcome bars, audit gap bars, twin-test diagram, sortable twin table, sticky section nav).
