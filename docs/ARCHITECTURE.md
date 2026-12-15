# Architecture

## Runtime

`custom_components/adaptive_areas/__init__.py` owns Config Entry setup and unload. It creates runtime areas, registers integration services and the custom panel, and forwards platforms to Home Assistant. `AdaptiveArea` and `AdaptiveMetaArea` in `base/adaptive.py` model physical and derived areas. Config Entry data and options are the persisted configuration boundary.

Platform modules create Home Assistant entities for binary sensors, sensors, switches, lights, covers, numbers, fans, and media players. Shared policy and runtime work belongs in `helpers/`; configuration validation and panel updates use `area_config.py` and `config_flow.py`.

Aggregating sensors: the offered types, categories, defaults and methods are defined once in `helpers/aggregate_catalog.py`; `helpers/aggregate_selection.py` derives the effective classes of an Area (stored selection plus the classes in `AGGREGATE_REQUIREMENT_RULES`: Wasp in a Box, fan control, illuminance threshold), the minimum per class (`minimum_source_count`), the legacy classes (stored classes that are no longer offered stay until the user removes them), the save rule and the panel DTO `aggregate_selection`, which carries the same rules so the panel applies them to the edited configuration. The sensor and binary sensor platforms discover sources from the registries at runtime (`aggregate_source_candidates`, `binary_aggregate_source_candidates`), then apply the minimum; `aggregate_sources.py` counts the same candidates for the panel (`aggregate_sources` in `get_area_configuration`). An Area never uses its own aggregates or its own presence chain (Area state, BLE monitor, Wasp in a Box) as sources.

## Data flow

```text
Home Assistant registries, entity states, Config Entry options
    -> AdaptiveArea / AdaptiveMetaArea and helper policies
    -> Home Assistant entities, services, diagnostics, repairs
    -> dashboard DTO builders
    -> WebSocket commands
    -> adaptive-areas-panel.js
```

The JavaScript panel is presentation and configuration UI. Python runtime objects remain the source of truth; `dashboard.py` constructs presentation data and `websocket.py` validates and exposes the WebSocket boundary.

## External interfaces

- Config Flow in `config_flow.py`: it creates the one GlobalEntry (`already_configured` if an entry exists). The GlobalEntry has no Options Flow; all settings are edited in the panel. Entries of earlier versions are not supported and not migrated: `async_migrate_entry` accepts only a GlobalEntry at the current version (3.12) and refuses everything else without writing; `async_setup_entry` refuses a non-GlobalEntry with the translated error `unsupported_legacy_entry` (`docs/source/how-to/supported-installation.md`).
- Integration services in `services.py`.
- Diagnostics, repairs, and system health in their respective modules.
- WebSocket commands registered by `websocket.py`, including overview/detail retrieval, runtime status, area/global configuration updates, area CRUD, manual commands (`switch_light_group`, `switch_switch_group`, `apply_climate_profile`, `end_climate_override`; administrators) and subscriptions. `subscribe_updates` pushes area summaries for tracked entities and rebuilds its entity index on the internal dispatcher signal `SIGNAL_AREAS_CHANGED`, which `__init__.py` sends after an entry is set up or unloaded; the client then receives a data-free `{"areas_changed": true}` event. The role (administrator or not) is read for every pushed event, because Home Assistant changes `connection.user` in place when groups change and keeps the connection open. In the panel, each subscription has its own generation: callbacks of a replaced, closed or role-changed subscription process nothing.
- The custom panel is registered by `panel.py` for all users (configuration, controls and diagnostics are restricted to administrators by the WebSocket commands) and serves `frontend/adaptive-areas-panel.js`. Entry setup registers it once. `async_track_panel_entries` (from `async_setup`) follows config entry changes and removes it when no enabled entry is loaded, loading or failed: after removing, disabling or unloading the last one. It waits for the setup lock, so a reload keeps the panel; a failed unload and a failed setup keep it too. The static route and the WebSocket commands stay until a restart.

