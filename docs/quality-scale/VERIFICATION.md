# Quality Scale verification log

Evidence for claims in ASSESSMENT.md. Update after each phase.

## Baseline (phase A)

- Git commit: `ba3a355` (1.7.0-rc.19), worktree `adaptive-areas-quality`.
- Home Assistant: 2026.10.4 (stable test harness `pytest-homeassistant-custom-component` 0.13.375), Python 3.14.4.
- Command: `coverage run --branch --source=custom_components/adaptive_areas -m pytest -q tests`, then `coverage report`.
- Result: 1583 passed, 1 warning (SyntaxWarning in tests/test_light_coordination_regression.py:223), 80 s.
- Coverage (statements plus branches): 92 % total (10009 statements, 610 missed, 3474 branches, 336 partial).
- Lowest modules: `switch/media_player_control.py` 57 %, `binary_sensor/__init__.py` 80 %, `threshold.py` 81 %, `config_flow.py` 82 %, `helpers/sources.py` 82 %, `switch/base.py` 83 %, `media_player/area_aware_media_player.py` 83 %, `diagnostics.py` 85 %, `helpers/room_usage.py` 86 %, `base/adaptive.py` 88 %.
- CI on main (rc.19 push): Validate and Lint pass. In the test workflow only the beta job (`ha-beta`) fails, at dependency resolution (`ResolutionImpossible`, homeassistant 2026.12.0b7 against harness 0.13.375; known, see docs/TESTING.md). No beta compatibility is claimed. The stable job result was not inspected separately in this phase.
- Graphify snapshot: `scripts/graphify_snapshot.py --check` reports a match with 208 source files.

## Verified rules

PASS: `parallel-updates` (phase C2, see below), `config-flow-test-coverage` (phase C1, see below), `action-setup` (phase B1, see below), `appropriate-polling`, `unique-config-entry`, `integration-owner`, and from the Bronze verification below `brands`, `docs-high-level-description`, `docs-installation-instructions`, `entity-event-setup`, plus `test-coverage` (phase C3). Not applicable rules and their reasons are in ASSESSMENT.md.

## Open risks

See ASSESSMENT.md, "Main technical risks".

## Phase B1: action-setup

- Change: `async_setup` registers the Cleaning Tracker actions (`mark_cleaned`, `reset`, `set_score`); `async_setup_entry` no longer registers them and `async_unload_entry` no longer removes them. `async_unload_services` was removed. Action names, field schemas and `services.yaml` are unchanged.
- Callers before the change: registered in `async_setup_entry` (via `_async_setup_integration`), removed in `async_unload_entry` when the last entry left; called by `tests/test_cleaning_tracker.py` and the Cleaning Tracker feature only. No light or switch code uses the services.
- Errors: an Area that is unknown, has no Cleaning Tracker, or whose entry is not loaded raises `ServiceValidationError` (`exceptions.area_not_loaded`, `exceptions.cleaning_tracker_unavailable` in `strings.json`, `translations/en.json`, `translations/de.json`) before any tracker is changed. Other translation files do not have the `exceptions` section yet and fall back to English.
- `CONFIG_SCHEMA`: the integration has no YAML configuration. Because `async_setup` now exists, hassfest requires a schema; `cv.config_entry_only_config_schema` is the standard declaration and adds no YAML option.
- New tests: `tests/test_action_setup.py` (8 tests: registration without entries, no loaded entry, unloaded entry, Area without tracker, one Area unloaded while another works, services survive the last unload/reload without new handlers, schemas unchanged, config schema). Changed: `tests/test_cleaning_tracker.py` asserts that the services remain after the last unload.
- Full suite: 1591 passed (baseline 1583). Coverage 92 % (services.py 95 %), unchanged overall.
- Not run locally: hassfest, HACS validation (run in CI); browser harness (no frontend change).
- Graphify: `affected`/`explain` on `async_setup_services` and `async_unload_services` showed only `async_setup_entry` and `async_unload_entry` as callers; confirmed by text search.

## Phase C1: config-flow-test-coverage

