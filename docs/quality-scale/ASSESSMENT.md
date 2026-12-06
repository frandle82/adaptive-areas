# Quality Scale assessment

Status of Adaptive Areas against the official Home Assistant Integration Quality Scale.
This is a self-assessment. It is not an official tier and none is claimed.

- Assessed commit: `ba3a355` (main, 1.7.0-rc.19), branch `quality/ha-integration-quality-scale`.
- Rule source: `home-assistant/developers.home-assistant`, `docs/core/integration-quality-scale/` at upstream commit `50b5188989` (2026-10-16); 52 rules from `_includes/tiers.json`.
- Statuses: PASS (proven by code or test), PARTIAL, FAIL, N/A (not technically applicable, reason given), UNVERIFIED (not yet checked against the rule text).
- Phase A state: the first audit pass. Rules marked UNVERIFIED have evidence pointers only; each moves to another status in the phase that changes it.

## Fulfilment per tier

| Tier | PASS | PARTIAL | FAIL | N/A | UNVERIFIED | Total |
|---|---|---|---|---|---|---|
| Bronze | 11 | 3 | 1 | 5 | 0 | 20 |
| Silver | 3 | 1 | 0 | 2 | 4 | 10 |
| Gold | 0 | 6 | 3 | 3 | 9 | 21 |
| Platinum | 0 | 0 | 1 | 2 | 0 | 3 |

**Proven level: none.** Bronze is not yet reached: `runtime-data` fails, and `common-modules`, `entity-unique-id` and `has-entity-name` are only partly met. No Bronze rule is unverified any more. `test-coverage` and `parallel-updates` now pass; Silver still has unverified rules.

## Rule matrix

