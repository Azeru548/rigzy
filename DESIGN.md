---
name: Rigzy
description: A clean, calm, light report page. White background, dark text, thin lines, lots of space.
colors:
  bg: "#FFFFFF"
  surface-soft: "#F9FAFB"
  line: "#E5E7EB"
  line-strong: "#D1D5DB"
  ink: "#111827"
  ink-2: "#374151"
  muted: "#6B7280"
  green: "#15803D"
  red: "#B91C1C"
  amber: "#B45309"
typography:
  display:
    fontFamily: "Archivo, -apple-system, Arial, sans-serif"
    fontSize: "clamp(30px, 4.2vw, 44px)"
    fontWeight: 800
    lineHeight: 1.12
  body:
    fontFamily: "Archivo, -apple-system, Arial, sans-serif"
    fontSize: "16px"
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: "Archivo, -apple-system, Arial, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    letterSpacing: "0.04em"
  mono:
    fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    fontSize: "13px"
    fontWeight: 400
rounded:
  sm: "8px"
spacing:
  xs: "8px"
  sm: "16px"
  md: "24px"
  lg: "48px"
components:
  button-primary:
    backgroundColor: "{colors.ink}"
    textColor: "#FFFFFF"
    rounded: "{rounded.sm}"
    padding: "0 22px"
  input-mint:
    backgroundColor: "{colors.bg}"
    textColor: "{colors.ink}"
    rounded: "{rounded.sm}"
    padding: "12px 14px"
---

# Design System: Rigzy

## Overview

**Creative North Star: "Clean and calm"**

Rigzy is a plain, light report page that a trader can read fast. The page is white. Text is dark grey. Thin lines separate parts. Colour is used only where it means something: green for a rise, red for a fall, a small dot for status.

There are no dark boxes. There is no yellow background. Numbers are not in boxes. The layout is one open column with wide space between parts.

**Key Characteristics:**
- White page, dark text, thin grey lines
- Lots of space. One thing at a time.
- Colour only for up/down values and status
- Mono font only for numbers and addresses

## Colors

Use colour with care. Most text is dark grey or mid grey.

### Primary
- **Ink** (#111827): main text and the main button.
- **Ink-2** (#374151): body text.
- **Muted** (#6B7280): small labels and help text.

### Neutral
- **White** (#FFFFFF): page background.
- **Line** (#E5E7EB): thin dividers.

### State
- **Green** (#15803D): a rise, or a computed value.
- **Red** (#B91C1C): a fall, or an error.
- **Amber** (#B45309): waiting, not yet available.

### Named Rules
**The Colour Rule.** Green, red, and amber are only for values and status. Never for decoration.

## Typography

**Font:** Archivo, with a system sans fallback. Mono for numbers and addresses.

Headlines are bold but not huge. Body text is 16px. Labels are small and grey.

## Layout

One column, max width 880px. Sections are separated by space and a thin line. The four price values sit in a row on wide screens and stack on small screens, with no boxes around them.

## Components

### Buttons
- Dark ink button, white text, 8px corners. One main action per view.

### Status
- A small dot plus plain words. Green dot = computed. Amber ring = waiting. Red dot = gap.

### Inputs
- White field, thin grey border, 8px corners. Dark border and soft ring when focused.

### Cohort chart
- A thin light track. A grey band for the middle half of peers. A dark mark for this token.

## Do's and Don'ts

### Do:
- **Do** keep the page white and open, with thin lines only.
- **Do** use colour only for values and status.
- **Do** print the reason next to every waiting or missing value.

### Don't:
- **Don't** use dark boxes, a yellow background, or heavy borders.
- **Don't** put numbers in cards.
- **Don't** use colour for decoration.