- Metric: the rule asks for 100 % coverage of the config flow, including options flows. Measured here with `coverage run --branch`, reported separately.
- `config_flow.py` before: 82 % (79 statements missed, 37 partial branches). After: lines 524/524 (100 %), branches 190/190 (100 %).
- Whole integration after (C1 only): lines 94.70 %, branches 88.81 %, combined 93.18 % (baseline 92 %). `test-coverage` (over 95 %) is still FAIL.
- Tests: 1621 passed (1591 before; 30 new in `tests/test_config_flow_paths.py`).
- Code change: one redundant `if not errors:` in the climate evaluation step was removed. `errors` is always empty at that point, so behaviour is unchanged.
- Limits: schema-failure and crash paths are driven by patching the validation callable, since Home Assistant rejects malformed input before a step runs. Two guard branches (entity vanishes while the flow starts, non-configurable Meta feature names) are exercised with patches as well.

## Phase C2: parallel-updates

- Platform analysis (source and `grep`): none of the eight platforms uses a coordinator, `should_poll`, `SCAN_INTERVAL` or an `update`/`async_update` method; entities are event driven. Actions: `light`, `cover`, `fan` groups forward to member entities through `hass.services.async_call(..., blocking=True)` (`light.py:654`); the `switch` entities toggle local state or enable a feature; `number` and `media_player` act locally or forward the same way.
- Home Assistant sets the default to 1 only for entities with a synchronous `update` (`helpers/entity_platform.py:356-362`); none exists here, so the explicit 0 does not change today's behaviour.
- Why 0, not 1: a limit of 1 serialises all actions of one platform across all Areas, and a nested group (an Adaptive Areas light group containing another) would wait on a semaphore it already holds. Home Assistant's own group platforms use 0 as well (`group/light.py`, `group/cover.py`, `group/fan.py`, `group/switch.py`).
- Tests: `tests/test_parallel_updates.py` (constant per platform; loaded platforms get no semaphore). `tests/test_entity_identity_guard.py` is new evidence for `entity-unique-id` and `has-entity-name` (both stay PARTIAL: only `binary_sensor` and `switch` entities are reached).
- Full suite: 1601 passed (1591 on `main`). Coverage on this branch: lines 93.91 %, branches 87.46 %, combined 92.25 %.

## Phase C3: test-coverage

- Metric: `coverage run --branch --source=custom_components/adaptive_areas`. Reported separately as lines, branches and combined, where combined = (covered statements + covered branches) / (statements + branches). The rule says "over 95 %" without naming a metric; the combined value is the stricter and the one used here.

| | Statements | Branches | Combined |
|---|---|---|---|
| `main` @ f1a39f2 (before) | 94.70 % | 88.81 % | 93.19 % |
| This branch (after) | 97.22 % | 92.85 % | 96.09 % |

- Totals after: 10019 statements, 3468 branches, 527 statements/branches uncovered. Full suite: 1810 passed (1631 before; 179 new tests in 22 test files, no product code changed).
- Covered by new tests: `media_player_control` (service calls and error paths with mocked services), binary sensor factories (`AreaWaspInABox`, BLE, health, aggregate), `helpers/sources` (automatic member activation, numeric state values), switch platform setup (one failing constructor never blocks the others), switch group failed action and trigger normalisation, migration guards (precheck rejections, factory errors, unload failure, removal preconditions), environment engine (invalid room category, idempotent activation, listener refresh, pollutant values, decision context in English and German, cooling, ventilation strategy, air exchange), Meta Area secondary state calculation modes (ANY, ALL, MAJORITY), Repairs helpers, energy aggregate normalisation, aggregate discovery, dashboard helper functions, Wasp in a Box handlers, setup rollback with failing cleanup, entry unload without runtime data and a version downgrade.
- Untested relevant paths that remain (largest first, missing statements plus branches): `helpers/environment.py` (about 60: pollutant discovery of exterior Areas, rolling NO2 windows, manual reference), `light.py` (46: lifecycle carry and handover paths; risky to cover with mocks, so left to scenario tests), `binary_sensor/presence.py` (42), `__init__.py` (35), `base/adaptive.py` (34), `migration.py` (32), `sensor/__init__.py` (about 25: German and English notice texts), `repairs.py`, `area_config.py`.
- Dead code found, not changed here (follow-up): `AdaptiveArea.has_configured_state` unpacks a tuple from `CONFIGURABLE_AREA_STATE_MAP`, but the map values are plain entity-key strings, so any state in the map would raise; no product code calls it.
- Limits: environment decision tests use synthetic assessments, so they prove the decision table and not the sensor discovery feeding it. Event handlers of Wasp in a Box are called directly with fake events, because the end-to-end path needs a full Area setup that existing tests already cover.