| Rule | Tier | Status | Evidence | Gap / Action | Priority |
|---|---|---|---|---|---|
| `action-setup` | Bronze | PASS | `async_setup` registers the three actions (`custom_components/adaptive_areas/__init__.py`, `services.py:async_setup_services`); entry unload no longer removes them. Handlers resolve the target Area at call time and raise `ServiceValidationError` with translation keys `area_not_loaded` / `cleaning_tracker_unavailable`. Tests: `tests/test_action_setup.py`, `tests/test_cleaning_tracker.py`. `CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)`: the integration has no YAML setup; the declaration only reports YAML as unsupported. | - | - |
| `appropriate-polling` | Bronze | PASS | No polling: `should_poll` is False (base/entities.py:94, switch/base.py:25); no `SCAN_INTERVAL`, no time-interval updates found by text search. `iot_class` is `calculated`. | - | - |
| `brands` | Bronze | PASS | Checked against the brands repository README (image specification): `custom_components/adaptive_areas/brand/` holds `icon.png` 256x256, `icon@2x.png` 512x512, `dark_icon.png` 256x256 and `dark_icon@2x.png` 512x512; all PNG, square, RGBA, 15-16 KB, tracked in Git. The icon is Adaptive Areas' own artwork and does not use Home Assistant branding. Since HA 2026.3 custom integrations ship their own brand images (brands README, legacy `custom_integrations` folder). | The images are not interlaced (preferred, not required). `logo.png` is optional and absent; the icon is the fallback. | - |
| `common-modules` | Bronze | PARTIAL | The rule names `coordinator.py` and `entity.py`. There is no coordinator: no data is fetched, state is event driven (`appropriate-polling`), and the rule lists no exception. `custom_components/adaptive_areas/entity.py` now exposes `AdaptiveEntity` and `BinaryAdaptiveEntity` under the standard import path; it is a re-export of `base/entities.py`, tested for identity, no second definition and import order (`tests/test_entity_module.py`). | The definition still lives in `base/entities.py`. The rule text does not say whether a re-export satisfies it, so it is not claimed as met. Moving the hierarchy is out of scope and would need its own review. | Niedrig |
| `config-flow-test-coverage` | Bronze | PASS | `config_flow.py` is at 100 % line and 100 % branch coverage (524/524 statements, 190/190 branches; full suite, `coverage run --branch`). Tests: `tests/test_config_flow.py` (setup flows: unique ID asserted in `test_user_flow_creates_empty_global_entry`, duplicate rejected in `test_user_flow_aborts_when_global_entry_exists`, legacy import) and `tests/test_config_flow_paths.py` (options flow: every step shows its form, reports rejected and unexpected input and recovers, Meta/Global Areas, secondary states, climate control, stored legacy values). Adaptive Areas has no discovery, reauth or reconfigure flow. | The rule also names error recovery for flows that talk to a device; none exists here. Some tests patch a validation schema to raise, because Home Assistant validates real input before a step runs. | - |
| `config-flow` | Bronze | PASS | Config flow exists (`config_flow: true`; unique ID asserted in `tests/test_config_flow.py`). Configuration lives in `ConfigEntry.options` (the GlobalEntry stores all Areas there), which fits an integration without connection settings. Every field of every config and options step now has a `data_description` in `strings.json`, `translations/en.json` and `translations/de.json` (38 added; `tests/test_translation_descriptions.py` fails if one is missing). Stored keys, defaults and existing texts are unchanged (checked against `HEAD`). Flow paths are fully covered (`config-flow-test-coverage`). | The `user` step creates the GlobalEntry directly and shows no form; its `name` description is only there for completeness (the unreachable remainder of that step is follow-up F10). Other language files keep falling back to English for the new texts. | - |
| `dependency-transparency` | Bronze | N/A | `manifest.json` `requirements` is empty. No PyPI package is used, so there is no library to publish or verify. | - | - |
| `docs-actions` | Bronze | PASS | `docs/source/how-to/actions.md` documents `mark_cleaned`, `reset` and `set_score`: purpose, every field with required or optional, accepted values (0 to 100 for `score`), the error behaviour (all Areas are validated before any is changed) and a YAML example each plus an automation. `tests/test_documented_actions.py` runs every example through the registered schema and checks the field tables against `services.yaml`. Linked from the index and the navigation. | The manifest `documentation` URL still points to the wiki; moving it is a separate decision (F9). | - |
| `docs-triggers` | Bronze | N/A | The integration provides no device triggers. Revisit if the rule applies to custom triggers. | - | - |
| `docs-conditions` | Bronze | N/A | The integration provides no device conditions. | - | - |
| `docs-high-level-description` | Bronze | PASS | `docs/source/index.md` and `README.md` describe what Adaptive Areas is (a presence-aware layer over Home Assistant Areas, with light, fan, climate and media features) and who it is for. The integration has no external brand, product or service, so there is no website to link; the exemption for integrations that do not integrate with a device or service applies. | - | - |
| `docs-installation-instructions` | Bronze | PASS | `docs/source/how-to/installation.md` gives numbered HACS steps (button and manual repository), manual installation (copy `custom_components/adaptive_areas`, restart) and the setup through the UI (Settings, Devices & Services, Add Integration). There are no prerequisites beyond Home Assistant. | - | - |
| `docs-removal-instructions` | Bronze | PASS | `docs/source/how-to/installation.md`, section "Removing Adaptive Areas": deleting the entry in Home Assistant, what is and is not removed, HACS removal, manual removal, the debug logging line, restart, and the two stored files that remain (`.storage/adaptive_areas.cleaning_tracker.<area_id>`, `.storage/energy_aggregate.<area_id>`) with a safe way to delete them. The statement about remaining files was verified in source: no code removes either store when an entry is removed. | Whether the stores should be removed automatically is a separate product decision (F7, see the energy storage investigation). | - |
| `entity-event-setup` | Bronze | PASS | Audit by syntax tree over all entity modules (32 subscription calls). Every state, dispatcher and bus subscription of an entity is created in `async_added_to_hass` or a helper it calls, and is released through `async_on_remove` or an explicit handle that `async_will_remove_from_hass` or the removal callbacks clear (`presence.py:154-218`, `light.py:794-818`, `wasp_in_a_box.py:125-141`, `ble_tracker.py:64`, `sensor/base.py:136-154`, `binary_sensor/base.py:75`, `switch/__init__.py:330-337`, `fan_control.py:79-95`, `climate_control.py:151-165`). Aggregate managers register on the config entry (`async_on_unload`), not on an entity. Lifecycle tests: `tests/test_setup_rollback.py`, `tests/test_light_lifecycle.py`. | One registration sits in a constructor: `switch/base.py:66` calls `async_on_remove(self._clear_timers)` in `__init__`. It releases a timer, not an event subscription, and works, but does not follow the pattern; follow-up F8. | Niedrig |
| `entity-unique-id` | Bronze | PARTIAL | `AdaptiveEntity` assigns `_attr_unique_id` (`base/entities.py:77`). Guard test `tests/test_entity_identity_guard.py` checks that every registered entity of a Kitchen Area with five features has a unique ID, without duplicates. It reaches only the `binary_sensor` and `switch` platforms. | Light, fan, cover, number, media player and sensor entities are not covered by the guard test. | Extend the guard test to the remaining platforms | Mittel |
| `has-entity-name` | Bronze | PARTIAL | `_attr_has_entity_name = True` in `base/entities.py:29`; guard test `tests/test_entity_identity_guard.py` asserts `has_entity_name` for every registered entity of the `binary_sensor` and `switch` platforms. | Other platforms are not covered by the guard test. | Extend the guard test to the remaining platforms | Mittel |
| `runtime-data` | Bronze | FAIL | No `runtime_data`; state lives in `hass.data[MODULE_DATA]` (__init__.py:654, 729, 810-870). | Architecture review done: see RUNTIME_DATA_ARCHITECTURE_REVIEW.md (recommended: per-entry state to typed `runtime_data` in four small PRs; process-wide FCFS and carry state stays in `hass.data`). Step 1 of 4 done in this PR: typed `AdaptiveAreasRuntime` / `AdaptiveAreasConfigEntry` and read-only accessors in `runtime_data.py` (still backed by `hass.data`). `ConfigEntry.runtime_data` is not set yet, so the rule stays FAIL until step 3. | Hoch |
| `test-before-configure` | Bronze | N/A | No connection to a device or service during configuration. | - | - |
| `test-before-setup` | Bronze | N/A | No connection to a device or service; setup does not depend on an external endpoint. `ConfigEntryNotReady` is not needed. | - | - |
| `unique-config-entry` | Bronze | PASS | `async_set_unique_id` plus `_abort_if_unique_id_configured` in config_flow.py:409-410, 455-456, 484-485, 581-582. | Add a test per path if missing. | Niedrig |
| `action-exceptions` | Silver | PARTIAL | services.py raises `ServiceValidationError` with translations (phase B1); websocket.py:101, 108 raise plain `HomeAssistantError` without translation. | Use `ServiceValidationError`/`HomeAssistantError` with `translation_domain` and `translation_key`. | Mittel |
| `config-entry-unloading` | Silver | UNVERIFIED | `async_unload_entry` exists; lifecycle tests (test_global_entry_lifecycle, test_area_reload, test_light_lifecycle). | Verify listeners, timers and tasks are removed; add tests for unload and re-setup. | Hoch |
| `docs-configuration-parameters` | Silver | UNVERIFIED | docs/source/features. | Check that every option is documented. | Mittel |
| `docs-installation-parameters` | Silver | UNVERIFIED | docs/source. | Check that every setup field is documented. | Mittel |
| `entity-unavailable` | Silver | UNVERIFIED | Needs a review of every entity for `unknown`/`unavailable` handling. | Review per entity class; tests exist for several modules. | Hoch |
| `integration-owner` | Silver | PASS | `manifest.json` `codeowners: ["@frandle82"]`. | - | - |
| `log-when-unavailable` | Silver | N/A | No external device or service whose availability changes. | Justify in VERIFICATION.md. | - |
| `parallel-updates` | Silver | PASS | All eight platform modules (`binary_sensor`, `cover`, `fan`, `light`, `media_player`, `number`, `sensor`, `switch`) set `PARALLEL_UPDATES = 0` with the reason in a comment. No coordinator, no polling, no `update` method; entity actions only change local state or forward through the Home Assistant service layer. 0 is the value Home Assistant's own `group` platforms use. Limiting to 1 would queue unrelated Areas and could deadlock a light group that forwards to another Adaptive Areas entity. Tests: `tests/test_parallel_updates.py`. | The explicit 0 changes nothing today (no sync `update`); it prevents the implicit default of 1 if one is added. | - |
| `reauthentication-flow` | Silver | N/A | No authentication. | - | - |
| `test-coverage` | Silver | PASS | Full suite on `quality/coverage-96`: 1810 tests, 10019 statements, 3468 branches. Lines 97.22 %, branches 92.85 %, combined (statements plus branches) 96.09 %; baseline 92 %. The rule asks for over 95 % without naming the metric; the stricter combined value is used, and lines and branches are reported separately. New tests cover `media_player_control`, binary sensor factories, source discovery, switch platform setup, migration guards, the environment engine decisions, Meta Area secondary state modes, Repairs helpers, aggregate discovery, Wasp in a Box handlers and setup rollback. | Remaining low-coverage modules (`helpers/environment.py`, `light.py`, `binary_sensor/presence.py`, `migration.py`) are listed in VERIFICATION.md, phase C3. | - |
| `devices` | Gold | PARTIAL | `DeviceInfo` in base/entities.py:99; device model for Areas exists. | Verify every entity belongs to the right device and device info is complete. | Mittel |
| `diagnostics` | Gold | PARTIAL | diagnostics.py exists (85 % coverage; missed lines 61-63, 78, 96, 100, 269-271, 296-300, 358-360). | Check redaction, cover error paths, test with incomplete setup. | Hoch |
| `discovery-update-info` | Gold | N/A | No network device is discovered. | - | - |
| `discovery` | Gold | N/A | No discoverable devices (virtual areas). | - | - |
| `docs-data-update` | Gold | UNVERIFIED | docs/source/concepts. | Document how data is refreshed (event-driven). | Mittel |
| `docs-examples` | Gold | UNVERIFIED | docs/source/how-to. | Check for automation examples. | Niedrig |
| `docs-known-limitations` | Gold | UNVERIFIED | docs/DECISIONS.md and feature pages. | Add a user-facing limitations page if missing. | Mittel |
| `docs-supported-devices` | Gold | N/A | No physical devices; supported source entity domains documented in features. | Justify in VERIFICATION.md. | - |
| `docs-supported-functions` | Gold | UNVERIFIED | docs/source/features. | Check completeness. | Niedrig |
| `docs-troubleshooting` | Gold | UNVERIFIED | Not located. | Search docs; add a page if missing. | Mittel |
| `docs-use-cases` | Gold | UNVERIFIED | docs/source/concepts. | Check against the rule. | Niedrig |
| `dynamic-devices` | Gold | UNVERIFIED | Areas are created by users via config entries. | Check whether new Areas appear without reload and are tested. | Mittel |
| `entity-category` | Gold | PARTIAL | `EntityCategory.CONFIG` is used on several switches (for example switch/__init__.py:150, 184). Diagnostic entities not yet reviewed. | Review each entity class. | Mittel |
| `entity-device-class` | Gold | UNVERIFIED | `device_class` appears 261 times in the source. | Review each entity. | Niedrig |
| `entity-disabled-by-default` | Gold | FAIL | No `entity_registry_enabled_default` found. | Review noisy or diagnostic entities; disable by default only where it will not change existing installs (stored registry state is kept). | Niedrig |
| `entity-translations` | Gold | PARTIAL | `translation_key` used with strings.json `entity` (line 386); full coverage not proven. | Add a test comparing registered entities with translation keys. | Mittel |
| `exception-translations` | Gold | FAIL | strings.json has no `exceptions` section. | Add translations for raised exceptions (services, websocket). | Mittel |
| `icon-translations` | Gold | FAIL | No `icons.json`; icons set in code (base/entities.py:74, binary_sensor/presence.py:1053). | Move static icons to `icons.json`. Area-specific icons from the area registry stay dynamic. | Mittel |
| `reconfiguration-flow` | Gold | UNVERIFIED | No `async_step_reconfigure` in config_flow.py. Configuration is done in the options flow and the dashboard. | Decide applicability; do not duplicate the dashboard. | Niedrig |
| `repair-issues` | Gold | PARTIAL | repairs.py creates issues with `translation_key` (repairs.py:148, 679, 693, 748, 763); fix flows exist. | Check that every issue is actionable and has translations; no repairs for transient states. | Mittel |
| `stale-devices` | Gold | PARTIAL | `_remove_orphaned_area_devices` (__init__.py:239) removes devices. | Verify against the rule and test device removal for deleted Areas. | Mittel |
| `async-dependency` | Platinum | N/A | No external library (`requirements` empty). | - | - |
| `inject-websession` | Platinum | N/A | No HTTP client used. | - | - |
| `strict-typing` | Platinum | FAIL | mypy `ignore_errors = true` (pyproject.toml); not listed in `.strict-typing`; no typed `ConfigEntry`; no `py.typed` (not required for core). | Run mypy without `ignore_errors`, record the error count, fix module by module. Depends on runtime-data. | Mittel |

