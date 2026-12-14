---
name: dashboard
description: >
  Adaptive Areas dashboard and panel work. Use for questions, planning, reviews or changes involving
  the dashboard, panel, frontend or UI; the Overview, Configuration and Analysis tabs; navigation,
  views, cards, layout, RC.15 design, responsive or accessible display, loading/empty/error states,
  dashboard texts or DTOs, and browser checks. German triggers include Dashboard, Panel, Oberfläche,
  Übersicht, Konfiguration, Analyse, Reiter, Navigation, Ansicht, Karte and Darstellung.
---

# Dashboard

The binding reference is `docs/specifications/dashboard.md`; §2 holds the current navigation and
design standard. Where older sections of that file disagree with §2, §2 applies. Read it before any
change. Files: `custom_components/adaptive_areas/frontend/`, `dashboard_texts/*.json`,
`dashboard.py`, `websocket.py`.

## Boundaries

- Python is the source of truth: `dashboard.py` shapes DTOs, `websocket.py` validates and exposes
  them, the panel presents. No domain decisions in JavaScript and no invented fields.
- Data is shaped per user role on the server. The frontend is not a privacy boundary.
- No new request, listener, timer or polling without a stated need.

## Navigation

Three main tabs: **Overview** and **Room details** (all users; function and decision detail is
administrator-only) and **Configuration** (administrators). Room details has no settings; administrators
switch light and switch groups and apply or end manual climate control there. It links to the configuration section of the same Area. Analysis, Cleaning, Room usage, Add Area, Global settings and the integration page are in the "more actions"
menu. Do not add a main tab.

## Hierarchy

- Classify each field before showing it: primary (area state), detail (feature context),
  diagnostic (missing or faulty sources), internal (never shown).
- State first, reasons second, technical sources last. No raw keys, enums or `undefined`.
- Absent features take no space; unknown stays "unknown", never 0.

## Design

- Cards with the `tone-box` style and one tone per function (`CFG_TONES`, `data-tone`).
- Native elements first (`ha-card`, `ha-switch`, `ha-icon`, `ha-alert`) and theme variables.
- No optimistic switch state: the UI follows the real entity state.
- Configuration is one page of collapsible sections with side navigation and one save/cancel bar.
  Hidden or collapsed fields must not cause invisible validation errors.

## States

Every view handles loading, empty, error and connection loss, with translated, safe text. A live
update must not overwrite unsaved input or move focus.

## Texts

All visible text comes from `dashboard_texts/en.json` and `de.json`.

## Verify

Follow [references/browser-check.md](references/browser-check.md) and state what was not checked.