## Bronze verification (remaining rules)

Each rule was read in full from the official text (`docs/core/integration-quality-scale/rules/<rule>.md`, upstream commit `50b5188989`) and checked against source, documentation or assets. A file that merely exists was not accepted as proof.

| Rule | Result | What was checked |
|---|---|---|
| `brands` | PASS | Brands repository README (image specification): format, 1:1, 256 and 512 px, no Home Assistant branding. Dimensions read with `file`, the icon looked at. |
| `common-modules` | PARTIAL | The rule names `coordinator.py` and `entity.py`. No coordinator exists (no data fetching). The base entity is `base/entities.py`, not `entity.py`. |
| `config-flow` | PARTIAL | `data_description` counted per step in `strings.json`: 1 of 1 config fields and 37 of 119 options fields lack one. Configuration is stored in `options`, which fits a flow without connection settings. |
| `docs-actions` | PARTIAL (unchanged) | `docs/source/features/environment-monitoring.md` lists the three actions with one sentence each; fields (`area_id`, `score`), required or optional, and an example are not documented. The manifest `documentation` URL points to the wiki. |
| `docs-high-level-description` | PASS | `docs/source/index.md`, `README.md`. No external brand or service exists to link. |
| `docs-installation-instructions` | PASS | `docs/source/how-to/installation.md`: HACS and manual steps, UI setup. |
| `docs-removal-instructions` | FAIL | No removal text in `README.md` or `docs/source`. |
| `entity-event-setup` | PASS | Syntax-tree audit of 32 subscription calls in entity modules; each is created in `async_added_to_hass` (or a helper it calls) and released on removal. One constructor registration noted (`switch/base.py:66`). |

Matrix after the first verification: Bronze PASS 8 / PARTIAL 5 / FAIL 2 / N/A 5 / UNVERIFIED 0. After the Bronze documentation PR: PASS 11 / PARTIAL 3 / FAIL 1 / N/A 5.

Follow-up tasks (state after the Bronze documentation PR):

