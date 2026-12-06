# Runtime Data and lifecycle: practical acceptance checklist (real Home Assistant OS)

Status: prepared, **NOT TESTED**. No check below counts as passed. Fill the *Actual*, *Result*
(PASS, FAIL, BLOCKED or NOT TESTED) and *Notes and log lines* columns during the test.

Scope: the move of the per-entry state to `ConfigEntry.runtime_data`, the setup rollback, the release
of an entry whose unload failed, and the behaviour that must stay unchanged (shared lamps, overrides,
panel, stores). The later type-only changes (strict typing; no intended behaviour change) touch the panel DTOs, the WebSocket
API, presence, switch and climate code; scenarios 13, 18, 20 and 23 cover them. Further checks: [RC19_PRACTICAL_TEST_PLAN.md](RC19_PRACTICAL_TEST_PLAN.md),
[PR18_PRACTICAL_TEST_PLAN.md](PR18_PRACTICAL_TEST_PLAN.md) and
[AREA_ASSIGNMENT_PRACTICAL_TEST_PLAN.md](AREA_ASSIGNMENT_PRACTICAL_TEST_PLAN.md).

## Test environment (2026-12-06)

No Home Assistant OS test instance has been authorised for this task, and no production instance was touched.
All 23 scenarios are therefore **NOT TESTED**; the automated suites (Python, browser harness, cold start) do not
replace them. Install exactly the version under test (a GitHub pre-release, never a manual branch install) and
record its tag and commit. Where the type-only changes need a specific look on a real system:

- scenario 16 and 17 (manual switching; `origin_event` of every light group state event, no `AssertionError` in the log),
- scenarios 9, 11 and 13 (reload and failed setup; the brightness tracker of an Area starts fresh after a reload),
- scenarios 13 and 20 (Meta Areas, their children and the panel).

## Setting up a separate test instance (short guide)

Use a second Home Assistant OS installation (a virtual machine or a spare device), never the production
instance. Install Home Assistant OS from the official image, create a user, restore nothing from production, add
the test devices as helpers or template entities if no hardware is at hand, install HACS, then install the
pre-release under test through HACS (Redownload with the version, no branch install). Take a full backup before
the first scenario. This guide does not replace the checklist below.

## Prerequisites still needed (status 2026-12-06: none of them met)

The practical acceptance can start without further planning once all of these exist:

1. An explicitly authorised separate Home Assistant OS test instance (virtual machine or spare device) with
   permission to install, configure and restart it. Never the production instance.
2. A full backup of that instance and a way to restore it; its Home Assistant version at or above the declared
   minimum (`hacs.json`), and one run on the minimum if it can be installed.
3. The pre-release under test, installed through HACS, with tag and commit recorded.
4. Test entities that switch no production actuator: two interior Areas sharing one lamp, one motion sensor per
   Area, a floor, a media player, a switch for a switch group, a door sensor (helpers or template entities are enough).
5. A person who runs the scenarios and records Actual, Result and log lines for each.

Result values: **PASS**, **FAIL**, **BLOCKED** (cannot be provoked or a prerequisite is missing; say which) and
**NOT TESTED** (not carried out yet). Only a scenario carried out on a real Home Assistant OS instance can be
PASS or FAIL; an automated pytest, browser or CI result is never a PASS here.

## Reference state for the acceptance (development freeze, no tag)

Product code of `main` at commit `60e631acc6da7249058158fe5df0c820346ea2bb` (later documentation-only commits do not
change it); latest published version `1.7.0-rc.19`; declared minimum Home Assistant 2026.8.0. At that commit the
stable and the minimum-release CI, `mypy --strict` (0 errors in 61 modules), HACS, Hassfest and the Graphify snapshot
(260 source files) were green. This is a reference, not a lock: no new features or large refactorings start, a
critical fix stays possible and is then added to the acceptance. Record the pre-release tag and commit that is
really installed before scenario 1. Known risks that the scenarios should look at: entities running briefly after a
failed unload (12), FCFS and reload-carry state kept in `hass.data` (9, 14, 15), Home Assistant releases between
2026.8.0 and 2026.10.4 not tested one by one, no beta compatibility claimed.

## Preparation

1. Use a **separate test instance** with at least: two interior Areas (A: kitchen, B: living room) that share one
   lamp, one motion sensor per Area, a floor with both Areas, a media player, a switch for a switch group.
2. Full backup. Record Home Assistant version, installed Adaptive Areas version, tester and date.
3. Before the update: diagnostics export, a note of every Area configuration and the stored energy values.
4. Enable debug logging for `custom_components.adaptive_areas` for the whole session.
5. After each scenario return to its initial state before the next one; scenarios 4 and 10 cannot be undone in the
   UI, so restore the backup afterwards. Stop further destructive scenarios after a critical FAIL.
6. Never edit `.storage` by hand. If a fault occurs, first save diagnostics, the Area configuration and the logbook.

