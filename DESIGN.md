---
name: Rigzy
description: Warm-white editorial paper report. Fine graph-paper grid, charcoal ink, Instrument Serif headings, koi green as the single spot colour.
colors:
  bg: "#F4F1E7"
  surface: "#FAF8F1"
  surface-soft: "#EFECE1"
  elevated: "#ECE8DB"
  line: "rgba(28, 30, 24, 0.14)"
  line-strong: "rgba(28, 30, 24, 0.34)"
  ink: "#1C1E18"
  ink-2: "#3B3D33"
  muted: "#5F6154"
  accent: "#356B2D"
  accent-ink: "#F7F5EC"
  green: "#2F7029"
  red: "#A23A29"
  amber: "#85560F"
  band: "#CFCBB9"
typography:
  display:
    fontFamily: "Instrument Serif, Iowan Old Style, Palatino Linotype, Georgia, serif"
    fontSize: "clamp(44px, 6vw, 76px)"
    fontWeight: 400
    lineHeight: 1.0
  body:
    fontFamily: "Archivo, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: "Archivo, -apple-system, BlinkMacSystemFont, Segoe UI, sans-serif"
    fontSize: "11.5px"
    fontWeight: 700
    letterSpacing: "0.13em"
  mono:
    fontFamily: "ui-monospace, SFMono-Regular, SF Mono, Menlo, Consolas, monospace"
    fontSize: "12.5px"
    fontWeight: 400
rounded:
  sm: "4px"
  pill: "999px"
spacing:
  xs: "8px"
  sm: "16px"
  md: "28px"
  lg: "48px"
  xl: "96px"
components:
  nav-pill:
    backgroundColor: "rgba(244, 241, 231, 0.55)"
    textColor: "{colors.ink}"
    rounded: "{rounded.pill}"
    backdropFilter: "blur(20px) saturate(1.8)"
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.bg}"
    rounded: "{rounded.pill}"
    padding: "11px 20px"
  button-accent:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.accent-ink}"
    rounded: "{rounded.pill}"
    padding: "14px 24px"
  input-mint:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "6px"
    padding: "14px 16px"
---

# Design System: Rigzy

## Overview

**Creative North Star: "Paper edition, measured record"**

Rigzy is a warm-white editorial report that a trader can read fast. The page is tinted paper (`#F4F1E7`) laid over a faint 26px graph-paper grid. Charcoal ink carries the text, Instrument Serif carries the large headings, and koi green is the single spot colour taken from the ASCII-koi hero artwork. Every number is printed as a measured record next to its status, reason, sample size and timestamp.

**Key Characteristics:**
- Warm paper ground with a fine graph-paper grid
- Instrument Serif display headings paired with Archivo body text
- Hairline ink rules and translucent paper panels instead of heavy cards
- Koi green used sparingly for actions, computed signals and links
- Colour only for direction, status and the single accent
- Mono font only for numbers, mint addresses and timestamps

## Colours

All colour is defined once in `app/globals.css` under `.paper`; components read the CSS custom properties instead of hard-coding hex values.

### Primary
- **Ink** (#1C1E18): headings, body text and the primary CTA fill.
- **Ink-2** (#3B3D33): supporting body copy and secondary labels.
- **Muted** (#5F6154): small labels, captions and attribution.

### Neutral
- **Paper** (#F4F1E7): page ground.
- **Surface** (#FAF8F1): panel and input fill.
- **Surface soft** (#EFECE1): footer and quiet bands.
- **Elevated** (#ECE8DB): nested surfaces and chart tracks.
- **Line** (rgba(28, 30, 24, 0.14)): hairline dividers.
- **Line strong** (rgba(28, 30, 24, 0.34)): panel borders and emphasised rules.

### State
- **Koi green** (#356B2D): accent for actions, links, computed marks and positive movement.
- **Red** (#A23A29): negative movement and error states.
- **Amber** (#85560F): waiting, not yet elapsed, or accumulating status.
- **Band** (#CFCBB9): the middle half of comparable launches in cohort bars.

### Named Rules
**The Evidence Rule.** Colour marks movement, status or the single action. A number without a measured value is never coloured as a result.

**The Paper Rule.** Panels are translucent warm paper, not dark boxes. Redesigns stay inside the paper palette instead of falling back to the legacy dark theme.

## Typography

**Display:** Instrument Serif (400, normal and italic) for hero headlines, token names, section titles and disclosure summaries.

**Body:** Archivo (400–800) for paragraphs, labels, buttons and data values.

**Mono:** system monospace with tabular numerals for mint addresses, timestamps and raw figures.

Headlines are large but light; body copy is 15–16px with 1.6 line-height; micro-labels are uppercase, letter-spaced and muted.

## Layout

- Shared shell: max width 1180px, 24px side padding (16px under 640px), placed on the 26px graph-paper grid.
- Landing page: full-bleed hero around the ASCII-koi artwork with a soft paper veil for contrast, then editorial sections separated by hairline rules.
- Token report: identity header, a translucent overview panel with three key findings, then numbered measurement sections (price performance, volume and activity, trading flow, cross-pool activity, historical cohorts, technical details).
- Sticky navigation is a floating liquid-glass pill with a solid fallback when backdrop blur is unsupported.

## Components

### Navigation
- Floating pill with 999px radius, translucent paper fill, blur/saturate backdrop, top sheen and inset highlight.
- Brand mark plus serif wordmark on the left; section links on desktop; ink pill CTA "Analyse a token" on the right.
- Links are real anchors so sections remain keyboard reachable; hover shows a 1px underline.

### Buttons
- Primary action: ink fill, paper text, 999px radius; hovers to koi green.
- Search submit: full-width ink button in the hero form on mobile, inline on desktop.

### Inputs
- Warm-white field, 1px ink-strong border, 6px radius. Focus shows a koi-green border and soft green ring; errors switch the border to red.

### Status and data
- Status: small dot plus plain lowercase words (computed, observing, not yet elapsed, gap).
- Metric tiles: label, tabular value, status badge and reason line, with a subtle tooltip on hover/focus.
- Charts: SVG built from stored values only, with hairline gridlines, muted axis text and koi green for the token series.
- Cohort panels: light track, `--band` middle-half band, ink median line and koi-green mark for this token; percentile only when the peer sample is at least 20.

### Error and empty states
- Every route, including the 404 page, uses the paper chrome and serif state heading.
- Missing, stale or failed data is named with its reason; no placeholder or sample numbers stand in for real values.

## Do's and Don'ts

### Do:
- Keep the paper ground, graph grid and hairline rules.
- Use Instrument Serif for display headings and Archivo for interface text.
- Print the status, reason, sample size and observation time next to every measured value.
- Keep layouts usable at 390px and 1440px, with wide tables inside horizontal scroll containers.

### Don't:
- Don't reintroduce the old dark theme, dark boxes or neon lime accent on paper routes.
- Don't present missing data as zero or fill gaps with estimates.
- Don't add trading prompts, price predictions, testimonials or invented sample values.
- Don't hard-code new colours outside the `.paper` token set.
