[![Build Status][ci-status]][actions] [![GitHub Release][releases-shield]][releases] [![License][license-shield]](LICENSE)
[![HACS][hacs-shield]][hacs]

# Adaptive Areas for Home Assistant: Smarter areas, adaptive automation

Adaptive Areas is a Home Assistant custom integration that makes your smart home think for itself through rock-solid presence tracking — the foundation for a truly smart home.

Adaptive Areas knows when a room is occupied (and when it’s not) and reacts automatically. It turns Home Assistant’s Areas into dependable, presence-aware zones so your home feels alive without you lifting a finger. Instead of building dozens of manual automations, let Adaptive Areas control your lights, climate, and other devices so that they do just right thing, at the right time.

### What this means for you:

- 🏠 Areas that know when they’re occupied (and when they’re clear)
- 💡 Lights that only turn on when (and where) they’re needed
- 🌡 Climate that adapts to your presence and routines
- 🌀 Fans that respond automatically to heat, humidity, or CO₂
- 🎶 Media and alerts routed only to occupied spaces

Smart areas that just work, every time, out of the box. Fully customizable if you want it.

### Adaptive Areas Dashboard

Adaptive Areas includes a sidebar dashboard at **Adaptive Areas**. It shows area status, sources, aggregates, environment data, and runtime diagnostics. Administrators can configure Areas there, switch an Area's light groups and switch groups on and off and apply configured climate profiles; other users can only view. See [Using the panel](docs/source/how-to/configuration.md#-using-the-panel).

## Requirements

