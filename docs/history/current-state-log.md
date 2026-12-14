# Current state log (historical)

> **Historical log. Not current instructions.** Copied on 2026-12-14 from `docs/CURRENT_STATE.md` as it was at
> `main` `a46747c`. Entries describe the state at their own date: branches, pre-releases, freezes,
> open points and next steps named here may be long finished or replaced. Current facts are in
> [CURRENT_STATE.md](../CURRENT_STATE.md).

## Release process (work package F, 2026-12-14, branch merged with PR #88)

- Stable releases only; manual `verify` / `draft` / `publish`; Release Drafter removed. Guide: [RELEASING.md](../RELEASING.md).
- Open: the environment `release` with a required reviewer does not exist yet, so `publish` fails. No real release run has used the new workflow.

## Manual climate control (work package E, 2026-12-13, merged with PR #87, `main` 676bd3c)

- Room details → Climate control; manual override until a real occupied/clear change, kept over reload and restart (switch attributes). Recognised from climate actions only, not from changes at the device. Turning the automation on evaluates at once. Tests: `tests/test_climate_manual_override.py`, browser checks CL1–CL15. Not verified on a real installation.
- Merged before it: A (brightness sensor after restart, PR #78), D (climate after restart, PR #79), B (manual light groups, PR #82), #83 (device light groups, PR #84), C1 (switch group decision, PR #85), C2 (manual switch groups, PR #86, `main` df5b08a).

## Manual switch group control (work package C2, 2026-12-13, merged with PR #86, `main` df5b08a)

- Room details → Switch groups; `adaptive_areas/switch_switch_group` (administrators). Manual choices are recognised by context; a failed command holds only what it may have switched. Tests: `tests/test_switch_group_control.py`, browser checks SW1–SW13. Not verified on a real installation.

## Switch group decision (issue #81, 2026-12-13, merged with PR #85, `main` 23dc736, issue closed)

- `switch/group_control.py`: one controller per Area decides for all switch groups and derives one target per physical switch. Order: manual choice, active main action, opposite actions with off winning. Tests with delayed reports: `tests/test_switch_group_timing.py`.
- Two contradicting active main actions leave the shared switch untouched (traced). Not verified on a real installation.

## Global entities (Phase 20, 2026-12-10, merged with PR #74)

- `global_options` has two optional keys: `global_entities_enabled` (default true) and `global_entities` (list of kinds, default all). The panel shows them in the global settings (card "Global entities"). Entry version unchanged (3.12).
- Kinds: presence, aggregates, health, light groups, climate, cover groups, media player groups, area-aware media player. Dependencies: light groups and climate need presence.
- Suspension: entities are disabled by the integration, never deleted; re-enabling restores the same IDs. Known caveats: suspended entities show as "disabled by integration"; with presence suspended the Global Meta-Area's `states` stay empty; a save reloads the whole entry. No test builds a real global light group, climate switch or cover group; that gating is covered by unit and dependency tests only.

## Meta-Area light hierarchy (Phase 21, 2026-12-10, merged with PR #75)

- Optional global switch `global_options.meta_light_hierarchy_enabled` (default off, no migration, entry version 3.12). Off: the former first come, first served rule is unchanged (no Meta controller is registered).
- On: Global > Floor > Interior/Exterior > Area, arbitrated per physical lamp (`helpers/light_hierarchy.py`, `helpers/meta_light_control.py`). A Meta Area claims only for states the user configured (`meta_light_on_states` / `meta_light_off_states`); presence alone never claims. Manual ON/OFF still wins. Unresolved groups are treated conservatively. Details: [specifications/meta-area-light-hierarchy.md](../specifications/meta-area-light-hierarchy.md).
- Trace group `hierarchy` with stable reason codes (translated EN/DE). Panel: switch card in the global settings, rule block for Meta Areas in the light group configuration.
- Phase 21a: blocked service calls of normal Areas withhold only the affected lamps until the call ends (no timer); claim hand-over (owner, level or action) starts a new lifecycle and is traced (`claim_transferred`, `call_in_flight`); failed calls are tried once per claim and once per lamp for a failed list. Tests: `tests/test_meta_light_race.py`.
- Gaps: not verified on a real installation; no live claim view beyond the decision trace; dimming/colour are not part of a claim.

## Supported installation base (Phase 16, 2026-12-10, merged with PR #72)

- One installation shape: the GlobalEntry (config entry version 3.12), created by the config flow and edited in the panel. Entries of earlier versions are not migrated: separate single-Area entries (2.x), a GlobalEntry below 3.12 and the Magic Areas import are gone. `async_migrate_entry` accepts only a GlobalEntry at 3.12 and refuses everything else without writing; `async_setup_entry` refuses a non-GlobalEntry with `unsupported_legacy_entry`. A refused entry is left unchanged: nothing is converted, and no registry entry or `.storage` file is deleted. Description for users: [source/how-to/supported-installation.md](../source/how-to/supported-installation.md). Tests: `tests/test_legacy_entry_rejection.py`, `tests/test_global_entry_configuration_access.py`, `tests/test_runtime_accessors.py`.
- Removed: `migration.py` (checkpoints, entry takeover, registry transfers, resume and rollback, the Repair `single_global_entry_migration`), the per-Area options flow and its schemas and translations, the `legacy_area` runtime path, the one-time migrations of light groups, aggregation selection, room usage, pollutants and cleaning threshold units, and about 240 tests of these paths. `global_entry.py` keeps the one still-needed part (`is_global_entry`, `get_global_entries`). The Cleaning Tracker action now finds "area not loaded" through the GlobalEntry (it matched single-Area entries before).
- Kept on purpose: energy baselines and data-loss protection, source identity through the entity registry, lifecycle adoption (`_async_adopt_lifecycles`), orphan cleanup of Area devices, `helpers/light_groups.migrate_light_group_feature_config` (normalises stored light group keys at runtime), stored legacy aggregate classes, retained features and entity ID reuse protection.
- Diagnostics: the native diagnostics of a GlobalEntry return the container summary only (`container`, `areas`, `repairs`). Presence evaluation and Decision Trace existed in the native diagnostics of single-Area entries only and are gone with them. The WebSocket command `adaptive_areas/get_decision_trace` and the Decision display of the control center are unchanged. Native GlobalEntry support for presence evaluation and Decision Trace is a separate development task (not started).
- Reload semantics (unchanged, now covered by tests): a registry change of any Area reloads the whole GlobalEntry once; there is no per-Area reload.
- Test installations: before updating one, check its real entry version (`core.config_entries`, read only). A GlobalEntry below 3.12 or any single-Area entry will not load. No test installation was changed.

## Control center in the panel (2026-12-09, merged with PR #71)

- Main tabs Overview, Room details, Configuration (`adaptive-areas-panel.js`, texts under `rd.*`). Room details is read-only: function rows separate configured, runtime status, trigger, condition, configured reaction and last traced decision. Decisions come only from `get_decision_trace`; "executed" means a service call was sent, not that the device reacted. No backend DTO or websocket command was added.
- Layout (Phase 15a): collapsed function cards show name, status, at most three conditions and the last traced decision; details open on request. Decisions are a compact event log with details on request. Area cards follow their content. Colours for muted text, links and errors come from theme variables (`--aa-muted`, `--aa-link`, `--aa-error`, derived with `color-mix`). The harness checks light and dark simulated Home Assistant themes at 195 to 1280 px in English and German (overlap, clipping, horizontal scroll, WCAG AA contrast, focus rings, invisible buttons). It is a simulation, not a test in a real Home Assistant instance or with third-party themes.
- Known limits: runtime status exists only for light and climate (from the automation switches); conditions of other functions show "Unknown"; no browser back/forward (the panel has no routing). Harness checks only (`tests/frontend/run.mjs`); not verified on HAOS.

## Storage generations and config entry 3.12 (2026-12-08, merged with PR #60, #61 and #62)

- An added Area stores cleaning and energy data under keys with its lifecycle id; existing and transferred Areas keep their keys. The GlobalEntry moves to 3.12 (legacy entries stayed on 2.12 then; they are not supported any more, see above). Tests: `tests/test_area_data_generations.py`, `tests/test_energy_generation_statistics.py` (recorder), `tests/test_legacy_entry_rejection.py`.
- Lost or unproven energy data keeps the sensor unavailable and raises a repair; a new count needs confirmation (`helpers/energy_data.py`, `repairs.py`, `tests/test_energy_data_loss.py`). Not tested on HAOS.
- The energy statistic of a reused entity ID is one series across generations; `last_reset` and a total from 0 keep its sum free of drops and jumps.
- Not implemented: permanent deletion, its dialog and the verified copies. Not verified on HAOS; no downgrade was performed on a running installation.

## Presence `unknown` without a usable source (2026-12-07, merged with PR #60)

- The published state of the presence sensors follows the panel: `on`, `off` (measured absence) or `unknown`. `area.states`, which drives the built-in control, is unchanged. Tests: `tests/test_presence_unknown_state.py`. Not verified on HAOS.

## Meta Area management (2026-12-07, merged with PR #54)

- Every Area of the GlobalEntry has a lifecycle identity (`helpers/lifecycle.py`); an explicitly added Area restores no entity state of a predecessor (`tests/test_area_lifecycle.py`). Cleaning and energy data: see the storage generations below. Not verified on HAOS.
## Presence `unknown` without a usable source (2026-12-07, merged with PR #60)

- The published state of the presence sensors follows the panel: `on`, `off` (measured absence) or `unknown`. `area.states`, which drives the built-in control, is unchanged. Tests: `tests/test_presence_unknown_state.py`. Not verified on HAOS.
## Clear timeout over reload (2026-12-07, merged with PR #59)

- A started clear timeout has one deadline. The stored `clear_at` is used after a reload or restart, capped at the timeout configured now; only a source whose activity ends moves it. No new stored data. Tests: `tests/test_clear_timeout_reload.py`. Not verified on HAOS.

## Meta Area management (2026-12-07, merged with PR #54)

- The panel is removed when the last config entry is removed, disabled or unloaded (`panel.py`, `tests/test_panel_lifecycle.py`). Not verified on HAOS.
- The panel adds and removes Meta Areas in the GlobalEntry (admin command `adaptive_areas/create_meta_area`); stored format unchanged, no migration. Tests: `tests/test_meta_area_management.py`. Not verified on HAOS.
- Empty Meta Areas are refused at creation only. A Meta Area that loses its members later stays configured and shows "no members". Its presence sensor is `unknown` at once: no restored occupancy and no clear timeout (`MetaAreaStateBinarySensor`, `tests/test_meta_area_empty.py`). With legacy per-Area entries a Meta Area is also unknown until its member entries are loaded.
- Regular Areas whose ID equals a floor or Meta type ID are recognised by their stored type (pull request #56, merged). Such an ID is not offered as a Meta Area.

## Switch group configuration (2026-12-05, PR #22, part of `1.7.0-rc.19`)

- Implemented: setup and options flow keep stored switch groups; editor in the panel and the options flow on the existing keys; partial saves keep what they do not send; disabling parks the settings in both; excluded switches are marked in the panel; former group objects no longer react after a reload; the panel picker inherits the Area of a parent device. Tests: `tests/test_switch_group_configuration.py`, SW1 to SW17 in `tests/frontend/run.mjs`.
- Already deleted switch groups cannot be restored.
- Implemented (not released): switch group editor in the panel (Sleep and Tasks) and the optional opposite action (`*_switches_inverse_action`, default on). Tests: `tests/test_switch_group_inverse_action.py`, SG1 to SG19 in `tests/frontend/run.mjs`.
  - Open verification (not done in a real Home Assistant, PR #69): the editor in real light and dark themes; keyboard focus rings; screenshots exist only locally (harness without Home Assistant theme variables, not attached to the PR). The new options flow labels of the opposite action exist in English and German only; other languages fall back to English. The combined group keeps the conservative rule (acts at clear only if every category group has the opposite action on), see `docs/DECISIONS.md`.
- Not verified in a running Home Assistant. That a cleared selector is sent as an empty list was checked in the frontend source only.
- The options flow selector shows a stored excluded switch without a mark. Light group pickers are unchanged.

## Effective entity Area and light group selection (2026-12-05, PR #19 and PR #20, part of `1.7.0-rc.19`)

- Implemented: one effective Area rule for all discovered domains; light group pickers offer lamps of every area; explicit selections are authoritative; corrected registry event handling; setup no longer fails on a refused Area assignment; versioned code-only Graphify snapshot. Rules: `DECISIONS.md`.
- Open: no practical test on Home Assistant OS; prepared in [RC19_PRACTICAL_TEST_PLAN.md](../RC19_PRACTICAL_TEST_PLAN.md) and [AREA_ASSIGNMENT_PRACTICAL_TEST_PLAN.md](../AREA_ASSIGNMENT_PRACTICAL_TEST_PLAN.md).
- Known limits: when the last fan or cover leaves an Area, the empty group entity stays registered (unavailable); with `reload_on_registry_change` off, groups keep their members until a reload.

## Shared lamps (2026-12-05, PR #18, released in `1.7.0-rc.18`)

- Implemented: shared lamps are saved and controlled first come, first served; excluded lamp checks in options flow, dashboard and creation. Rules: [source/features/light-groups.md](../source/features/light-groups.md).
- Start and release (2026-12-05): only acquired needs hold a lamp; a configured or never active group holds nothing. A withheld OFF is made up once when the last claim ends.
- Open: no practical test on Home Assistant OS; deCONZ and Hue bridge v1 groups are switched unless their gateway gives a concrete occasion (overlaps between them stay invisible), other unknown groups are left alone while they could bypass a rule, groups nothing marks (MQTT without `group`) get no priority; priority is not stored; a lamp can go off and on again at a start when an occupied Area decides late; a reload keeps manual overrides and waiting offs and switches nothing by itself; removing a claim switches automatically lit lamps off; the start of an occupation is kept across a reload only.
- Review fixes (2026-12-05): command identity for overlapping commands, OFF after a still running ON, handover after a failed ON, late own device reports, rename of a group entity, only on/off is a manual intervention. Tests: `tests/test_light_command_lifecycle.py`.
- Known limits: switching single lamps of a group that stays on does not reliably set an override; a device button pressed in the commanded direction before the device answered counts as the answer; template or derived lights may report as foreign.
- Known flaky test (not caused by this change): `test_meta_area_sums_member_energy_in_kwh` fails often under `pytest -n 6` when it is the first test of a worker; the serial run used by CI passes.

## Agent architecture (2026-12-04)

- Project skills are versioned in `.claude/skills/` (`home-assistant`, `dashboard`, `quality-assurance`) with the command `.claude/commands/prepare-release.md`. The former local agent tooling and knowledge base are retired.
- Graphify uses the separate general `graphify` skill; this repository adds only project rules in `CLAUDE.md` and the shared fallback in `AGENTS.md`. Functional code work verifies freshness and dependencies before editing and incrementally updates and checks the graph after a logical patch. No project copy, skill override or enforcement hook is used. On another computer the general skill may need separate setup, and a fresh clone remains usable without it.
- The Opus reviewer receives a bounded brief with current Graphify evidence; the workflow and known Graphify traps are in `CLAUDE.md`.
- Claude Code starts the project on Sonnet with medium effort; complex implementation may explicitly raise Sonnet to high and returns to medium afterward. The project subagents `focused-researcher` (Haiku low, read-only) and `architecture-reviewer` (Opus high, plan mode) provide explicit supported routing; `opusplan` remains an optional plan-first session model. No model-switching hook or plugin is used.
- Dashboard skill metadata covers natural English and German dashboard tasks. The binding dashboard specification contains the three main tabs and the RC.15 design standard; obsolete wireframes and the pre-rc.10 implementation plan are no longer normative.

## 1.7.0-rc.16 acceptance (confirmed 2026-12-04)

- Andreas confirmed that 1.7.0-rc.16 passed its practical acceptance. No individual results, Home Assistant version or measurements were reported. Separate open acceptance points of earlier versions are not covered by this.

## Climate profiles (1.7.0-rc.17, 2026-12-04)

- Implemented on `fix/1.7.0-completion`: additive `profile_<state>` keys next to the preset assignments (`helpers/climate_profile.py` holds the one decision, action and validation logic), native climate actions in `switch/climate_control.py`, save validation in `area_config.py`, options flow keeps profiles, panel profile sections, runtime status extended. No migration, no new listener, timer or polling. One `asyncio.Lock` per controller serialises command sequences.
- WebSocket contracts, additive only: `get_area_configuration.climate_feature_flags`; `get_climate_runtime_status` adds `active_state`, `control_type`, `action`, `temperature_unit`, `reason`, `last_result`.
- Not verified on a real Home Assistant instance or real climate hardware. Automated tests run against Home Assistant 2026.10.4 only; no test harness for 2026.12 (plugin 0.13.375 pins 2026.10.4). The climate service contracts of 2026.12.0 were compared by reading its source, not executed.
- Verified locally (Home Assistant 2026.10.4): full Python suite 1279 passed at 38c7afc; browser harness 541/541 (new CK1 to CK9, CM1 to CM5 adjusted to the new profile order and wording); cold start 41/41.
- Closing check (2026-12-04): the suspected skipped temperature after an operating mode change was not reproducible (all settings are sent; a test covers it, no code change). Added: Meta Area runtime test and a hint for a climate entity assigned to several Areas (`fnClimateShared`, runtime status `shared_with`, additive). Targeted tests 129 passed, browser harness 542/542; the full suite and cold start were not repeated locally.
- Final check before release: overlapping profile changes had two reproduced faults (a newer profile could skip a command the device had not reported yet, for example "off"; after A, B, A the old sequence continued). Fixed with a sequence number per controller and without skipping when a running sequence is overtaken. Targeted tests 109 passed, browser harness 542/542.
- Approved by Andreas for rc.17: one-time beta CI exception for the known resolver conflict only; practical acceptance on Home Assistant 2026.12.0 follows the publication. Ownership of climate entities across Areas is reported but not enforced (see `DECISIONS.md`).

## 1.7.0-rc.16 publication (2026-12-04)

- Published as a pre-release (PR #14, release commit `27d6168`); 1.6.18 stays Latest.

## Dashboard in the configuration design (1.7.0-rc.16, 2026-12-04)

- Panel and UI texts only. Area selection (`_areaBarHtml`) built from the loaded configuration and overview data; no request added. Shared card styles `tone-box` for detail, analysis, cleaning and room usage; global settings as a card with Cancel (resets the draft only).
- The analysis keeps its own Area dropdown. Area type selection of meta Areas is unchanged.
- Tests: browser harness 532/532, cold start 41/41, targeted pytest 254 passed. Render time compared with rc.15 in the harness: unchanged (overview with 30 Areas about 2 ms, Area editor about 3 ms). Not verified on a real Home Assistant frontend.
- Practical HAOS acceptance of rc.16 is confirmed above; no automated tests for HA 2026.12.

## 1.7.0-rc.15 publication and acceptance (2026-12-04)

- rc.15 was published as a pre-release and passed the practical HAOS acceptance: 27 of 27 points, load times unchanged compared with rc.14. The Home Assistant core version was not stated correctly, so compatibility with 2026.12 is not confirmed.

## Single-page Area configuration (1.7.0-rc.15, 2026-12-04)

- Panel and UI texts only; no Python runtime file changed. One form with collapsible cards (`_cfgCard`), visibility from the draft features (`_cfgVisible`), side navigation as scroll navigation (`_goCfgSection`) with one `IntersectionObserver` for the highlight, disconnected on re-render and on detach. No request, polling, timer or persistence added.
- All sections are rendered with the form, as the hidden pages were before, so the form state is always complete.
- While light control is off, the brightness sensor and accent fields are moved into General (`_placeAreaLightFields`); the nodes are moved, not recreated.
- Tests: browser harness 511/511, cold start 41/41, targeted pytest 254 passed. Not verified on a real Home Assistant frontend.
- Practical HAOS acceptance of rc.15 passed as recorded above; HA 2026.12 compatibility has no automated tests. Floor cleaning concept is a separate order.

## 1.7.0-rc.14 acceptance (2026-12-04)

- rc.14 was published as a pre-release and passed the practical HAOS acceptance: 19 of 19 points. The installed Home Assistant version was not stated. Older points that were not explicitly accepted remain open.

## Climate control and room sensor menus (1.7.0-rc.14, 2026-12-04)

- Panel and UI texts only; no Python runtime file changed. Own Area editor sections `climate` and `sensors` (shown while the feature is enabled), each a collapsible block like light control with header chips, hints and a summary filled from the draft (`_climateRefresh`, `_sensorsRefresh`; no request, listener or timer added). "Aggregated/Aggregating sensors" renamed to "Room sensors" (dashboard texts and options flow, en/de); other languages unchanged.
- The climate summary describes the rules of `switch/climate_control.py`; the room sensor summary reuses `_aggRequired`, `_aggSelected` and `_aggMinimum` with the backend DTO.
- Unchanged: light control, the `light`/`light_groups` switches, Area climate, the feature switch list under General (still headed "More features" for these two), the other functions under More.
- Tests: browser harness 498/498 (CM1–CM7, RS1–RS7 new). Not verified on a real Home Assistant frontend.
- Open: practical HAOS acceptance of rc.14. Floor cleaning concept only after that acceptance.

## Light control configuration (1.7.0-rc.13, 2026-12-02)

- Panel and dashboard texts only (`203189d` and follow-ups); `light.py`, `light_transition.py`, ownership, entity IDs and stored options are untouched. `light` and `light_groups` stay separate features with their own switches under General → Features; nothing is enabled by the update.
- Area editor, section "Light control": one collapsible block. General settings (brightness source, brightness limits with a scale, accent state), then four collapsible light groups (name, light count, configuration state, brightness mode) with the order lights, brightness mode, activation, blocking, summary. The summary and the chips are filled from the form values by `_lightGroupsRefresh`; there is no second decision logic and no WebSocket request.
- Explanations follow `helpers/light_transition.py` and `helpers/brightness.py`: decisions on transitions only, vacancy switches off in every mode, bright switches off in `turn_off` and `dark_on_bright_off`, unknown brightness never switches on in `require_dark` and `dark_on_bright_off`, a blocking or non-matching activation state switches off and never on, a manual override ends on CLEAR or an active blocker, the ALL group switches off only. Brightness limits also apply while the `light` feature is off (parked configuration).
- Tests: browser checks LC1 to LC5 in `tests/frontend/run.mjs` (479 checks).
- Practical HAOS acceptance of 1.7.0-rc.13 passed (reported by Andreas on 2026-12-04): all 16 check points passed, no faults or remarks. The report does not state whether the older open items of [RC6_PRACTICAL_TEST_PLAN.md](../RC6_PRACTICAL_TEST_PLAN.md) were part of it, so their status there is unchanged.

## Aggregating sensors rework (unreleased, planned for 1.7.0-rc.12, 2026-12-01)

- Ported to `fix/1.7.0-completion` from the reference commits on `fix/light-manual-override-lifecycle` (backend of 1b57f93, e42bba8, 282d1de; the panel rebuilt for the rc.11 Area editor, not copied). 71a68e2 (Wasp in a Box own sources) was already in rc.11 and was not taken again.
- Catalog of 22 types in five groups (`helpers/aggregate_catalog.py`), pollutants as maximum, config entry migration 2.12 (former defaults written where no selection was stored; runs once), required aggregates from one source (`minimum_source_count`), requirement rules as data (`AGGREGATE_REQUIREMENT_RULES`) sent to the panel, source counts from the backend discovery (`aggregate_sources.py`).
- Panel: section "Aggregating sensors" in the aggregates settings under More; follows unsaved changes; existing save, cancel and conflict path.
- Verified on the branch: full serial Python suite 1219 passed (Home Assistant 2026.10.4); browser harness 471/471 in three consecutive runs (445 earlier checks plus AS1–AS22); cold start 41/41; runner self-tests 11/11. Not verified on a real Home Assistant instance; plan: [RC6_PRACTICAL_TEST_PLAN.md](../RC6_PRACTICAL_TEST_PLAN.md) §9 (pending).
- Known limits: source counts use the saved Area scope; the panel says so and points out changed included or excluded entities (counted after saving). Types outside the catalog use Home Assistant's device class names, otherwise the technical name.

### Aggregation review (read-only, 2026-12-01)

Checked against the code and Home Assistant 2026.10.4 (`homeassistant/components/group/sensor.py`).

| Case | Result | Evidence |
|---|---|---|
| Unit conversion before mean, maximum and sum | Home Assistant's sensor group converts every source into the aggregate unit before the calculation (classes with a converter: temperature, CO, VOC, VOC parts, power, energy). Classes with one unit (humidity, illuminance, CO₂, PM2.5, PM10) accept only that unit. | `SensorGroup.async_update_group_state`; `tests/test_aggregate_selection.py::test_units_are_converted_or_excluded` |
| Incompatible units | The source is left out of the calculation and logged once; the aggregate uses the remaining sources. | same test |
| Non-numeric, unknown, unavailable | Skipped (`ignore_non_numeric=True`, any mode); no valid source gives no value, never 0; all sources unavailable makes the aggregate unavailable. Binary aggregates: Home Assistant's binary sensor group, OR for every catalog class. | `tests/test_aggregates.py` |
| Meta Areas, double counting | A Meta Area aggregates only its regular members' aggregates, each once, never raw sensors; the mean of a Meta Area is the mean of the member means (not weighted). | `tests/test_aggregate_selection.py::test_meta_area_aggregates_only_child_aggregates` |
| State and device classes | Numeric aggregates `measurement` with the source device class; energy `total` with device class `energy`. | `sensor/base.py`, `tests/test_aggregates.py` |
| Energy reset and source changes | Monotonic: a lower reading counts as a meter reset (the new reading is added), a new source counts only its later increase, a removed source keeps the energy counted so far; persisted across restarts. | `tests/test_aggregates.py` energy tests |
| Maximum and fan control | Fan control switches on when the tracked aggregate is at or above the set point; with a pollutant class it follows the highest room value (earlier activation, documented). A missing or non-numeric aggregate counts as "not reached" (warning in the log, no switching). | `switch/fan_control.py::is_setpoint_reached` |
| Required aggregates without a source | No entity is created; the panel says so. Fan control then does not switch; Wasp in a Box has no box or wasp source. | `tests/test_aggregate_minimum.py` |

Findings, fixed on 2026-12-01 (92d9d4f, 51cf016, fe623cd; each regression test fails without its fix):

1. **Energy aggregate unit (since 1c2fbe1, released in 1.6.9):** the kWh total was published with the most common source unit (two meters with 1000 Wh and 2000 Wh showed `3.0 Wh`). Now always kWh. Home Assistant keeps the former unit as display unit of an existing entity (`sensor.private` → `suggested_unit_of_measurement`), so statistics keep their unit; they record the correction as one step, which is not corrected automatically (see `docs/source/features/aggregation.md`). Also fixed: the source counts were not published when only the sources changed. Tests: `tests/test_energy_aggregate_unit.py` (7 of 9 fail without the fix).
2. **`minimum`, `maximum`, `spread`:** now taken from the values Home Assistant's sensor group calculates with (valid, converted). Found while testing: a NaN or infinite source made Home Assistant refuse the aggregate value, so it kept its old value; non-finite readings are now left out. Tests: `tests/test_aggregate_statistics_attributes.py` (4 of 5 fail without the fix).
3. **Aggregates that appear at runtime:** two causes. The sensor aggregate manager used its entity-adding callback only once (since 728da4d, released in 1.6.10), so a sensor aggregate discovered later (for example the temperature tracked by fan control) was never added; Wasp in a Box dropped aggregates that did not exist at its setup. Also, a source added at runtime to an existing binary aggregate was calculated but not published, and re-added sources added listeners. Fixed with one refreshable listener and a publish; a binary aggregate without sources is now unavailable instead of keeping the removed source's last state. The appearance of an aggregate does not trigger an evaluation of Wasp in a Box. Tests: `tests/test_dynamic_required_aggregates.py` (fan control and Wasp in a Box: no source at start, first source, several sources, last source removed, source added again, reload) and the adjusted `test_required_aggregate_follows_sources_added_and_removed_at_runtime` (all three fail without the fix).

Migration and upgrade (2.11 → 2.12):

- 1.6.18 and 1.7.0-rc.11 both write config entry version 2.11, so both run the same step. Legacy single-Area entries of 1.6.18 are migrated to 2.12 first and then taken over into the GlobalEntry with their explicit selection.
- Explicit selection: unchanged. Former implicit defaults: written explicitly (all 20 binary and 22 sensor types of rc.11). A deliberately empty selection (`[]`) stays empty; aggregates other features need are still created. Stored types outside the catalog stay active. The migration runs only below 2.12 and is idempotent; entity IDs and unique IDs are unchanged; no registry entry is removed. Enabled and parked aggregate settings and every Area of a GlobalEntry (including Meta Areas) are covered (`tests/test_aggregate_catalog.py`, `tests/test_aggregate_selection.py`).
- Downgrade to rc.11: Home Assistant calls the older migration, which resets the version to 2.11 and keeps the data. Pollutants return to the average; one-source aggregates disappear. After updating again, an Area that was saved without a selection receives the former defaults. 1.6.18 cannot read the GlobalEntry. A full Home Assistant backup before the update is the only complete way back.

## Panel cold start fix (unreleased, 2026-12-01)

- HAOS acceptance of 1.7.0-rc.11: 42 of 43 grouped checks passed; the first opening of the panel in a new browser document stayed on the loading indicator (measured on HAOS: 200 s), later switches took about 1 s.
- Cause: Home Assistant creates the panel when the module script of `adaptive-areas-loader.js` fires its load event, which does not wait for the loader's top-level awaits. The element is created and receives `hass`, `panel`, `narrow` and `route` before it is defined; the own `hass` property hides the setter, so the panel never loads. Present since the loader was introduced (1.6.19-rc.15).
- Fix: `_upgradeProperties()` at the start of `connectedCallback` in `frontend/adaptive-areas-panel.js` moves properties assigned before the definition onto the setters (`hass` last). Only `hass` has a setter; the other three keep their values. Loader unchanged.
- Tests: `tests/frontend/cold-start.mjs` (41 checks; fails without the fix). Not verified on a real Home Assistant instance; plan: [RC6_PRACTICAL_TEST_PLAN.md](../RC6_PRACTICAL_TEST_PLAN.md) §8 (pending).
- Known and unchanged: a module request that never answers (for example `aa-entity-picker.js`) still blocks the panel without a message, and `callWS`/`subscribeMessage` have no time limit; both are outside this fix.

## 1.7.0-rc.11 overview completion (2026-11-30)

- Area cards: uniform size through CSS (slot counts derived from the overview data, no DOM measurement), no notice or warning lines, no notices KPI; measurements from existing aggregates (administrator DTO field `measurements`); 24-hour room usage from one bundled native history request (`history/history_during_period`, administrator DTO field `presence.entity_id`), started after the overview is rendered.
- Analysis distinguishes information, warnings and errors; `empty_aggregate` is information, `diagnostics_unavailable` an error.
- Verified: full Python suite and browser harness (445 checks) on the release branch. Not verified on a real Home Assistant instance; acceptance plan: [RC6_PRACTICAL_TEST_PLAN.md](../RC6_PRACTICAL_TEST_PLAN.md) sections 5 to 7 (pending).

## Stable facts

- Integration version: read `custom_components/adaptive_areas/manifest.json`; do not copy it here.
- Test baseline: the full suite passes with Home Assistant 2026.8.1 and with the CI-pinned Home Assistant 2026.10.4 (see [TESTING.md](../TESTING.md)).

## RC.10: panel redesign (2026-11-30)

- Panel only (`frontend/adaptive-areas-panel.js`, `dashboard_texts/*.json`); backend, schema, WebSocket commands and entity IDs unchanged. Design reference: `docs/specifications/dashboard.md` §2.
- Shell: one tab bar (`dashboard`, `areas`, `analysis`, `MAIN_TABS`); `cleaning`, `room-usage`, `settings`, Add Area and the integration link in the "more actions" menu (`_menuItemsHtml`, `_setMenu`). The grouped navigation (`_navGroupsHtml`, `_setNav`) is removed.
- Overview: summary filters (`occupied`, `unknown` when > 0, `notices`, `technical`) replace KPI tiles and filter chips (filters `clear` and `unavailable` are no longer offered). Meta Areas without a floor in one line each; a floor Meta Area is shown in its floor heading. Area icon from `hass.areas[id].icon` via `ha-icon`. The warning line is rendered only for actual problems.
- Switches: `ha-switch` when `customElements.get("ha-switch")`, else the CSS fallback `.auto-switch`; the delegated click handler calls `preventDefault()` so a native switch does not toggle optimistically; `_syncSwitches()` sets `checked` from the entity state after a render or patch.
- Area configuration: the Area list is replaced by an Area selector; the configuration tab opens the remembered or first Area (`_beginEdit`). Sections `general`, `presence`, `light`, `more` (`CFG_SECTIONS`) in one form; switching only toggles `hidden` (`_showCfgSection`). Light groups stay collapsible; Area Climate stays a collapsed details block with unchanged fields. Save/Cancel disabled without a change; Cancel reloads the Area from the loaded configuration; after a save the editor stays on the Area. Server errors and the browser `invalid` event show and mark the affected section. Deleting the open Area returns to the first Area.
- Measured with the harness (`--measure`, 7 runs, median, rc.9 → rc.10): initial render 5.8 → 4.0 ms, subscription update 1.5 → 1.8 ms, settings navigation 3.8 → 3.3 ms; no new WebSocket command, call, timer or background task; one additional delegated `invalid` listener.
- Tests: browser harness 438/438 (existing checks adapted to the new structure, new RD series for switches, section navigation and hidden invalid fields).

## RC.9: System Health, load times, panel feature settings (2026-11-29)

- System Health: `async_register` is a synchronous `@callback` (HA calls `platform.async_register` without awaiting it). Area counts come from `area_configurations()` per entry, so a GlobalEntry counts its Areas; `configured_entries` still counts config entries.
- Panel: sections for aggregates, room_usage, fan_groups, area_aware_media_player, presence_hold, ble_trackers, wasp_in_a_box, health (`FEATURE_FORM_FIELDS`). Defaults and choices come from `get_area_configuration.feature_options` (`area_config.feature_form_options`), built from the feature schemas and the Options Flow choice constants. The feature selection is filtered by `available_features` (Meta Areas). `switch_groups` stays Options Flow only (excluded from `_available_features` since 69a435f; no documented reason).
- Load times (not changed, nothing reproduced). Backend handler times, test instance, 25 Areas: every read command ≤ 2 ms (`get_overview` 0.8 ms, `get_area_configuration` 0.2 ms, `get_diagnostics` 1.9 ms, `get_dashboard_texts` 0.8 ms); `update_area` with GlobalEntry reload 19 ms (12 Areas: 11–13 ms; 1 Area: 5 ms). Browser harness, 14 Areas: frontend work for the first open 7–20 ms (4 renders), tab switch ≤ 5 ms, editor open ≤ 9 ms. Opening sends 3 sequential requests (texts, overview, configuration); with 40 ms simulated network latency the first open takes 117 ms. Saving sends 4 sequential requests, and in real HA the reload sends `areas_changed` twice, so 4 more reads follow (redundant but ≤ 2 ms each). No link to the System Health error: the panel never calls System Health. Missing for a real diagnosis: the debug log lines `platform setup` / `total setup` of `custom_components.adaptive_areas`, the browser network timing of one slow action, and the number of Areas and entities.
- Local test suite: flaky on this machine independent of the change (unchanged baseline 3/20 runs of `test_presence_control_activity.py` failed; full suite runs differed between 0 and 3 failures).

## 1.7.0 completion (2026-11-28, branch `fix/1.7.0-completion`)

Verified against a real Home Assistant 2026.10.4 instance (1.6.18 set up with its own flows, then updated) and the shipped panel driven in Chrome against that instance's WebSocket API. The Home Assistant frontend itself was not installed; `ha-*` elements and theme were not part of the check.

- Save: area, global and delete saves waited for `hass.async_block_till_done()`, so they never answered while any automation or script waited (`delay`, `wait_for_trigger`). They now wait only for the reload of the entry (`area_config.async_wait_for_entry_reload`); a failed reload is reported.
- Migration 1.6.18 → GlobalEntry: options, entity IDs, unique IDs and device IDs are kept. Fixed: concurrent legacy setups failed with "Overwriting panel"; the Repair's settle wait is bounded (10 s). Light groups of an Area without a dark entity keep their 1.6.18 behaviour: `require_dark` and `dark_on_bright_off` are migrated to `ignore` (see DECISIONS.md). Areas already in a GlobalEntry are not changed.
- Panel: presets chosen from `preset_modes`; Area entity selectors scoped to the Home Assistant Area (entity area before device area, plus included entities; Meta Areas unscoped); overview switches for Light control and Climate control (`automation` DTO field); feature selection directly below the general settings; one Analysis view instead of four.
- Logbook: functional entries via `logbook.log` (light command failure, climate preset failure, override start/end), texts from `dashboard_texts` (`logbook` group).
- Known limit: a climate preset failure inside the thermostat handler is not seen (the call is not blocking) and stays in the system log only.
- Tests: full suite 1155 passed; browser harness 420/420.

## Phase N: RC.6 configuration fixes (2026-11-28)

- Branch `fix/retained-feature-configuration` from the published RC.5 commit `c219bba`, local commits only. Dashboard redesign (Phase M) is not part of it.
- Fixed: re-enabling a parked feature in the panel showed empty fields and saved them (lamp assignments and group activations, thermostat, presets, delay were lost; since 1.7.0-rc.2). The panel now pre-fills sections of disabled features from `retained_features` and starts a re-enabled feature from its parked settings; unsaved edits of a feature switched off survive a re-render (kept in the edit state, not in the draft). No migration; already lost settings are not restored.
- Fixed: `create_area`/`update_area` refuse an enabled Climate control without thermostat (options flow schema `CLIMATE_CONTROL_FEATURE_SCHEMA_ENTITY_SELECT`); an unchanged stored Climate configuration is not re-checked.
- Fixed: the existing Repair checks evaluate every Area of a GlobalEntry (they read only the entry's top level before); a GlobalEntry is evaluated only at the successful end of setup. Failed or incomplete setup neither creates an issue from partial runtime state nor clears a justified existing issue. Issue IDs unchanged (one per entry and category, counted over the Areas).
- Fixed: a completely empty Light automation configuration is valid because both Lux limits are optional. `features.light: {}` is explicit and stays empty; it no longer restores parked limits. Missing/non-submitted feature data keeps the stored configuration, while the panel sends retained limits explicitly when re-enabling them unchanged. Other parked-feature semantics are unchanged.
- Local RC.6 QA on source commit `d715984`: the stable backend suite passed three times with 1154 tests each; the coverage run passed with 92%; the shipped-panel browser harness passed 430/430; Ruff, Black, all pre-commit hooks, JSON and manifest validation, and `git diff --check` passed. No new skip, skipif or xfail marker was added. The final documentation-only head has identical production and test code.
- Known: the panel's blocking-state multi-select sends the states in alphabetical order (also before RC.6); order has no meaning.
- Unreleased fix (after rc.10): an Area's binary aggregates no longer use the Area's own presence chain (Area state, BLE monitor, Wasp in a Box) as sources; this removes a Wasp in a Box feedback loop that kept the Area occupied after a restart or reload (`tests/test_aggregate_own_sources.py`). Not verified on HAOS; plan: [RC6_PRACTICAL_TEST_PLAN.md](../RC6_PRACTICAL_TEST_PLAN.md) §5 (pending). The aggregate redesign (catalog, migration, panel) is not part of this branch.
- Not verified on a real Home Assistant frontend; browser checks run the shipped panel in the harness, backend contract tests apply the recorded panel payloads to the real handlers. RC.6 acceptance plan: [RC6_PRACTICAL_TEST_PLAN.md](../RC6_PRACTICAL_TEST_PLAN.md).

## Phase J.3: deterministic light lifecycle (2026-11-28)

- RC.4 failed its HAOS acceptance. The exact template test light works in tests already on RC.4; the actual HAOS cause is still not proven.
- Implemented (decisions A, B, C in DECISIONS.md): manual override is a runtime state only (no restore at restart or reload); the initial decision completes only when its inputs exist and is never replayed; Meta presence evaluations and timers end with the unload. No automatic retry.
- Unchanged: Context limit for device reports later than 5 s; group-specific diagnosis and origin classes of J.2.
- Phase K (final check before RC.5): every access to the own request registry and every `call_soon` runs on the event loop (callbacks and coroutines only; no executor entry point); a setup ownership conflict blocks, replays nothing, and the next regular event decides again; an open initial decision is traced once per missing input; `controlling` is runtime only, the light control switch restores its own state and stays authoritative. Interface comparison with RC.4: CHANGELOG, "Interface compared with 1.7.0-rc.4".
- Tests: `tests/test_light_lifecycle.py` (L01–L36), template chain in `tests/test_light_template_helper.py` (L37–L41). Not verified on a real Home Assistant instance; RC.5 acceptance plan: [RC5_PRACTICAL_TEST_PLAN.md](../RC5_PRACTICAL_TEST_PLAN.md).

## Phase J.2: exact reproduction of the HAOS test light (2026-11-27)

- The HAOS test light is a template light helper (template config entry) on `input_boolean.licht`, no physical device. Reproduced with the native `input_boolean`, `template` (real config flow, and the equivalent YAML), `light` and an Adaptive Areas GlobalEntry with "Arbeitszimmer" and Meta "global" (`tests/test_light_template_helper.py`).
- Event path: Adaptive Areas registers a Context C and calls `light.turn_on` on the accent group; the native group forwards it with C; the template light runs its action with C; `input_boolean.licht` changes with C; the template re-renders and writes with C; both groups aggregate with C. C has no parent and no user; `_is_own_context` is true for accent and ALL. Everything runs on the event loop within one iteration; the 5-second context window is never reached.
- RC.4 with this exact configuration switches correctly: every switching scenario T01–T16 passes on `7f9593f` (ON, OFF, DARK/BRIGHT cycles, CLEAR ALL OFF, reload, restart in both platform orders, boolean and template restore, template helper reload, two Areas and Meta ALL). The HAOS fault is not reproduced by the template chain.
- UI helper and YAML behave the same (same calls, same Contexts). Difference: YAML without `unique_id` has no registry entry, so it cannot be assigned to a Home Assistant Area; as an explicitly configured group member it is still controlled.
- Fixed: the light group listeners ran in executor threads (not callbacks); they now run on the event loop. Fixed (trace only): a command to an unavailable group was traced as executed.
- Proven, not changed (open decisions, see DECISIONS.md): (1) a stored override of a restored occupied Area is kept on a real instance through every restart and reload until CLEAR, because the presence platform is restored first there; a real earlier toggle of the helper or the lamp then blocks the DARK ON with "manual override"; (2) an automatic ON before Home Assistant has started is lost (native group unavailable).
- Not fixed, out of scope: unloading the GlobalEntry while its Meta Area is `extended` leaves a 10-minute clear timer of the Meta presence entity running.
- The panel shows per light group: entity ID, state, automatic control, manual override and the last traced decision with its reason.

## Phase J: RC.4 field test failed, manual override (2026-11-27)

- 1.7.0-rc.4 was published (`7f9593f`). Its acceptance on Home Assistant OS failed: in "Arbeitszimmer" (global lux sensor, 117/123 lx, accent group `dark_on_bright_off`, occupied and extended) the DARK transition sent no ON. The panel showed "manual override (native light group)"; the user switched nothing by hand. The original light control fault is therefore not proven fixed. The manual override is the central suspect.
- Proven and fixed: the panel trace lost every light reason through the DTO allowlist (`dashboard.py`), so skipped decisions showed "No reason recorded". The decision itself had the reason (`manual_override` for an active override).
- Proven, not changed (limit of Home Assistant): own commands are recognised by Context only. `Entity._context` expires after `CONTEXT_RECENT_TIME_SECONDS` (5 s, HA 2026.10.4); a device report later than that carries a fresh Context without parent or user and is treated as an external change, which sets the override. Reproduced in `test_j05_device_answer_after_context_window_is_unattributable`.
- Proven, not changed (open decision): a stored override survives a restart or reload only by chance. The light platform is set up before the presence platform restores the Area states, and `group_state_changed` runs in an executor thread; if it reads the Area before the restore it sees a free Area and ends the override. Reproduced in about 1 of 5 runs (same on RC.4). Consequence: an override can be carried into a continuing (restored) occupancy and then lasts until the next CLEAR. Superseded by Phase J.2: on a real instance the presence platform is restored first, so the override is kept deterministically; see above.
- Not reproduced on RC.4 with Home Assistant's real context handling: own ON/OFF, DARK → BRIGHT → DARK, native ALL and Meta ALL groups, a real nested native light group, device answers within 5 s, unavailable/available, reload with a pending own command, cold start of a GlobalEntry. All pass without an override (`tests/test_light_manual_override_lifecycle.py`).
- Why the earlier tests did not catch the HAOS fault: `MockLight` is a polled entity and writes its state inside the service call, so every report carries the call's Context; no test modelled a push device, a late report or the panel DTO of a skipped light decision.
- The actual origin of the HAOS override is not proven. The new trace entries name its origin class; the data still needed is listed in [HANDOVER.md](../HANDOVER.md).

## GlobalEntry lifecycle corrections (after RC.3 field test, 2026-11-26)

- Root cause reproduced with real registries: ownership of generated entities by unique-ID name parts. With a floor "OG" and an Area "Bad OG" (or Areas "Bad" and "Bad OG") a Meta Area's or another Area's platform cleanup removed the live entities of "Bad OG"; each reload toggled them. A device assignment reloads the integration, which explains "light control works only after assigning a device". Fixed by device-based ownership (see [ARCHITECTURE.md](../ARCHITECTURE.md)).
- Also fixed: groups from configured members outside the Home Assistant Area; light control switch read through its composed ID; Area deletion left registry entries; per-Area `reload_on_registry_change` ignored; one missing Home Assistant Area failed the GlobalEntry; false `missing_area` Repair for the GlobalEntry; extra GlobalEntry reload at Home Assistant start; failed platform unload reported as success; last-Area deletion of a migrated entry failed setup; migration verification by name parts.
- Phase F (2026-11-26): Area Climate reads the registered Health sensor (the input was never read before); renames keep entity and unique IDs; colliding slugs of different Areas are made unique for the newcomer only; the GlobalEntry's broken per-Area options flow is no longer offered; the registry cleanup is skipped during unfinished migrations and for inconsistent stored configuration.
- Phase H (2026-11-27): invalid stored Area configurations are refused explicitly; orphan cleanup moved to the end of a successful setup; identities of unloaded configured Areas are reserved; no fallback to foreign entities at default IDs. Meta ALL with a foreign entity at a child group's default ID and renamed child groups verified without code change.
- Phase G (2026-11-26): Meta Area ALL groups exist on the first setup; identity survives removed single registry entries; further cleanup guards; R26 covered with a native group helper in a GlobalEntry. Not changed by decision: an Area and a floor with the same ID cannot both be configured (no schema migration for RC.4). Weather entity has no runtime consumer.
- Not verified on a real Home Assistant instance. Test plan: [HANDOVER.md](../HANDOVER.md).

## Implementation direction

The Dashboard 2.0 panel covers area configuration, light control (runtime status, light groups; policy-only control was removed in Phase 2, see below) and climate control (feature toggle, climate configuration, runtime status). The panel has read endpoints and administrator-gated configuration mutation endpoints.

Dashboard 2.0 Phase E (see [ROADMAP.md](../ROADMAP.md)) is implemented in the panel:

- Settings tab renders and saves the two global options (weather entity, global brightness sensor) through the existing WebSocket commands.
- The Area editor and light-group helpers are restored; saving an Area keeps light, light-group and climate configuration.
- The overview shows occupancy, configured light and climate activation, and sleep and extended state, from backend values only.
- Thermostat selection shows friendly names with the entity id as fallback.
- Visible panel texts use the existing English/German panel dictionary.
- Save rule for global options: unchanged stored entity ids are accepted even when unavailable; new or changed ids are fully validated; explicit `null` removes a field; unsent fields are kept; a rejected update persists nothing.
- Light and Climate tabs and the Settings tab are administrator-only, as before.

## Dashboard redesign status

- Approved specification: [specifications/dashboard.md](../specifications/dashboard.md). Approval Gates 1 and 2 are granted; Approval Gate 3 is closed.
- Step 3 is **technically accepted** (independent check of review archive v3, 2026-11-20; findings B01–B11 and R01–R05 closed, see [HANDOVER.md](../HANDOVER.md)). Step 4 (monitoring) is in progress: 4.1 (overview) is implemented.
- Implemented (step 4.1, overview): KPI row over physical Areas only (physical Areas, occupied, notices, technical issues); meta Areas in a separate row and not counted; unknown values named separately; notices from the central warning model, so disabled features add none; filter chips and KPI toggles with `aria-pressed`; name search that keeps focus; data timestamp and a banner when the connection is lost or a reload failed; the occupied KPI shows the last known value while data is outdated. Keyed patching keeps existing DOM nodes. Floor grouping is not implemented: the overview DTO has no floor or meta membership, and the specification allows no new DTO fields.
- Implemented (steps 4.3 and 4.4): floor grouping of the overview from the additive DTO fields `floor_id` and `floor_name`; Meta-Area cards with member counts from `members`; cleaning and room usage views (feature `room_usage`) using the existing assessment values; missing values are shown as missing, never as zero. Step 5 (analysis) is implemented except the open points listed in [HANDOVER.md](../HANDOVER.md); the decision trace view is complete (5.3). Diagnostics report source status (`status`), unknown sources separately (`unknown_source_count`) and data completeness (`data_complete`); the unavailable count no longer includes unknown sources (5.4). Earlier note on step 5: lighting and climate runtime texts are translated and state-aware (5.1, 5.2), the diagnostics warning count no longer counts source problems twice (5.4 partly). The decision trace (5.3) is unchanged. Step 6 (administration) has not started; steps 7 and Phase 6 are open; the continuation point is in [HANDOVER.md](../HANDOVER.md).
- Implemented (light and presence follow-up): explicit `include_entities` for presence now accepts entities without a registry entry and bypasses the `binary_sensor` device-class filter; `exclude_entities` still wins; unknown and unavailable states are never active (`helpers/sources.py`; tests `test_presence_selection_regression.py`). The global light sensor accepts `illuminance` device class or the exact unit `lx` in backend and panel alike (`websocket.py`; tests GL2a–GL2c, `test_light_lux_regression.py`). Light thresholds are edited as threshold and hysteresis in the Area editor and stored unchanged as `turn_on_below`/`turn_off_above` (see `docs/specifications/dashboard-function-matrix.md`, section Terminology). Light groups are nested native `<details>` with item counts and keyboard tests (LG1–LG5). Entity option titles show the full entity ID.
- Presence diagnostics (2026-11-22, release candidate 1.6.19-rc.14): native Home Assistant diagnostics of an Area include `presence.evaluation` (configured domains, device-class filter, manual include and exclude counts, per source domain, device class, status, origin, evaluated and raw signal; presence control gate; raw signal versus confirmed occupancy; dashboard state; reason code). Entity IDs are not exported. Presence logic unchanged. Gate semantics DECIDED / CLOSED (see [DECISIONS.md](../DECISIONS.md)): a closed gate does not confirm occupancy; `clear` stays possible. Root cause of the status error on the test instance: UNRESOLVED until the diagnostics of the affected Area are read. Tests: `tests/test_presence_evaluation_diagnostics.py`, `tests/test_presence_gate_semantics.py`, `tests/test_dashboard_explicit_presence_sources.py`.
- Area management (2026-11-22, release candidate 1.6.19-rc.13): entity lists (include, exclude, presence release, keep-only) are collapsed by default and show their selection count; presence domains are checkboxes in a dropdown offering exactly `binary_sensor`, `device_tracker`, `media_player`, `remote`. Stored values outside these four stay visible, flagged and are never removed silently. The backend rejects a domain only when a save would newly add it; stored values are kept, explicit removal is allowed and a removed value cannot be re-added without a new save decision (`area_config.py`; tests in `tests/test_presence_domain_selection.py`). An empty domain choice is accepted; the editor warns only when the saved Area has no effective presence source (overview `presence.total` is 0). Lux fields are compact numeric inputs (at most 9 rem wide, tests BR11).
- Verification status (2026-11-22): Python suite 660 passed; browser harness 333/333 passed (headless Chrome, simulated `hass`). Ruff 0.16.2 and Black 26.5.1 passed (run in the isolated `.tox/lint` environment). JSON validation and `git diff --check` passed. The project pre-commit hooks were not run (they need network access to install). Not verified: a real Home Assistant instance (open items below), the 200 % browser zoom (approximated by halved viewport widths), and open multi-select dropdowns (not reachable in headless Chrome).
- Open for real-instance testing: the user's own lux sensor (entity ID and attributes needed), long entity IDs in native multi-select lists (their text is truncated by the browser; the full ID is in the tooltip), and light group behaviour with real lights.
- Implemented (step 5, partly): translated lighting and climate runtime status; swapped EN and DE labels for the lighting status corrected; Meta-Area DTO carries `members_total` so partial Meta-Areas are named; diagnostics warning count excludes unavailable-source entries.
- Fixed (Phase 5, Meta-Area brightness): the Meta-Area presence entity derived no DARK from its children and always added BRIGHT. Now DARK when any child is DARK, BRIGHT only when every child is BRIGHT, otherwise neither (UNKNOWN). Root causes: (1) UNKNOWN was classified BRIGHT because BRIGHT was added whenever no DARK was present; (2) DARK was never derived from child Areas (the child loop only covered SLEEP and ACCENT). Rule: DARK when any child is DARK; BRIGHT only when every child is BRIGHT; otherwise no DARK/BRIGHT (UNKNOWN). Missing child entities or states count as unknown. ANY/ALL/MAJORITY apply only to the configurable SLEEP and ACCENT states. Events: the existing contract is unchanged; `dark_started` and `dark_ended` now also fire for Meta-Areas, BRIGHT fires no event. Automatic light control of Meta-Areas (`AdaptiveLightGroup`, ALL) takes no decision from this state. Tests: `tests/test_meta_area_brightness.py` (8 tests, 7 fail on the previous code) and `tests/test_meta_area_brightness_lifecycle.py` (17 tests: hierarchy and lifecycle, transitions and events, a negative light-call check with a positive control).
- Decided (Phase 6, variant B): the public illuminance threshold entity stays unchanged and informational; central Area brightness and light control use only the Light Lux limits and the numeric Area illuminance sensor. The semantics differ (strict native switching versus inclusive central boundaries, unknown start state, and different sources and configuration). Pinned by `tests/test_brightness_threshold_comparison.py` (7 tests). See DECISIONS.md.
- Verified (Phase 7): brightness-mode integration matrix (`tests/test_light_mode_matrix.py`, 16 tests). Meta-Area nesting, reload and unload (`tests/test_meta_area_hierarchy_regression.py`, 7 tests). Decided and closed: UNKNOWN semantics per mode and the Meta-Area aggregation (see DECISIONS.md). The difference to 1.6.18 for `turn_off` with UNKNOWN is intended.
- Corrected (Phase 7): the mode matrix in `features/light-groups.md` described the removed dark sensor; it now shows the four brightness modes. Stale references to removed modules (`light_policy.py`, `test_light_override_sequence.py`) and the dashboard runtime contract row were corrected.
- Public contract check against cd14275 (Phase 7): config keys (92), websocket command types (15), events (2) and services are identical. The entity registry of the all-areas fixture and of a light group configuration has identical entity IDs and unique IDs. Intended removals in `dashboard.py`: the policy-only, dispatch, vacancy and target fields of the light runtime status (Phase 2), and `group_owned_entity_ids`. Ownership is still checked (`ownership_blocked`). Repairs gained the brightness reasons (Phase 1).
- Removed (Phase 7): the unused translation keys `options.step.secondary_states.data.dark_entity` and `data_description.dark_entity` in strings.json and all translations. The form does not offer the key. The constant `CONF_DARK_ENTITY` and the schema key stay: stored configurations contain it and the repair detects it.
- Dynamic group membership (Phase 8.1): a native group whose members change at runtime is checked by the production runtime ownership check on every command (`tests/test_light_dynamic_membership.py`, 8 tests; 5 of them fail when the check is disabled in a scratch copy). The dashboard `control_path.groups[].ownership_blocked` is asserted for the conflicted and an unaffected Area.
- Phase 8.1 (final regression): the dashboard `control_path.groups[].ownership_blocked` value is asserted for the conflicted group and an unaffected Area in `tests/test_light_dynamic_membership.py`. The Graphify rebuild is isolated and not adopted; the graph in `graphify-out/` still reflects cd14275.
- Fixed (privacy, backend): the environment summary carried the generated entity's fields and `used_sensors` (entity IDs) to non-administrators. Non-administrators now receive the values only; administrators are unchanged.
- Implemented (Phase 5, backend): role-aware DTOs. Non-administrators receive aggregated source and presence counts and no control entries in overview, area detail and update events. Administrators keep the full detail.
- Implemented (Phase 5, backend): `adaptive_areas/get_decision_trace` (administrator-only, `area_id` required, `limit` 1 to 20) with a field and value allowlist. Unknown values become `other`; invalid timestamps and exception names become `null`.
- Implemented (Phase 5, trace only): presence transitions record the source reason already computed for `last_reason`. The public `last_reason` attribute is unchanged.
- Implemented (Phase 5, step 2, frontend shell): header with status pill and brand mark, navigation grouped into Monitoring, Analysis and Administration, group visibility by role and by enabled analysis features, German and English labels, no horizontal overflow at 320 px. Configuration forms are unchanged.
- Implemented (step 3, corrected after review): lifecycle with session guard; subscription updates keep working after reconnects (B01); connection listeners; targeted dashboard updates by Area; decision trace and diagnostics views (read-only, administrator only); analysis group visibility by availability.
- State model: panel state lives in the sub-states `_link`, `_data`, `_ui`, `_drafts`, `_requests`, `_errors` (B09). Asynchronous operations use one guard mechanism (`_guard`, `_isCurrent`, `_begin`, `_end`): a response is applied only while session, role and the operation's own condition (edited Area, selected light, climate or trace Area) are unchanged, and only the newest request clears its loading flag (B02). Results, errors and final renders are taken only from the request that currently owns the operation (`_live`), also for two requests for the same Area (R03). The guard covers the global settings load (R02), the trace and diagnostics loads, `_refresh`, Area save and delete, and the light and climate configuration saves.
- Subscriptions: each panel subscription has its own generation, independent of the session number; callbacks of a replaced, closed or role-changed subscription, including the data-free `areas_changed` event, process nothing. The backend reads the role for every pushed event, because Home Assistant updates `connection.user` in place when groups change and keeps the connection open (R01).
- Writes: the Area form has one save at a time (`_drafts.area.saving`); repeated submits send one write; delete has a lock, the guard and a translated error (R04). Light and climate configuration saves read the current server state of the Area's features before writing; on a difference they write nothing, keep the input and report the conflict, and a second save applies the input to the current server state; they have a save lock and keep the input on errors (R05). The climate save failed with a `TypeError` since Phase E (the submit handler passed the panel instead of the form); this is fixed.
- Area editor: a real draft (`_drafts.area.draft`); the form is rendered from it and input is captured into it, so the draft survives validation errors, save errors, re-renders and structural updates. `_ui.editing` holds only the identity of the edited Area (B04).
- Conflicts: every regular write of global settings or an Area first reads the current server state and writes only if it equals the draft's origin; an overwrite confirmation applies only to the conflict that was shown (B05). Remaining limit: there is still no atomic compare-and-write in the backend, so a change between this check and the write is not detected.
- Role change to non-administrator discards all administrative data, including the Area draft, conflicts, selections and request ownership (B03).
- Warnings: missing or invalid warning data is shown as unknown, never as "No notices"; offline or failed reloads mark cards as possibly outdated (B06/B07). Unavailable sources are derived from the backend fields `sources.available` and `sources.total`.
- Feature availability (`_featureState`): area-off, no-data, data, data-unknown, and unknown when `enabled_features` is missing; missing `active_states` or `occupied` are shown as unknown (B08). The backend has no global feature state; none is derived.
- Area set changes: the integration sends an internal dispatcher signal after an entry is set up or unloaded; `subscribe_updates` then rebuilds its entity index and pushes a data-free `{"areas_changed": true}` event; the panel reloads overview (and configuration for administrators). An entity shared by several Areas updates each of them (B10).
- Still open: step 4 (monitoring), step 5 (analysis views), step 6 (administration migration), step 7 (cleanup). Translations still use the EN/DE object in the panel.
- Browser harness: `node tests/frontend/run.mjs` runs 213 checks against the shipped panel (all pass). It sets the harness markup directly instead of navigating to a `file://` URL.
- Non-admin consumer review: [specifications/dashboard-nonadmin-review.md](../specifications/dashboard-nonadmin-review.md).
- Verified: 594 tests pass with Home Assistant 2026.10.4 (2026-11-20, working tree including the changes above); check-only lint (ruff, black, JSON validation, `git diff --check`) is clean.
- Not verified: the beta suite (local environment outdated), `pre-commit` itself (its hooks modify files), a browser run under Chromium (only Chrome is available locally), a browser or visual review in a real Home Assistant instance.

## Known risks

- Home Assistant 2026.11.x has no matching test harness release. Without a compatible harness, pip falls back to an outdated harness, and test collection fails. CI therefore pins 2026.10.4 until a harness supports 2026.11.x.
- Browser review was run only against a local harness that loads the real panel script with mocked WebSocket responses. It is not a visual review in a real Home Assistant instance; that review is still pending. The harness does not run backend validation.
- Unsaved climate drafts are discarded when the selected area changes (accepted).

## Known documentation discrepancy

The README describes the dashboard as read-only, but the current WebSocket API includes administrator-gated updates for global and area configuration plus area creation and deletion. This document records the discrepancy; it does not change user-facing documentation or runtime behavior.

## Unverified items

A failing Hassfest validation run on an unrecognised commit SHA (`d3ee6a4`, not present locally) has not been analysed. No deployed Home Assistant instance was inspected.

## Anwesenheitsquellen (Teilkorrektur, 2026-11-22)

- Automatische Quellenerkennung: Geräteklassen-Default für fehlende Konfiguration, Ausschluss vor Einschluss (`helpers/sources.py`). Tests: `tests/test_presence_source_detection.py`.
- „Entitäten in die Analyse einschließen“ ist optional; die automatische Erkennung arbeitet unabhängig davon.
- Warnung der Bereichsbearbeitung: neutraler Hinweis bei ungespeicherten Domänenänderungen, definitive Warnung nur bei gespeichertem Stand ohne wirksame Quelle.
- Noch offen: Zustandsmodell für `remote` und `media_player` (`on` ist unscharf), Entitätsauswahl-Vereinheitlichung, Formularlayout, reale HA-Prüfung. Details: `docs/HANDOVER.md`.

## Bereichseinstellungen: Entitätsauswahl und Abschnitte (2026-11-22)

- Gemeinsame Komponente `aa-entity-picker` für Einzel- und Mehrfachauswahl der Bereichseinstellungen (Einschluss, Ausschluss, Anwesenheits-Kontrolle, Behalten, Dunkelheit, Akzent, Schlaf). Details: `docs/HANDOVER.md`.
- Noch native Auswahl: Umgebungsfelder, `relevant_windows` und die globalen Quellen.
- Tests: 350/350 Browser-Checks, 701 Python-Tests. Echter 200-%-Zoom und reale HA-Oberfläche sind nicht geprüft.

## Entity-Picker: Ladeweg und Vereinheitlichung (2026-11-22)

- Ladeweg: Lader `adaptive-areas-loader.js` (Panel-Modul), nur im Adaptive-Areas-Panel. Keine globale Einbindung. Details: `docs/HANDOVER.md`.
- Alle Entitätsauswahlen außer Bereichs-, Aufzählungs- und Zeichenkettenfeldern nutzen `<aa-entity-picker>`.
- Tests: Browser 354/354, Python 707 bestanden. Echter 200-%-Zoom, Screenreader und reale HA-Oberfläche sind nicht geprüft.

## Praxisabnahme 1.6.19-rc.15 (2026-11-22)

- Benutzer-Praxistests (acht Szenarien, bestanden): Präsenzquellenerkennung und Bereichsstatus frei/belegt für die geprüften Szenarien, Fensterkontakt-Ausschluss, Entity-Picker, Formularlayout, Speichern und Neuladen. Das ist Benutzerfeedback, keine automatisierten Testergebnisse, und gilt nicht pauschal für alle Geräte oder Home-Assistant-Versionen.
- Automatisierte Prüfungen des veröffentlichten Stands: Python 709 bestanden, Browser 354 bestanden, Home Assistant stable erfolgreich.
- Beta-Prüfung: BLOCKED – TEST INFRASTRUCTURE INCOMPATIBILITY, nicht bestanden. Details in `docs/TESTING.md`.
- Offen: echter 200-%-Browserzoom, Screenreader, weitere Sensortypen, weitere Home-Assistant-Versionen.

## Prozent-Hysterese (Entscheidung 2026-11-22)

- Entscheidung DECIDED / CLOSED: Lichtschwelle T in lx, Hysterese H in Prozent (0 bis 200). Speicherung unverändert über `turn_on_below` und `turn_off_above`. Ersetzt die frühere absolute Festlegung in lx.
- Finalisiert (lokal, 2026-11-22, noch nicht committet): gültige Paare immer als Prozent; Legacy nur für ungültige Paare; exakte Werte bei unveränderten Feldern; Gleichheitssemantik an der Schwelle dokumentiert; ungenutzte Übersetzungsschlüssel entfernt. Prüfungen: Python 717 bestanden, Browser 367/367 bestanden.
- Vorher (überholt): Panel-Eingabe in Prozent mit Vorschau, Backend akzeptiert gleiche Grenzen (H = 0), Legacy-Anzeige für Paare, die eine Nachkommastelle nicht reproduziert. Prüfungen: Python 709 bestanden, Browser 364/364 bestanden.
- Für die Prozentdefinition gilt: jedes Paar mit T > 0 ist exakt als T und H darstellbar. Legacy-Anzeige greift deshalb nur bei Rundungsabweichung der Einnachkommastellen-Anzeige, nicht bei einer strengen Asymmetrie.

## Helligkeitsdiagnose (lokal, 2026-11-22, nicht committet)

- Drei getrennte Helligkeitsmechanismen: (1) Bereichsstatus hell/dunkel über `secondary_states.dark_entity`; ohne Entität gilt der Standard „dunkel“. (2) Automatischer Schwellensensor mit eigener Aggregationsschwelle und Hysterese. (3) Lichtautomatik mit globalem Helligkeitssensor und `turn_on_below` / `turn_off_above`. Die Mechanismen sind nicht verbunden.
- Korrigiert: Die Konsistenzprüfung in `dashboard.py` las `dark_entity` auf oberster Ebene und konnte nie auslösen. Jetzt derselbe Pfad wie die Bereichslogik (`secondary_states`).
- Diagnose im Dashboard: Bereichsdetail zeigt den Grund des Bereichsstatus (konfigurierte Entität, Standardannahme, Entität nicht gefunden, nicht verfügbar). Lichtdiagnose zeigt Präsenz, Helligkeitsquelle, Grenzen, den Übersteuerungszustand je Gruppe und die Gruppen des Steuerpfads mit Aktivierung und aufgelösten Mitgliedern.
- Schaltlogik, Präsenzlogik, Dedupe- und Übersteuerungsregeln sind unverändert.
- Die ursprünglichen Praxisprobleme (Bereich bleibt dunkel; Licht schaltet bei hell→dunkel nicht ein) sind **ungeklärt**. Ohne reale Diagnosedaten (siehe Konzept) ist die Ursache nicht bestätigt.
- Prüfungen: Python 738 bestanden; Browser 378/378 bestanden.

## Lichtsteuerung und eindeutige Gruppenzuordnung (Commit 76bd329, Release 1.7.0-rc.1 vorbereitet, 2026-11-24)

Commit `76bd329` enthält die Änderungen. Der Pre-Release `1.7.0-rc.1` ist vorbereitet (siehe CHANGELOG). Nicht in einer Home-Assistant-Instanz geprüft.

**Regeln**

- Eine physische Lampe gehört höchstens einer individuellen Lichtgruppe an (Deckenleuchten, Schlaflichter, Akzentlichter, Arbeitslichter).
- Eindeutig innerhalb einer Area und zwischen Areas, auch im GlobalEntry.
- Verschachtelte HA-Lichtgruppen werden zu ihren physischen Mitgliedern aufgelöst.
- Die ALL-Gruppe ist ausgenommen, sperrt nichts und schaltet nie automatisch EIN (nur CLEAR-AUS).
- Betroffene Gruppen werden bei einem Konflikt als Ganzes von automatischen Aktionen ausgenommen.

**Dashboard**

- Bereits einer anderen individuellen Gruppe zugeordnete Lampen sind nicht wählbar und nennen Gruppe und ggf. Area des Besitzers.
- Noch nicht gespeicherte Änderungen zählen sofort. Abbrechen ändert nichts.

**Serverseitige Validierung (verbindlich)**

- Options-Flow und Dashboard-Speichern (`adaptive_areas/update_area`) nutzen dieselbe Prüfung `light_group_ownership_problem` (`helpers/light_ownership_runtime.py`).
- Die Prüfung läuft nur, wenn Lichtgruppen gespeichert werden. Unbezogene Änderungen scheitern nicht an einer inzwischen unbekannten Lampe.
- Eine abgelehnte Speicherung lässt die bisherige gültige Konfiguration unverändert.
- Fehlerschlüssel sind je Besitzer-Gruppe (`light_ownership_conflict_overhead|sleep|accent|task`), zusätzlich `light_entity_unknown` und `light_group_unresolved`. Die Texte stehen in `strings.json`, `translations/{en,de}.json` (Options-Flow) und `dashboard_texts/{en,de}.json` (Panel) und nennen Lampe und Area über Platzhalter. Gruppennamen sind lokalisiert (Deutsch: Deckenleuchten, Schlaflichter, Akzentlichter, Arbeitslichter).
- Korrigiert in dieser Runde: Die Prüfung las GlobalEntry-Areas nicht (`light_group_configs_of_entry` übersprang den GlobalEntry). Dadurch wären Konflikte zwischen gespeicherten Areas weder beim Speichern noch zur Laufzeit gesehen worden.
- Ungültige Bestandskonfigurationen werden nicht automatisch umgeschrieben. Die Laufzeit blockiert betroffene Gruppen und meldet die Diagnose.

**Lichtsteuerung (Architektur)**

- Einheitlicher automatischer Gruppen-Entscheidungsweg: `transition_decision` bzw. `initial_decision` (`helpers/light_transition.py`) → Dispatch → `_async_group_command` → Ausführung.
- Policy-only-Pfad entfernt (Variante B, Phase 2): nur konfigurierte individuelle Lichtgruppen werden automatisch gesteuert. Ungruppierte Lampen werden nicht automatisch geschaltet.
- Eigenerkennung über Kontext ist Area-weit (`_light_group_own_contexts`), weil die ALL-Weiterleitung Untergruppen verändert.
- Keine Shadow-Simulation. Keine zusätzlichen Timer. Keine Retries (ein fehlgeschlagener Versuch wird für unveränderte Basis nicht wiederholt). Keine Deferred-Queue. Keine periodische Reconciliation. Keine Golden-Referenz.

**Prüfungen (lokal, 2026-11-24)**

- Python: 957 Tests bestanden, 0 fehlgeschlagen, 0 xfail, 0 Sammlungsfehler, keine Ausschlüsse.
- Browser-Harness `tests/frontend/run.mjs`: 387/387 bestanden, Exit 0.
- Ruff, Black und `git diff --check` ohne Befund. Frontend-Syntaxprüfung (`node --check`) bestanden.

**Offen**

- Reale Home-Assistant-Prüfung (Oberfläche, Fehlertexte im Options-Flow, Reload) ist nicht durchgeführt. Der Browser-Harness prüft das Panel gegen Fixtures, nicht gegen eine laufende Instanz.
- Die Darstellung der Platzhalter im Home-Assistant-Options-Flow ist nicht in einer Instanz verifiziert.
- Das Panel übersetzt Fehlercodes über `_errorText`; diese Übersetzung ist nicht im Browser-Harness abgedeckt.
- Konfigurationen mit Doppelzuordnung aus früheren Ständen werden nicht bereinigt; sie werden nur als Laufzeit-Diagnose gemeldet.
- Graphify-Graph ist aktualisiert (Working Tree, nur Code). Dokumentation und Bilder sind nicht semantisch erfasst.

## Light control and correction block (release candidate 1.7.0-rc.1, working tree)

- Native group path: the Area decides when a configured light group switches (ON, OFF, NO_ACTION). Each automatic decision sends at most one service call to the group entity; Home Assistant forwards it to the lamps. The 1.6.18 time-based grace period is not restored; own calls are recognised by request context (`light_origin`).
- Explicit group membership (B01): a configured, existing light is a group member even when the HA-Area lookup does not find it (`_configured_group_lights` in `light.py`). An explicit exclusion (`exclude_entities`) still wins. Ownership is exclusive across Areas.
- Exclusive ownership is Area-wide (B01): a lamp that an active automatic group of any Area owns is controlled only by that group (`light_ownership_runtime.py`).
- Manual override (B02, binding decision of Phase 3): an override is an external intervention in the automatic control. It is not proof of a human action. Commands of the Area's own automation (group call, native forwarding, automatic ALL-OFF), initialisation, restoration, recovery from unavailable, entity outage and unchanged state reports never set it. A relevant external change in an occupied Area sets it (user, physical switch, other automation, unknown origin). An external ON is never read as an OFF wish. Tests: `test_light_manual_override_origin.py`, `test_light_coordination_regression.py` (unavailable recovery, foreign ON, unchanged report).
- Origin registry (Phase 3): `helpers/light_origin.py` keeps the Context ids of automatic group calls only, bounded to the newest 256 entries (FIFO). Theoretical risk: more than 256 further group calls in one Area while a call is still in flight would drop it from the registry. Not observed; no extra registry or time window is added (`test_light_origin_registry.py`).
- Light diagnosis (D07): the runtime status has a `control_path` block (group entities with activation, configured and resolved members, ownership block). The panel shows it. Ungrouped lamps are not listed as a control path.
- Area brightness sensor (D01): the Area property `area_illuminance_sensor` (numeric lux sensor, device class illuminance or unit lx, domain sensor) is the first source of the Area brightness and of the Light decision. Priority: the Area sensor, then the global light sensor, then UNKNOWN. A configured but unavailable Area sensor is UNKNOWN and never falls back to the global sensor. The Dark state is derived from the numeric value and the Light limits (`helpers/brightness.py`). The binary secondary entity `dark_entity` is no longer a source: it is accepted and ignored, never converted to a lux sensor. Schema: one optional additive key; no schema version change, no migration. Validation on save refuses binary and non-illuminance entities.
- Area form (D02, D03): the room-climate (`environment`) and climate-control sections are rendered always and shown or hidden from the local draft at once. No automatic save. Entries are kept in the DOM while a section is hidden.
- Defaults (D04 to D06): presence domains `binary_sensor` and `media_player`; device classes `motion` and `occupancy` (the former default also included `presence`); release time 1 minute (stored in minutes).
- Known open items: the device-class selector does not yet use the same component as the domain selector and has no shared error message below both (D05 UI). A feature that is disabled and then saved loses its stored configuration, as before; keeping it needs a storage decision (D02). Nested HA light groups and ownership conflicts between Areas are covered by existing tests but not by new ones. The Area brightness sensor is not in the Options Flow (the dashboard edits it); the Options Flow secondary-states step no longer offers the dark entity.
- Verification (earlier state): backend 980 passed, coverage 91 % (8701 statements); browser harness 411/411; ruff, black, `git diff --check` and pre-commit passed.
- Policy-only: removed in Phase 2 (Variante B). No automatic default group exists. Ungrouped lamps are never switched automatically; manual operation is unchanged.

## Final state of the correction block (1.7.0-rc.1, working tree, not committed)

- D01 (final): the Area property `area_illuminance_sensor` is the only configuration of the Area brightness sensor. Dashboard, Options Flow and the save validation use the same check (`area_config.illuminance_sensor_error`): domain sensor, device class illuminance or unit lx; binary entities are refused; only a changed value is checked, so a stored sensor that is temporarily unavailable never blocks other saves. Repairs use the category `area_illuminance`; the ignored legacy `dark_entity` is never reported. The Dark state and the Light decision read the same source. Without a configured Area sensor the global light sensor is used; without any sensor the state is UNKNOWN.
- Brightness limits (2.4): the Dark and Bright classification uses the Light limits also while the Light feature is disabled: the enabled configuration, otherwise the parked one (D02). A missing limit configuration stays UNKNOWN. This is a decision to review: the limits are an Area brightness input, not light control.
- D02 (storage decision, approved): `retained_features` holds the configuration of disabled features. Disabling moves the configuration there; enabling again with an empty configuration restores it; a submitted configuration replaces it. Enabled features stay in `features` and runtime consumers are unchanged. Additive key, no schema version change, no migration. Tests: `test_area_retained_features.py`.
- D05: the device-class selector uses the same checkbox dropdown as the presence domains, with its own choices (motion, occupancy, presence, moving). One shared hint sits below both dropdowns. Defaults: domains binary_sensor and media_player; device classes motion and occupancy.
- B01: a nested native light group that would switch an excluded lamp is not controlled as a whole and is refused at save (`excluded_members_by_group`). Tests: `test_light_nested_groups.py`. Cross-Area ALL: the ALL group of an Area never contains a lamp that another Area's group owns, also through a full occupation and CLEAR cycle (`test_light_cross_area_policy.py`).
- B02: the origin of an automatic call is its registration in the request registry; a user context is never registered. A user switching the member lamp is a manual override; the ALL group's automatic OFF at CLEAR is not (`test_light_manual_override_origin.py`).
- Verification: backend 996 passed (last full run, before the final frontend run), coverage 91 % (8787 statements). Ruff, Black, `git diff --check` and pre-commit passed. The browser harness last passed 416/416 after the D05 change. A later attempt to re-run it hung in the local headless Chrome and could not be completed in this session; a re-run is required before commit.
- Open: the Options Flow does not offer the D02 retained configuration of disabled features in a separate view; the dashboard is the editor. The D02 browser persistence check (save, reopen, reload) is not yet in the harness; the backend checks cover it.
- Policy-only: removed in Phase 2 (Variante B). Open architecture point: the context simplification (Phase 3).

- Brightness classification (final decision): see `docs/DECISIONS.md`, section "Brightness classification (final)". No default limits exist; without configured limits the state is UNKNOWN.

- Releases are agent-controlled and stable only; process and guards: [RELEASING.md](../RELEASING.md).
