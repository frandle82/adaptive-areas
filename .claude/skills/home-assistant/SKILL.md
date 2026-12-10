---
name: home-assistant
description: Backend work on the Adaptive Areas Home Assistant integration - runtime, config and options flow, entity and device registry, device identity, lifecycle and cleanup, config entry migrations, translations, presence, light control and secondary states. Use before changing anything under custom_components/adaptive_areas/ that is not purely the panel.
---

# Home Assistant backend

Rules live in `AGENTS.md`; design in `docs/ARCHITECTURE.md`; accepted decisions in
`docs/DECISIONS.md`. Run the analysis with the general `graphify` skill first.

## Layout

| Concern | Where (`custom_components/adaptive_areas/`) |
| --- | --- |
| Setup, unload, version gate (`async_migrate_entry`) | `__init__.py` |
| Areas and Meta Areas | `base/adaptive.py` |
| Entity base class | `base/entities.py` |
| Generated IDs and device identity | `helpers/entity_identity.py` |
| Config flow (creates the one GlobalEntry) | `config_flow.py` |
| Validation and saving from the panel | `area_config.py`, `websocket.py` |
| Presentation DTOs for the panel | `dashboard.py` |
| Policy and runtime helpers | `helpers/` |
| GlobalEntry detection | `global_entry.py` |

Platforms are the sibling modules and packages (`binary_sensor/`, `sensor/`, `switch/`,
`media_player/`, `light.py`, `cover.py`, `fan.py`, `number.py`).

## Identity (compatibility critical)

- One GlobalEntry holds every logical Area in `options[areas]`.
- An Area's identity is its stable ID (Home Assistant Area ID, floor ID or Meta type).
- Its device identifier comes from `area_device_identifier(area_id)`:
  `(adaptive_areas, adaptive_area_device_<area_id>)`. **Never** identify the device by
  `config_entry.entry_id` or by a name.
- Entity ID and unique ID come from `generated_ids`; consumers resolve the registered entity with
  `resolve_generated_entity_id`. Do not build IDs by hand and do not change existing ones.

## Entities, async, lifecycle

- Subclass `AdaptiveEntity` (`_attr_has_entity_name = True`, `translation_key`).
- Release every listener and timer on removal or unload (`async_on_remove`, `async_on_unload`).
- Listeners that write state are `@callback` and run on the event loop. No blocking I/O there.
- Treat `None`, `unknown` and `unavailable` as missing. Never substitute a default.
- Details and traps: [references/lifecycle.md](references/lifecycle.md).

## Configuration and migrations

- Only the GlobalEntry at version 3.12 is supported; earlier entries are refused unchanged and never migrated (`docs/DECISIONS.md`, "Supported installation base"). The GlobalEntry has no options flow
  (`async_supports_options_flow`) and is configured in the panel.
- Every save path (flow and `area_config.py`) must apply the same validation.
- The config entry version is `AdaptiveConfigEntryVersion` in `const.py`. A change of stored data
  needs a migration step in `async_migrate_entry` (it currently accepts only the current version), regression tests and a note about downgrade effects.
  An additive optional key can do without a migration; record that decision in `docs/DECISIONS.md`.
- Never rewrite stored configuration silently.

## Translations

| Text | File |
| --- | --- |
| Flows, entities, selectors, Repairs, services | `translations/<lang>.json` (`en.json` is the reference) |
| Source strings checked by tests next to `en.json` | `strings.json` |
| Panel (dashboard) texts | `dashboard_texts/en.json` and `de.json`, served by `adaptive_areas/get_dashboard_texts` |

Do not add a `dashboard` category to `translations/`; Hassfest rejects it. Validate with
`python3 scripts/validate_json.py`.

## Presence, light control, secondary states

Read [references/presence-and-light.md](references/presence-and-light.md) before touching them.