* Home Assistant 2026.8.0 or newer.
* [HACS](https://hacs.xyz/) with this repository added as a custom repository, or a [manual installation](docs/source/how-to/installation.md).

## Installation

#### Download and install through [HACS (Home Assistant Community Store)](https://hacs.xyz/):

[![Open your Home Assistant instance and add the Adaptive Areas repository to HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=frandle82&repository=adaptive-areas&category=integration)

## ✨ What Adaptive Areas Does

* Detects presence in each area using multiple sources (motion sensors, media players, device trackers, BLE beacons, and more).
* Creates smart groups (lights, fans, climate, media players) that respond to an area’s state automatically.
* Supports secondary states like dark, sleep, and extended for context-aware automation.
* Offers meta-areas (Interior, Exterior, Global, floors), added in the panel, to coordinate multiple areas at once.
* Includes built-in, automation-like features: light control, fan groups, climate profile switching, and more
* Supports native Home Assistant diagnostics, Repairs, System Health, and a privacy-safe recent Decision Trace for troubleshooting.

> [!NOTE]
> Check out the [core concepts](docs/source/concepts/index.md) in the documentation.

## Features

### Presence
* **🕰️ Smart Presence Timeouts:** Each area has a configurable timeout for clearing presence after the last motion. If motion is detected again within the timeout, it resets — no abrupt shutoffs.
* **✋ Presence Hold:** Creates a switch to manually override presence in an area. Useful if sensors aren’t fully reliable yet or for guests.
* **🌿 Optional Area Climate:** Indoor Areas evaluate thermal conditions, moisture, mould risk, air quality, ventilation, cooling, and outdoor-air suitability. Exterior Areas provide reduced environmental and air-quality references. Disabled by default; missing dimensions remain unknown.
* **📊 Optional Cleaning Tracker:** Uses one due binary sensor per Area with a capped score, due stage, remaining time, and overdue details; it never controls devices.
* **🕯️ Secondary States:** Define subtle room states for more nuanced automations:
    * `dark` / `bright`: Based on light sensors or sun
    * `sleep`: Tracked by any entity
    * `extended`: When a room has been occupied beyond a set time
    * `accented`: Track presence based on entertainment like media players
* **🏠 Meta-Areas and Hierarchies:** Set areas as **interior**, **exterior** and assign them to **floors**. Add meta-areas in the panel to track grouped presence (e.g., upstairs occupied). Presence logic and secondary states are inherited and calculated automatically.

### Smart Control
* **🔌 Switch Groups:** Sleep and task switches of an Area, switched by its states, with manual control until the Area is clear.
* **🪟 Cover and Media Player Groups:** One group entity per Area for its covers and media players.
* **💡 Smart Light Groups**: Automatically groups your lights by purpose — overhead, task, accent, and sleep — and controls them based on presence state. Lights can be set to trigger only in the dark or after extended occupancy.
* **🌡️ Climate Control:** A climate profile per area state: a device preset or individual settings (operating mode, temperature or range, fan, humidity, airflow), sent through Home Assistant's climate actions. The device keeps regulating.
* **🧠 Wasp in a Box:** Reliable presence sensing that accounts for people entering/leaving rooms with doors. Combines motion and door/garage sensors to prevent lights from turning off while you’re still inside.
* **🔥 Fan Groups:** Auto-creates a `fan` group entity for each area and lets you control it using an aggregated value like temperature, humidity, or CO₂. Great for exhaust fans, ceiling fans, or air quality fans.
* **📶 Area-Aware Media Player:** Play media (like TTS alerts) only in rooms that are currently occupied. Forward notifications to the right areas — not empty ones.
* **🧮 Sensor Aggregates:** Combines the Area's sensors into one entity per type, chosen from a grouped selection: room climate (average), air quality (highest value), presence and room state, safety (on when any source is on) and optional power and energy (sum). Great for dashboards, alerts, and logic.
* **🚨 Health Sensor:** Auto-aggregated binary sensors for safety-related device classes:
    * `gas`, `smoke`, `moisture` (leaks), `problem`, `safety`
* **📡 BLE Tracker Integration:** Track text-based BLE sensors (like ESPresense, Bermuda, or Room Assistant) directly. Adaptive Areas will convert their values into usable presence sensors automatically.

> [!TIP]
> Learn more about all features in the [documentation](docs/source/features/index.md).

## 🧙 Demo / How can Adaptive Areas help me?

Check out the [Implementation Ideas](docs/source/how-to/library/implementation-ideas-for-every-room.md) documentation to see how you can apply Adaptive Areas to every room in your house.

## 🚀 Getting Started

Go to the documentation [Quick Start](docs/source/how-to/getting-started.md) for installation instructions.

📖 Visit the [documentation](docs/source/index.md) for complete guides, examples, and tips.

Enjoy smarter automations — and areas that finally understand you're still in the room ✨

## 🛠️ Problems/bugs, questions, feature requests?

Visit the [Troubleshooting](docs/source/how-to/troubleshooting.md) documentation for instructions on getting help. Report bugs and feature requests in [GitHub Issues](https://github.com/frandle82/adaptive-areas/issues).

User documentation: [docs/source](docs/source/index.md). Technical documentation: [Architecture](docs/ARCHITECTURE.md) and [Contributing](CONTRIBUTING.md).

## 🌐 Adaptive Areas in your language!

Entities and configuration dialogs are translatable. Translation files exist for English, German, Spanish, French, Dutch, Polish, Brazilian Portuguese, Swedish and Tamil; English is the reference and other languages may be incomplete. The panel texts are available in English and German.

Translations live in [`custom_components/adaptive_areas/translations`](custom_components/adaptive_areas/translations). Contributions are welcome through pull requests.

## Origin and license

Adaptive Areas is developed and maintained as its own project. It originated from [Magic Areas](https://github.com/jseidl/magic-areas) and contains work from that project. Please report problems with Adaptive Areas here, not to Magic Areas.

Adaptive Areas is published under the MIT License. The [LICENSE](LICENSE) file keeps the original copyright notice, and an identical copy is part of the integration folder that gets installed.

## Development

Commit messages follow Conventional Commits. After staging the intended files, run `scripts/commit "type(scope): description"` to validate and commit them. Releases are stable versions only and are published by the maintainer through a manual, approved workflow. See [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/RELEASING.md](docs/RELEASING.md).

[actions]: https://github.com/frandle82/adaptive-areas/actions
[hacs]: https://github.com/hacs/integration
[license-shield]: https://img.shields.io/github/license/frandle82/adaptive-areas.svg?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/frandle82/adaptive-areas.svg?style=for-the-badge
[releases]: https://github.com/frandle82/adaptive-areas/releases
[ci-status]: https://img.shields.io/github/actions/workflow/status/frandle82/adaptive-areas/validation.yaml?style=for-the-badge
[hacs-shield]: https://img.shields.io/badge/HACS-Custom-orange.svg?style=for-the-badge