## Main technical risks

1. `runtime-data` migration touches the GlobalEntry lifecycle and `hass.data[MODULE_DATA]` in `__init__.py`; a wrong move breaks reload and legacy migration. Needs its own task and an architecture review before editing.
2. (Resolved in phase B1) `action-setup`: services moved to `async_setup`; `async_unload_services` removed.
3. Coverage above 95 % needs behaviour tests in `config_flow.py` (82 %), `base/adaptive.py` (88 %), `binary_sensor/__init__.py`, `switch/media_player_control.py` (57 %), `diagnostics.py` (85 %), `helpers/sources.py` (82 %).
4. `strict-typing` has an unknown error count because mypy ignores all errors.
5. The beta test job fails at dependency resolution (documented in docs/TESTING.md); no beta compatibility is claimed.

## Not applicable rules

The integration is `calculated`: it connects to no device, network endpoint, account or library. N/A rules: `dependency-transparency`, `test-before-configure`, `test-before-setup`, `log-when-unavailable`, `reauthentication-flow`, `discovery`, `discovery-update-info`, `docs-supported-devices`, `docs-triggers`, `docs-conditions`, `async-dependency`, `inject-websession`. No artificial devices, discovery or authentication are added.

## Remaining work

See IMPLEMENTATION_PLAN.md.