## Area identity and lifecycle (GlobalEntry)

- One GlobalEntry holds every logical Area in `options[areas]`; global settings live in `options[global_options]`. Area options such as `reload_on_registry_change` are local to the Area.
- An Area's identity is its stable ID (Home Assistant Area ID, floor ID or Meta type). Its Adaptive Areas device carries the identifier `(adaptive_areas, adaptive_area_device_<area_id>)` and owns the Area's generated entities (`helpers/entity_identity.py`, `helpers/area.py`). Name parts of unique IDs are never an identity. A device-less generated entity belongs to no Area.
- Beside the Area configurations, `options[lifecycles]` records which generation of an Area ID is configured; entities tag their restore data with it (`helpers/lifecycle.py`, `base/entities.py`).
- The slug inside generated IDs is read back from the Area's registered entities, presence state entity first, then any other entity with a fixed unique-ID form (`registered_area_slug`); only a new Area derives it from its name, made unique within the entry if needed (`assign_area_slugs`). Renames therefore change no ID. Area and floor IDs share one key space in `options[areas]`, so an Area and a floor with the same ID cannot both be configured (unchanged; the config flow reserves such names).
- Generated entity IDs and unique IDs come from one rule (`generated_ids`). Internal consumers resolve the registered entity ID by unique ID (`resolve_generated_entity_id`), so renamed or suffixed IDs keep working. The light control switch registers itself on its Area while loaded (`area.light_control_switch`) and sends `SIGNAL_LIGHT_CONTROL_CHANGED`; light groups read that object.
- Setup: Areas whose Home Assistant Area or floor is gone are skipped (Repair `missing_area`). Devices of Areas no longer configured are removed with their generated entities only if all of these hold: the entry is the GlobalEntry; every stored Area configuration is a mapping whose `id` equals its key; the device belongs to this entry and carries an Adaptive Areas Area identifier whose ID is not configured; every entity on the device is an Adaptive Areas entity of this entry; `global_options` is present; the device carries exactly one Area identifier and no other config entry.
- The light platform sets up regular Areas before Meta Areas and hands each child's created groups to its Meta Areas, so a Meta Area's ALL group exists on the first setup. The decision uses the stored configuration, never the loaded runtime, so a skipped Area is not cleaned up.
- Area Climate reads the Area's Health sensor through the registry only (no fallback to a default ID). `resolve_generated_entity_id` falls back to the default entity ID only while that ID is free; if another entity holds it, the result is empty and consumers skip it.
- Stored Area configurations are checked structurally before any value is read (`invalid_area_config_ids`); an invalid entry stops the setup. Slugs registered by configured but currently unloaded Areas stay reserved in `assign_area_slugs`.
- Lifecycle order of a GlobalEntry setup: validate stored configuration → build and initialise Areas → assign slugs → platform setup → assign Home Assistant Areas of generated entities → remove orphaned Area devices. The registry cleanup is the last step and runs only after everything before it succeeded. Platforms clean up only entities the Area owns, compared by unique ID.
- Unload reports a failed platform unload as failed and then keeps the runtime. Area deletion updates the options once; the resulting reload performs the registry cleanup.
- Meta Areas of the GlobalEntry do not reload the entry when one of its Areas loads; children are resolved after all Areas exist and sources refresh on entity registration.
- Light group lifecycle (Phase J.3): a light group never restores `manual_override` or `controlling`; both start as "no override, controlling" in every setup generation. Its listeners (`group_state_changed`, `area_state_changed`, `area_presence_activity`, the control switch signal) are callbacks on the event loop. The initial decision (`_apply_initial_decision`) is completed once per instance, only when the native group is available, `area.light_control_switch` is registered and the decision is not `unknown_input`; until then each of these existing events tries again with the current state. No timer, queue or extra listener is involved.
- Presence entities own their pending same-loop evaluation (`_remove_update_callback`) and their clear timer; `_cleanup_timers` cancels both on removal, also in the setup rollback, so no evaluation of an unloaded Area runs later.