- F4 `common-modules`: rated PASS in the bronze entity compliance PR (shared module plus standard `entity.py` path; no coordinator pattern exists).
- F5 `config-flow`: done, all 38 descriptions added (English and German).
- F6 `docs-removal-instructions`: done.
- F7 Removal: both area-keyed stores stay after the entry is removed. Investigated in `ENERGY_STORAGE_LIFECYCLE_INVESTIGATION.md` with characterization tests; no fix without a product decision on data retention.
- F8 `entity-event-setup`: done. The timer cleanup of `ResettableSwitchBase` is registered in `async_added_to_hass`, and the pending timer reference is cleared after cancelling.
- F9 `docs-actions`: done. The manifest `documentation` URL pointed to the repository wiki, which is empty (GitHub answers with the repository page). It now points to `docs/source/index.md` on `main`; `tests/test_manifest_documentation.py` checks that the target exists.
- F10 Dead code: removed `AdaptiveArea.has_configured_state` (no caller outside its own test) and the unreachable tail of `ConfigFlow.async_step_user` (about 150 lines after the `return`, including the `ma_data` loop). New F11: `ConfigFlow._async_import_legacy_entry` has no caller left and `_legacy_import_choices` is only called by tests; both were left in place on purpose (out of this PR's scope).

## Runtime Data PR 1: typed accessors

Step 1 of the four-step plan in RUNTIME_DATA_ARCHITECTURE_REVIEW.md. `runtime-data` stays FAIL: `ConfigEntry.runtime_data` is not set, and no runtime object moves.

- Definitions (`runtime_data.py`): `AdaptiveAreasRuntime` (`areas`, `tracked_listeners`, `legacy_area`) and `type AdaptiveAreasConfigEntry = ConfigEntry[AdaptiveAreasRuntime]`. The module imports only Home Assistant and `const`, because `base/adaptive.py` imports `repairs.py`; an accessor in `helpers/area.py` created an import cycle. `helpers/area.py` re-exports the accessors, so existing imports keep working.
- Accessors: `get_runtime`, `get_legacy_area`, `require_legacy_area`, `get_runtime_area`, `get_runtime_areas_for_entry`, `iter_runtime_areas`, `iter_legacy_areas`. The last two replaced the old bodies of `iter_runtime_areas` and `get_runtime_areas_for_entry`, with the same result.
- API behaviour: reading never creates, registers or removes anything (`MODULE_DATA` is not created when absent). `get_runtime` returns a snapshot (copied dict and list); changing it does not change the stored runtime. No filter on the config entry state, so `SETUP_IN_PROGRESS` and `FAILED_UNLOAD` entries stay visible, as before. A runtime that is still being built (Areas known, no listeners yet) reads as `tracked_listeners == []`. `require_legacy_area` raises `KeyError(entry_id)` for an entry without a loaded legacy Area, as the direct lookup did. The iterator tolerates an entry removed during iteration.
- Readers routed through the accessors: `repairs.py` (`_runtime_area`), `config_flow.py` options flow start (`async_step_init`) and the exterior-sensor scan. `OptionsFlowHandler.data` was only written there and never read, so it was removed.
- Not changed: setup, rollback and unload in `__init__.py` still write `hass.data[MODULE_DATA]`; process-wide FCFS, carry, logbook and panel state stays in `hass.data`; the dead block in `config_flow.py` (`ma_data` loop in the user step) is left for its own commit (risk R8).
- Tests: `tests/test_runtime_accessors.py` (13 tests: missing entry, uninitialised, setup in progress, container, legacy, container wins over legacy, several entries, failed unload, snapshot and no side effect, removal during iteration, a loaded legacy entry and a loaded GlobalEntry including unload). The full suite is otherwise unchanged.
- Graphify: `explain` on `get_runtime_areas_for_entry` (73 connections) and `affected --depth 3` on `iter_runtime_areas` list `refresh_meta_area_sources`, `AdaptiveMetaArea` loading, `presence._meta_children`, environment outdoor lookups, `meta_summary`, `light._meta_member_lights`, `media_player`, `services._trackers_for_call`, `system_health`, `dashboard._areas`. Their results are unchanged; the full suite confirms it.

## Runtime Data PR 2: test helpers

Step 2 of the plan in RUNTIME_DATA_ARCHITECTURE_REVIEW.md. Only tests and documentation change; production code, setup, unload, rollback, FCFS and reload carry are untouched. `runtime-data` stays FAIL.

- Before: 92 lines in 27 test files mentioned `MODULE_DATA` (not counting imports), 16 of them in `tests/test_runtime_accessors.py`. The rest were reads of a legacy Area, iterations over all runtimes, writes of a fake runtime (`test_environment.py`, `test_area_reload.py`, `test_integration_init_edges.py`) and absence checks after unload.
- Helpers (`tests/runtime_helpers.py`): `runtime_area`, `runtime_areas`, `areas_by_id`, `runtime_area_by_id`, `has_runtime`, `install_runtime` (legacy Area, container Areas, `in_progress` early map), `clear_runtimes`, `mark_failed_unload`. Readers create nothing; writers are the only test code that knows the layout.
- Converted: every direct access outside the two exceptions below (`grep MODULE_DATA tests` finds only those two files and the helpers).
- Kept direct on purpose: `tests/test_runtime_accessors.py` and `tests/test_runtime_helpers.py`, which check the accessors and helpers against the storage layout.
- Tests: `tests/test_runtime_helpers.py` (6 tests: missing runtime without side effects, legacy round trip with identity, container and several entries, in-progress map, failed unload, deterministic install and clear). Suite 1835 passed; coverage unchanged or higher (combined 96.1 %).

## Bronze documentation PR

- `docs-removal-instructions` PASS: removal section in `installation.md`, facts checked in source (no store removal on entry removal).
- `docs-actions` PASS: `docs/source/how-to/actions.md`; examples and field tables are tested against the registered schemas and `services.yaml`.
- `config-flow` PASS: 38 `data_description` entries added to `strings.json`, `en.json` and `de.json` (text insertion in `strings.json` to keep the diff small); comparison with `HEAD` shows no other change in the three files. `tests/test_translation_descriptions.py` guards completeness and English/German parity.
- `common-modules` stays PARTIAL: `entity.py` re-export added, definition location unchanged.
- Counts after: Bronze PASS 11, PARTIAL 3 (`common-modules`, `entity-unique-id`, `has-entity-name`), FAIL 1 (`runtime-data`), N/A 5. No Bronze status is claimed.

## Bronze entity compliance PR

- `entity-unique-id` PASS, `has-entity-name` PASS, `common-modules` PASS (stated reading of the rule). Bronze now has PASS 13, FAIL 1 (`runtime-data`), N/A 5.
- `tests/test_entity_compliance.py` (parametrised over every entity class found by importing the package): `has_entity_name is True` and not overridden; the constructor reaches `AdaptiveEntity`; `_attr_unique_id` is assigned only in `base/entities.py`. Live: unique and entity IDs are unique across Areas and Meta Areas, every entity has an Area device and `has_entity_name`, and IDs are unchanged after a reload of every entry and after renaming a Home Assistant Area. A second live setup covers cover, media player, sensor and switch entities.
- Result: no entity metadata needed correcting; the rules already held, and the tests now prove it. No unique ID format changed.
- `switch/base.py`: `ResettableSwitchBase` registered `async_on_remove(self._clear_timers)` in `__init__`. Moved to `async_added_to_hass`; `_clear_timers` also clears the stored cancel handle. The Switch control logic is unchanged (`tests/test_switch_presence_hold_lifecycle.py`; the constructor test fails on the old code).
- Manifest `documentation`: see F9.
- Dead code: see F10 and F11.
- Graphify: `affected` on `SwitchBase` lists the five switch subclasses (climate, fan, media player, light control, switch group control) and `ResettableSwitchBase`; only `ResettableSwitchBase` changed. `has_configured_state` and `_async_import_legacy_entry` are not resolved as unique nodes by the CLI, so text search was used: no production caller.

## Runtime Data PR 3: backend switch

- `ConfigEntry.runtime_data` (`AdaptiveAreasRuntime`) replaces `hass.data[MODULE_DATA][entry_id]`. Only `async_setup_entry` assigns it, at the point where the early Area map was written; the same object is extended (listeners appended, `legacy_area` set), never replaced. `grep MODULE_DATA custom_components tests` finds nothing; the constants `MODULE_DATA`, `DATA_AREAS`, `DATA_AREA_OBJECT`, `DATA_TRACKED_LISTENERS` are removed.
- Accessors keep their signatures. `iter_runtime_areas` and `iter_legacy_areas` walk `hass.config_entries.async_entries(DOMAIN)` without a state filter (`SETUP_IN_PROGRESS` and `FAILED_UNLOAD` stay visible).
- Setup: one `try/except BaseException` from the early assignment to the last step; `_async_rollback_setup` acts on the live runtime (platforms only if a forward was attempted, room usage only then too because its unload saves the store, Areas incl. the one whose `initialize` failed, every listener once, runtime cleared last, `SIGNAL_AREAS_CHANGED` after). The cleanup of one step never stops the next; the original error is re-raised with a note per failed step. Matrix P0 to P8 of the design: P0 nothing acquired; P1 to P4 tested by injection (`test_runtime_data_lifecycle.py`); P5 and P6 existing rollback tests plus new; P7 now rolled back too (documented exception: orphan Area devices were already removed).
- Unload: runtime cleared before the signal; failed platform unload keeps it; second unload is refused by Home Assistant (`OperationNotAllowed`) and never reaches the integration.
- Order: `get_child_areas()` sorts by (Area id, entry id). Options flow: no runtime shows the read-only step `not_loaded` and aborts with `entry_not_loaded`; saving re-checks that the cached Area is still the runtime's Area. New keys only: `options.abort.entry_not_loaded`, `options.step.not_loaded` (strings, en, de).
- Not touched: `light.py`, `helpers/light_priority.py`, `binary_sensor/presence.py` (FCFS, reload carry, occupancy carry), storage, unique IDs. Graphify `affected --depth 3` on `iter_runtime_areas`: the production dependents are identical before and after.
- Tests: 2090 passed, 1 skipped. Coverage (full suite, `coverage run --branch`): 97.35 % statements, 93.07 % branches, 96.25 % combined (previous 96.1 %). `config_flow.py` stays at 100 %.
- Tests T1-T35 of the design: written against real Home Assistant where possible. Covered in `tests/test_runtime_data_lifecycle.py`: T1-T10, T15-T18, T20-T26, T28-T35 (T9 and T25 with Meta Areas). Covered by existing, unchanged suites that now run on the new backend: T14 (FCFS, shared lamps, manual override: `test_light_*`, `test_setup_rollback.py`), T11 (migration: `test_migration.py`, `test_migration_*_e2e.py`), T13 (`area_not_loaded` for services: `test_action_setup.py`). T12 (registry change during setup) has no dedicated test: the registry listeners are registered only after initialisation and removed in the rollback; this stays an open gap, see below.
- Architecture review (agent `architecture-reviewer`): design met; one low defect (cancellation inside the rollback skipped later steps) fixed, the removal of a `FAILED_UNLOAD` entry (L2) is fixed in `async_remove_entry`, see section 13 of the design. Registry changes during setup (T12), the partial platform forward and the unchanged registries after a failed setup are covered by `tests/test_runtime_registry_during_setup.py`; the shared-lamp ALL group path by `tests/test_light_all_group_fcfs.py` (seven scenarios behave as on `main`, one shows the rollback of registered light groups after a failed setup, which `main` leaves behind). Frontend harness 553/553 and cold start 41/41 passed locally.
- Known gaps: Home Assistant 2026.8 was not run (the `hasattr`-guarded delete is HA's own); a Repair evaluation task that has already started is not tracked (pinned only to not raise); `assign_area_slugs` writes nothing before the early assignment was not verified separately.

## Strict typing step 1: enforced modules

- mypy is enforced for the package `__init__` (entry points, rollback), `runtime_data`, `light`, `switch`, `fan`, `cover`, `media_player`, `sensor`, `binary_sensor` and `number` (`[[tool.mypy.overrides]]` in `pyproject.toml`; every other module of the integration keeps `ignore_errors = true`). An error injected into `runtime_data.py` makes `mypy` fail (checked).
- `tox -e typing` (clean environment, only `homeassistant` and `mypy`): no issues in 61 source files. CI job `Type checks (mypy)` runs it when product code or its configuration changes (`scripts/ci_changes.py`, tests in `tests/test_ci_changes.py`).
- Type fixes without behaviour change: list element types (`list[Entity]`), `Event[Any]` handlers, `_attr_is_on: bool | None` (as in `BinarySensorEntity`), explicit parameter instead of an optional field in `_continued_decision`, `isinstance` narrowing for Meta Areas (Meta Areas are always `AdaptiveMetaArea` objects, `helpers/area.py`), a dict guard for `missing_configured_area_ids`. One test injected a Meta Area as a plain `AdaptiveArea` and now patches the class name instead.
- Not claimed: `strict-typing` stays FAIL (113 errors in 21 other modules). Practical acceptance on Home Assistant OS is prepared in [../RUNTIME_DATA_HAOS_ACCEPTANCE.md](../RUNTIME_DATA_HAOS_ACCEPTANCE.md) and **not executed**.

## Strict typing step 2: whole integration

- Baseline of the package without `ignore_errors`: 113 errors in 21 modules (after step 1); `check_untyped_defs = true` made 14 more visible (127), mostly in `config_flow.py`. 45 errors (websocket schemas, `vol.Required` markers) came from one cause: Home Assistant 2026.10 installs `probatio` as `voluptuous` at runtime and its typed API expects probatio markers, while mypy read the voluptuous stubs. The only exception in `pyproject.toml` is `follow_imports = "skip"` for `voluptuous`; it makes `vol.*` untyped and hides no error of our own modules.
- All remaining errors (82) were fixed: explicit collection and dict types, `Event[EventStateChangedData]` and `Event[Any]` handlers, narrowing before use (`is None` checks that restate what the guard functions already check), renamed shadowing variables, `Mapping[str, Any]` for persisted data instead of `object`, `_registry_changes` for registry events (missing `changes` is an empty mapping), `_unseen` instead of `not seen.add(...)`, direct `async_log_functional` calls instead of `**values`, `climate_control_switch: Any` declared on `AdaptiveArea` without a value (the attribute is created and deleted by the switch). One `# type: ignore[assignment]` remains in `switch/base.py` (Home Assistant declares `ToggleEntity._attr_state` as `None`); `warn_unused_ignores` is on.
- Result: `mypy custom_components/adaptive_areas` and `tox -e typing`: no issues in 61 source files. 2137 tests passed, coverage 96 %, frontend harness 553/553, cold start 41/41.
- Superseded by step 3: `mypy --strict` reported 520 errors in 46 modules at this point.

## Strict typing step 3: `mypy --strict`

- Baseline `mypy --strict custom_components/adaptive_areas` (mypy 2.4.1, Python 3.14, Home Assistant 2026.10.4): 520 errors in 46 of 61 files: `no-untyped-def` 214, `no-untyped-call` 132, `attr-defined` 99, `type-arg` 57, `no-any-return` 17, `comparison-overlap` 1. Largest: `config_flow.py` 126, `light.py` 91, `websocket.py` 66, `base/adaptive.py` 33, `switch/__init__.py` 26.
- All fixed: complete parameter and return annotations (`ConfigFlowResult`, `ActiveConnection`, `Event[Any]`, `Collection[str]` for the area state tuples), parametrised generics, `from homeassistant.components.X.const import DOMAIN` where the package does not re-export it, `__all__` for the names `helpers/area.py` re-exports, `Callable[[...], Awaitable[...]]` for injected callbacks, local `bool(...)`/typed variables for values read from untyped configuration.
- `pyproject.toml` now sets `strict = true`. Exceptions: `follow_imports = "skip"` for `voluptuous` (see above), `# type: ignore[assignment]` (`switch/base.py`, `ToggleEntity._attr_state`) and `# type: ignore[override]` (`AreaAwareMediaPlayer.state` holds the restored state text, not the enum). `warn_unused_ignores` is part of `strict`.
- Result: `tox -e typing` equivalent: no issues in 61 files; 2137 tests passed, 1 skipped, coverage 97 %, frontend 553/553, cold start 41/41. A function without annotations added to `helpers/climate_profile.py` made mypy fail (checked, then reverted).
- Rule text (`strict-typing`, Platinum): the integration must be fully typed and listed in core's `.strict-typing`; there are no exceptions to the rule. The listing cannot be done for a custom integration, so the rule stays PARTIAL, not PASS. The library part (`py.typed`) is not applicable: the manifest has no requirements.
- Risks of the typing change, checked in source and by `tests/test_typing_runtime_contracts.py` (7 tests):
  - `origin_event`: Home Assistant's `Event.__init__` sets `context.origin_event` when it is unset, and the light group handler only receives real events from `async_track_state_change_event`. The `assert` therefore never fires on a supported path (automatic, user, bare-context and context-less state writes are covered); a `None` used to raise `AttributeError`.
  - `brightness_tracker`: only declared on `AdaptiveArea`; `area_brightness` is the sole reader and writer (`getattr(..., None)`). A fresh Area has none, a failed setup drops the Areas, a reload builds new Areas with a new tracker. `BrightnessTracker` is now imported at runtime in `base/adaptive.py` (no cycle) so that the annotation can be read.
  - Meta Area detection: the class is chosen by id (`helpers/area.py`), `is_meta()` reads the stored `type`. The two agree for every Area built from a GlobalEntry or legacy entries (tested). Both replaced call sites keep the original predicate (`area.is_meta() and isinstance(...)`), so an Area whose class and stored type disagree behaves as before; the architecture review suggested plain `isinstance` in `__init__.py`, which would change that case and was not taken.
- HAOS acceptance is **not executed**.

## Minimum Home Assistant release (2026.8.0)

- Finding: the strict typing PRs (#46, #47) imported `DOMAIN` and device classes from `.const` modules that Home Assistant 2026.8.0 does not have or does not fill: `binary_sensor.const` (no module), `fan.const` and `remote.const` (`DOMAIN` missing), `switch.const` (`SwitchDeviceClass` missing), and `ChildDeviceEntry` of `helpers.device_registry` (missing). On 2026.8.0 the integration could not be imported. Passing CI had only used 2026.10.4.
- Fix: import those names from the component packages again (valid on both releases), `ChildDeviceEntry` only under `TYPE_CHECKING`, and a narrow mypy exception (`implicit_reexport` for those four component modules). No behaviour change.
- Evidence: `scripts/check_ha_imports.py` reports 6 unresolved imports for the previous code on 2026.8.0 and none for the fixed code on 2026.8.0 and 2026.10.4. `tox -e ha-min` (2026.8.0, Python 3.14): 2147 passed, 2 skipped. Other APIs checked on both releases: `ConfigEntry.runtime_data`, `ConfigEntryState.FAILED_UNLOAD`, `AddConfigEntryEntitiesCallback`, `Context.origin_event`, platform forward and unload, `OptionsFlow.config_entry`, WebSocket decorators, `http.server.StaticPathConfig`.
- Not claimed: HAOS acceptance (not executed), beta compatibility.