Log lines to look for in every scenario (Settings, System, Logs): `Traceback`, `cleanup of`, `after setup error`,
`platform unload failed`, `Lingering`, `already unloaded`, `runtime data`.

## Checks

| ID | Initial state | Steps | Expected | Actual | Result | Notes and log lines |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Previous version installed, Areas working | Update through HACS, restart Home Assistant | Entry loads once; all entities of A and B present with the same entity IDs; no repair issue appears | | NOT TESTED | |
| 2 | Version installed | Restart Home Assistant (Settings, System, Restart) | Every Area is back within a minute; no `Traceback`; no duplicate entities | | NOT TESTED | |
| 3 | At least one legacy (single-Area) entry | Restart, open its entities and the options flow | Entry loads; options flow shows the Area's settings | | NOT TESTED | |
| 4 | Legacy entries for A and B | Start the migration to the GlobalEntry from the repair (or the panel) | One container entry with both Areas; entity and unique IDs unchanged; stored settings unchanged | | NOT TESTED | |
| 5 | GlobalEntry loaded | Create a new Area C in the panel; save | C loads once without reloading A or B twice; its entities appear | | NOT TESTED | |
| 6 | Area A has a motion sensor in its HA area | Change the HA area of the sensor to B; wait for the reload | Only B becomes occupied by that sensor; one reload, no second one | | NOT TESTED | |
| 7 | A device with entities in A | Move the device to B (Settings, Devices) | Its entities belong to B after the reload; HA area assignment unchanged apart from the move | | NOT TESTED | |
| 8 | C exists | Remove C in the panel | C and its entities disappear; A and B keep running; Meta Areas no longer list C | | NOT TESTED | |
| 9 | A occupied, lamp on | Reload A (Settings, Devices and services, Reload) | Lamp does not flicker; no extra switch command; the state returns | | NOT TESTED | |
| 10 | Legacy entry for a test Area | Delete the entry (Delete) | Its Areas, timers and listeners are gone; repair issues of the entry are gone; other Areas unaffected; no `Traceback` | | NOT TESTED | |
| 11 | GlobalEntry loaded | Provoke a failed setup (for example rename the backing HA area during a reload, or disable a source integration) and reload | Entry shows setup error; no half-loaded Areas, no leftover light groups or timers; the next reload after the cause is fixed loads normally | | NOT TESTED | |
| 12 | Entry whose platform unload can fail (rare; skip if it cannot be provoked) | Unload the entry with a platform that raises | Entry in *failed to unload*; Home Assistant asks for a restart; removing the entry releases its Areas once; no second unload attempt | | NOT TESTED | |
| 13 | Meta Areas (interior, global, floor) | Occupy A, then B; reload A; remove C | Aggregated presence and the `areas` attribute follow the changes; no stale Area in the list; stable order | | NOT TESTED | |
| 14 | A and B share one lamp in light groups | Occupy A then B | A switches the lamp on; B causes no command | | NOT TESTED | |
| 15 | As 14 with the ALL condition configured | Free A, then B | The lamp stays on until the last Area leaves; then it goes off once | | NOT TESTED | |
| 16 | Lamp on by automation | Switch it off by hand, then on by hand | Each manual on/off starts an override for the Areas that use the lamp; automation does not undo it | | NOT TESTED | |
| 17 | Lamp on by automation | Change only brightness and colour by hand | No override starts | | NOT TESTED | |
| 18 | Switch group configured and its control switch on | Occupy and clear the Area; reload | The switch follows the group once; nothing switches during the reload | | NOT TESTED | |
| 19 | Wasp in a Box configured with a door sensor | Enter, close the door, stay still | Presence stays while the door is closed; ends after the door opens and the delay | | NOT TESTED | |
| 20 | Panel open in a browser | Reload an Area, add and remove an Area, remove an entry | The panel refreshes by itself after each change; no console error; no stale Area | | NOT TESTED | |
| 21 | Area Climate or energy aggregation with stored values | Note the stored energy values; reload; restart Home Assistant | Values return; nothing is reset; no store is deleted | | NOT TESTED | |
| 22 | Cleaning Tracker enabled | Let it score, reload, restart | Score and due state return; the tracker switches no device | | NOT TESTED | |
| 23 | After scenarios 1 to 22 | Restart Home Assistant once more; leave it 10 minutes | Same entities and states as before; no repeated reload; no new repair issue; no `Traceback` | | NOT TESTED | |

## After the test

Restore the initial state: restore the backup taken before scenario 1 (or remove the test Areas, entities and the
installed version), then confirm that the test instance starts without Adaptive Areas errors in the log.

Record the overall result here: **NOT TESTED** (0 of 23 scenarios carried out). A single FAIL blocks the claim "accepted on Home Assistant OS"; save
the diagnostics and the log excerpt with the scenario ID before changing anything.