## Entity Area resolution

- `helpers/sources.py` is the only Area lookup: `entity_area_id` (own Area, otherwise device Area), `area_registry_entries` (all entities of one Area), `area_entity_ids` (usable entities plus explicit includes). `AdaptiveArea.load_entities`, presence, aggregates, thresholds, Area Climate and the climate source migration build on it. The panel's entity pickers apply the same precedence in JavaScript (without parent-device inheritance).
- Meta Areas aggregate the generated entities of their child Areas and have no registry Area.
- Registry events: the per-Area filters in `base/adaptive.py` decide from the membership before and after a change (area, device, disabled, rename, create, remove) and trigger one debounced entry reload; unload removes every listener. The aggregate managers also refresh on registry events.

## Global entities

The Global Meta-Area is always a runtime Area. Whether it *provides* entities of a kind is decided by `helpers/global_entities.py` (`area_provides`) from `global_options`. Platform setups skip suspended kinds; before platforms are forwarded, `async_reconcile_global_entities` marks the registry entries of suspended kinds `disabled_by=INTEGRATION` (and re-enables only those it disabled), and `cleanup_removed_entries` never deletes them. Dependencies (`GLOBAL_ENTITY_DEPENDENCIES`): light groups and climate need presence. Normal Areas are never affected.

## Automatic control and manual commands

- Light groups (`light.py`): each group decides from presence, states and brightness; lamps shared between Areas are arbitrated per physical lamp (`helpers/light_priority.py`, `helpers/light_ownership.py`).
- Switch groups (`switch/group_control.py`): one controller per Area collects what its groups ask for; one `SwitchGroupCoordinator` per GlobalEntry (`AdaptiveAreasRuntime.switch_coordinator`) judges the requests of all Areas together and derives one target per physical switch, so shared switches have no winner by controller order. The coordinator also holds the command book (in flight, unconfirmed, own contexts), so a command of one Area is never a manual choice in another, and the manual holds, which protect a switch in every Area. A command to a group entity whose context it did not create is a manual choice. A queue of the same loop turn is flushed once; the coordinator is released with the last controller and on unload.
- Climate (`switch/climate_control.py`, `helpers/climate_profile.py`, `helpers/climate_override.py`): the profile of the Area state is sent as climate actions; a climate action with a context Adaptive Areas did not create starts an override, stored in the attributes of the Climate control switch.
- Manual commands from the panel name an Area and a group or profile, never an arbitrary entity, and use the caller's context. A sent call is not a confirmed state.

## Meta-Area light hierarchy

Optional (`global_options.meta_light_hierarchy_enabled`, default off). `helpers/light_hierarchy.py` is the pure arbitration core (levels, wishes, verdict per physical lamp, call plan). `helpers/meta_light_control.py` is one controller per `hass`: it collects claims from Meta Areas (configured states only), arbitrates, calls `light.turn_on/turn_off` once per action and releases claims on unload. `AreaLightGroup._command_targets` / `_released_targets` subtract the lamps a Meta claim holds (`hold_for`); `LampPriority` is unchanged. Calls of normal Areas that are still running withhold the affected lamps from a Meta call; their end (`in_flight_ended`) triggers a fresh evaluation, never a timeout. Claim identity is `(owner, level, action)`. Claims are runtime data. Spec: `specifications/meta-area-light-hierarchy.md` section 14.

## Compatibility boundaries

Entity IDs, unique IDs, Config Entry options, translations, and user automations are compatibility-sensitive. Changes to persisted configuration require an explicit migration path and tests; the config entry version is 3.12 and earlier formats are not migrated. Inputs from Home Assistant may be `None`, `unknown`, or `unavailable` and must remain safely handled.
