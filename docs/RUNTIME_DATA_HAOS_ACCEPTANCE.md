# Runtime Data and lifecycle: practical acceptance checklist (real Home Assistant OS)

Status: prepared, **NOT TESTED**. No check below counts as passed. Fill the *Actual*, *Result*
(PASS, FAIL, BLOCKED or NOT TESTED) and *Notes and log lines* columns during the test.

Scope: the move of the per-entry state to `ConfigEntry.runtime_data`, the setup rollback, the release
of an entry whose unload failed, and the behaviour that must stay unchanged (shared lamps, overrides,
panel, stores). The later type-only changes (strict typing; no intended behaviour change) touch the panel DTOs, the WebSocket
API, presence, switch and climate code; scenarios 13, 18, 20 and 23 cover them. Further checks: [RC19_PRACTICAL_TEST_PLAN.md](RC19_PRACTICAL_TEST_PLAN.md),
[PR18_PRACTICAL_TEST_PLAN.md](PR18_PRACTICAL_TEST_PLAN.md) and
[AREA_ASSIGNMENT_PRACTICAL_TEST_PLAN.md](AREA_ASSIGNMENT_PRACTICAL_TEST_PLAN.md).

## Test environment (2026-12-07)

Every scenario of this revision is **NOT TESTED**; the automated suites (Python, browser harness, cold start) do not
replace them. The test instance must be explicitly authorised for each run; never use a production instance. Code
changes after the reference commit below need a new digest and new per-file list. Install exactly the version under test (a GitHub pre-release, never a manual branch install) and
record its tag and commit. Where the type-only changes need a specific look on a real system:

- scenario 16 and 17 (manual switching; `origin_event` of every light group state event, no `AssertionError` in the log),
- scenarios 9, 11 and 13 (reload and failed setup; the brightness tracker of an Area starts fresh after a reload),
- scenarios 13 (future, Meta Areas) and 20 (the panel).

## Two models, kept apart

- **Current behaviour (GlobalEntry):** one config entry holds every Area; Areas are created and removed in the
  panel. Scenarios 5 to 9 and 11 to 23 test this model.
- **Historic legacy entries (one per Area):** only for the migration path, scenarios 3, 4 and 10. `1.7.0-rc.19` and
  later cannot create them. Create them with `1.6.18` (remove an empty GlobalEntry first, copy 1.6.18, create the
  entries, copy the old state back, restart).

Earlier runs are recorded separately and are not changed by this template: a first acceptance on 2026-12-07 with commit
`123fc7f`, and a later partial retest (cleaning tracker, device registry) with commit `6f322d6`. This template carries
no results from them. A scenario that was BLOCKED there stays BLOCKED in that record.

## Terms that must not be mixed

| Term | Meaning here | Scenarios |
| --- | --- | --- |
| Historic legacy migration | Old one-entry-per-Area setup and its one-way move to the GlobalEntry | 3, 4, 10 |
| Current GlobalEntry model | One entry, Areas managed in the panel | 5-9, 14-19, 21-23 |
| Meta Area management | **Future implementation**, not part of the reference commit (pull request #54, not merged) | 13, Meta clause of 8 |
| Reload | The entry is unloaded and set up again; Home Assistant keeps running | 9, 11, 13, 20a, 21, 22 |
| Restart | Home Assistant stops without unloading entries and starts again | 1, 2, 21, 22, 23 |
| Setup error | Setting up the entry raises; nothing half-loaded may remain | 11 |
| Failed unload | A platform refuses to unload; the entry needs a restart | 12 |
| Removing the integration | The GlobalEntry itself is deleted, not a single Area | 20b |

## Setting up a separate test instance (short guide)

Use a second Home Assistant OS installation (a virtual machine or a spare device), never the production
instance. Install Home Assistant OS from the official image, create a user, restore nothing from production, add
the test devices as helpers or template entities if no hardware is at hand, install HACS, then install the
state under test as described in "Installing and verifying the exact code". Take a full backup before
the first scenario. This guide does not replace the checklist below.

## Prerequisites

The practical acceptance can start without further planning once all of these exist:

1. An explicitly authorised separate Home Assistant OS test instance (virtual machine or spare device) with
   permission to install, configure and restart it. Never the production instance.
2. A full backup of that instance and a way to restore it; its Home Assistant version at or above the declared
   minimum (`hacs.json`), and one run on the minimum if it can be installed.
3. The code under test, installed as described in "Installing and verifying the exact code", with commit and file digest recorded.
4. Test entities that switch no production actuator: two interior Areas sharing one lamp, one motion sensor per
   Area, a floor, a media player, a switch for a switch group, a door sensor (helpers or template entities are enough).
5. A person who runs the scenarios and records Actual, Result and log lines for each.

Result values: **PASS**, **FAIL**, **BLOCKED** (cannot be provoked or a prerequisite is missing; say which) and
**NOT TESTED** (not carried out yet). Only a scenario carried out on a real Home Assistant OS instance can be
PASS or FAIL; an automated pytest, browser or CI result is never a PASS here.

## Reference state for the acceptance (no tag)

Commit `6f322d66d4b113e6a9c0f01de1dbf4c1d1b36bcb` of `main` (later documentation-only commits do not change the product
code); latest published version `1.7.0-rc.19`; declared minimum Home Assistant 2026.8.0. This is a reference, not a
lock: a change of `custom_components/` needs a new digest, per-file list and reference. Meta Area management is not
part of it; scenario 13 can only run on a later reference that contains it. Record the commit that is really installed
before scenario 1. Known risks that the scenarios should look at: entities running briefly after a failed unload (12),
FCFS and reload-carry state kept in `hass.data` (9, 14, 15), Home Assistant releases between 2026.8.0 and the current
stable release not tested one by one, no beta compatibility claimed.

## Installing and verifying the exact code

The published `1.7.0-rc.19` does **not** contain the runtime-data and strict-typing work (many files of
`custom_components/` differ from it), and `manifest.json` still says `1.7.0-rc.19` on `main`. A shown version string
therefore proves nothing; the code is identified by its commit and by a file digest. Two states are kept apart:

| State | Source | Git tree of `custom_components/adaptive_areas` | Files | Digest | Per-file list |
| --- | --- | --- | --- | --- | --- |
| **New** (reference) | commit `6f322d66d4b113e6a9c0f01de1dbf4c1d1b36bcb` | `e0ce3627a9accaff53697c5fe947fd153ffc33b0` | 82 | `2211dc86cdba26ff822d0ef21eec8e94cbe99e3f1f0b19dded86244f857c79be` | [reference-6f322d6.sha256](acceptance-digests/reference-6f322d6.sha256) |
| **Old** (what the tag contains) | tag `1.7.0-rc.19` | `eed16e0efba767e3672d67c9da58286e3baede3c` | 80 | `aed81964cda3f469a1861951c26b2a3b8c58c7602ba1a211c534b50a9339e0b3` | [published-1.7.0-rc.19.sha256](acceptance-digests/published-1.7.0-rc.19.sha256) |

The old row is what a clean HACS install of the tag would give. It is **not** a promise about the test instance: the
old state on the instance is whatever is installed there, so measure it with the command below **before** the
update and record source, version, digest, file count and the time of backup 1. That measured value, not the table,
is the target after a restore. Never use the digest of the new state as the target after restoring backup 1.

### Digest algorithm (exact)

- Root: the directory `custom_components/adaptive_areas` (`/config/custom_components/adaptive_areas` on the instance);
  run the command from inside it.
- Included: regular files (`find -type f`), hidden files included; symbolic links are not followed or listed.
  Excluded: `*.pyc` and everything below a `__pycache__` directory (Python writes them at run time).
- Paths: relative, with the `./` prefix and `/` separators; the file names of the product are ASCII without spaces.
- Order: byte order of the path (`LC_ALL=C sort`).
- One line per file: the 64 hexadecimal characters of the SHA-256 of the file content, two spaces, the path, LF.
- Digest: SHA-256 of that list (UTF-8, LF line ends; the line ends of the files are LF, `.gitattributes`).
- Added or missing files change the file count and the digest; the per-file list shows which.

```
cd /config/custom_components/adaptive_areas || exit 1
find . -type f ! -name '*.pyc' ! -path '*/__pycache__/*' | LC_ALL=C sort | xargs sha256sum > /tmp/aa-files.txt
wc -l < /tmp/aa-files.txt        # number of files
sha256sum < /tmp/aa-files.txt    # the digest (first field)
diff /tmp/aa-files.txt <per-file list of the expected state>   # only when the digest differs
```

The method was verified on macOS (2026-12-07) with three independent implementations that gave the same value: the system `sha256sum`, `shasum -a 256` and a Python script of the same rules; a working tree with
`__pycache__` directories gives the same digest. Not verified: GNU or busybox `sha256sum` (no Linux environment was
available); the format is identical, but a result that differs on the instance with an unchanged file set is a
**fault of the method**: compare the per-file list, do not change the code, and record it. A failed comparison blocks
the start of the acceptance. Never delete or overwrite files because a digest differs.

### Ways to get the new code onto the test instance

Verified against the HACS source (2026-12-07):

| Way | Status |
| --- | --- |
| HACS, a commit SHA as the version | **Not supported.** HACS treats every version except the default branch as a release tag (`tags/<value>`, then a fallback to branch heads); a SHA is not resolved. |
| HACS, default branch (`main`) | Downloads the head of `main` at download time, not a pinned commit. Whether the Redownload dialog of the installed HACS offers it was not verified; use it only if it does and the digest matches. |
| HACS, the latest pre-release | Policy-conforming, but it is the old code until a new pre-release (the next RC) is prepared and published; that needs a separate, explicit release order. |
| Copy the files of the commit onto the **test instance** | Works without publishing anything (below). |

Recommended: the copy for the first practical check of this commit; the next RC pre-release through HACS for the
final acceptance that precedes a publication (project rule: acceptance states are pre-releases). Never install a
development state by hand on any instance but the explicitly authorised test instance.

Copy procedure (only on the authorised test instance):

1. Development machine: `git archive --format=zip -o aa-test.zip 6f322d66d4b113e6a9c0f01de1dbf4c1d1b36bcb custom_components/adaptive_areas`.
   List it with `unzip -l aa-test.zip` (82 files below `custom_components/adaptive_areas/`) and keep it local: do not
   commit, upload or attach it.
2. Test instance, after backup 1 and its restore test: keep a copy of the old state outside the integration folder
   (`cp -a /config/custom_components/adaptive_areas /config/aa-old-state`) and measure its digest (above).
3. Remove `/config/custom_components/adaptive_areas` completely (no stale files), unzip into `/config`, restart
   Home Assistant.
4. Measure the digest of the installed directory: it must equal the new row, 82 files, no `diff` output. Otherwise do
   not start.
5. HACS still records `1.7.0-rc.19` as installed (`.storage` of HACS); do not use its update button during the
   acceptance. Scenario 1 is then carried out by file copy, not through HACS: write that into its notes. The HACS
   update path itself stays untested.

Also record the Home Assistant version (at least 2026.8.0) and the date next to the digests in the result section.

## Test entities (all can be virtual)

No physical device is required except where noted. Use helpers, template entities or the `demo` integration on the
test instance only.

| Entity | Use | Scenarios |
| --- | --- | --- |
| Areas A (kitchen), B (living room), later C; floor "Test floor" with A and B | membership, floor and Meta Areas | 1-5, 8, 13 |
| One template light (e.g. backed by an `input_boolean`) in the HA area of A, used by light groups of A and B | shared lamp, FCFS, ALL, manual override | 9, 14-17 |
| Two motion sensors (`input_boolean` + template `binary_sensor`, device class motion), one per Area | presence | every presence scenario, e.g. 5, 6, 9, 13-15, 19, 23 |
| One door sensor (template `binary_sensor`, device class door) | Wasp in a Box | 19 |
| One media player (`demo` or template) | optional presence source; no scenario depends on it | none |
| One switch (template switch) as control switch of a switch group | switch group | 18 |
| A sensor with energy device class and stored values (`input_number` behind a template sensor), Area Climate or energy aggregation enabled | energy values | 21 |
| Cleaning Tracker enabled on one Area, driven by the motion sensors | cleaning store | 22 |
| A second sensor in a second HA area (move it in the Settings) | registry changes | 6, 7 |
| Legacy entries for A and B and one extra entry D, created with `1.6.18` **before** the update (see "Two models") | legacy, migration, delete | 3, 4, 10 |
| A platform that raises on unload | failed unload; probably only by a patched test copy, else BLOCKED with that reason | 12 |

Physical hardware is needed for none of the scenarios. 11, 12 and 20b need an approval and 13 a reference with Meta
Area management (future implementation); without them they are BLOCKED.

## Order and dependencies

Checked against the scenario text above. Three points follow from it and change the plain table order:

- Scenario 10 deletes a legacy entry and 4 migrates the legacy entries: 10 runs on the extra entry D **before** 4.
- Scenario 13 removes C, but 8 already removed it: recreate C first. It tests a future implementation: on a
  reference without Meta Area management it is BLOCKED unless migrated Meta Areas are present.
- Scenario 20b removes the only entry: it runs last, with its own approval, and the backup is restored afterwards.
- Scenario 12 removes the entry that it unloads; 23 compares the state after 1 to 22. So 12 runs **after** 23, then
  the instance is restored.

1. Set up the entities and the legacy entries (A, B and the extra D) on the **old** state. Measure the old digest.
   Backup 1; **restore it once** and measure the digest again: it must equal the value just measured.
2. Install the new code (copy), measure the new digest: scenarios 1, 2, 3.
3. Scenario 10 on entry D.
4. Backup 2, then scenario 4 (one-way). Then 5, then 8 (5 creates C).
5. Scenarios 6, 7, 9, 11, 13 (recreate C first), 14 to 22 in table order, each returning to its initial state.
6. Scenario 23 (final restart, 10 minutes).
7. Scenario 12 and then 20b (each only with approval), then restore backup 1 and measure the digest: it must equal the **old** value of step 1.
After a critical FAIL stop destructive scenarios; restore backup 2 (or 1) and note which scenarios were not run.

### Scenario 12

The unload of a platform can only be made to fail by changing the code: the failing return of
`async_unload_platforms` is only reachable in the automated tests (they patch it). No supported way exists on a
running instance. Therefore the status stays **NOT TESTED** (or BLOCKED once the instance exists and the way is
refused) unless the owner of the test instance explicitly approves a patched copy: only on the isolated instance;
keep the original directory (`aa-old-state` style copy of the new state), describe the patch in the notes, restore
the original and measure the new digest again afterwards. Without that approval do not force it.

## Backup and restore

Restore is **proven by measurement, not assumed.** A Home Assistant backup contains the configuration folder only if
that part is selected, and what a restore puts back (the `custom_components` folder, HACS state under `.storage`)
was not verified here. So:

- Backup 1 before the update (full, including the Home Assistant configuration), backup 2 before the migration, both
  of the **test instance**, with the digest of the installed integration noted at the time.
- Restore backup 1 once **before scenario 1** and measure: digest, file count and HACS state must equal what was
  noted. If the integration files are not restored, the restore path is not proven: add the copy `aa-old-state` as the
  restore of the files (delete the folder, copy it back) and measure again; record which way worked.
- After every restore: integrity check against the **state that belongs to that backup** (old after backup 1, new
  after backup 2), then start, then check the log for Adaptive Areas errors.
- After the last scenario: restore backup 1, measure and compare with the old value of step 1. Save diagnostics, the
  Area configuration and the log excerpt before any restore. A backup that was merely created is not a restore path.

## Preparation

1. Use a **separate test instance** with at least: two interior Areas (A: kitchen, B: living room) that share one
   lamp, one motion sensor per Area, a floor with both Areas, a media player, a switch for a switch group.
2. Full backup. Record Home Assistant version, installed Adaptive Areas version, tester and date.
3. Before the update: diagnostics export, a note of every Area configuration and the stored energy values.
4. Enable debug logging for `custom_components.adaptive_areas` for the whole session.
5. After each scenario return to its initial state before the next one; scenarios 4 and 10 cannot be undone in the
   UI, so restore the backup afterwards. Stop further destructive scenarios after a critical FAIL.
6. Never edit `.storage` by hand. If a fault occurs, first save diagnostics, the Area configuration and the logbook.

Log source on Home Assistant OS: Settings, System, Logs, or the API `/api/hassio/core/logs/latest`
(`/api/error_log` does not exist there).

Log lines to look for in every scenario: `Traceback`, `cleanup of`, `after setup error`,
`platform unload failed`, `Lingering`, `already unloaded`, `runtime data`.

## Checks

Failure injection (11, 12) uses a patched copy on the test instance only, switched by a marker file, never
committed, and only with explicit approval; restore the original files and compare the digest afterwards.

| ID | Initial state | Steps | Expected | Actual | Result | Notes and log lines |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Previous version installed, Areas working | Update through HACS, restart Home Assistant | Entry loads once; all entities of A and B present with the same entity IDs; no repair issue appears | | NOT TESTED | |
| 2 | Version installed | Restart Home Assistant (Settings, System, Restart) | Every Area is back within a minute; no `Traceback`; no duplicate entities | | NOT TESTED | |
| 3 | At least one legacy (single-Area) entry | Restart, open its entities and the options flow | Entry loads; options flow shows the Area's settings | | NOT TESTED | |
| 4 | Legacy entries for A and B | Start the migration to the GlobalEntry from the repair (or the panel) | One container entry with both Areas; entity and unique IDs unchanged; stored settings unchanged | | NOT TESTED | |
| 5 | GlobalEntry loaded | Create a new Area C in the panel; save | C loads once without reloading A or B twice; its entities appear | | NOT TESTED | |
| 6 | Area A has a motion sensor in its HA area | Change the HA area of the sensor to B; wait for the reload | Only B becomes occupied by that sensor; one reload, no second one | | NOT TESTED | |
| 7 | A device with entities in A | Move the device to B (Settings, Devices) | Its entities belong to B after the reload; HA area assignment unchanged apart from the move | | NOT TESTED | |
| 8 | C exists | Remove C in the panel | C and its entities disappear; A and B keep running. Future implementation (or migrated Meta Areas only): Meta Areas no longer list C | | NOT TESTED | |
| 9 | A occupied, lamp on | Reload the GlobalEntry (Settings, Devices and services, Reload) | Lamp does not flicker; no extra switch command; the state returns | | NOT TESTED | |
| 10 | Legacy entry for a test Area | Delete the entry (Delete) | Its Areas, timers and listeners are gone; repair issues of the entry are gone; other Areas unaffected; no `Traceback` | | NOT TESTED | |
| 11 | GlobalEntry loaded; approved test patch | Set the marker, reload, remove the marker, reload | Setup error; no half-loaded Areas, light groups or timers; no lamp switches; the second reload restores the same entity IDs | | NOT TESTED | |
| 12 | GlobalEntry loaded; approved test patch | Set the marker, reload, then delete the entry and restart | *Failed to unload*; restart requested; no unexpected switching; removal releases the Areas once; no second unload | | NOT TESTED | |
| 13 | **Future implementation.** Meta Areas (interior, global, floor) in the GlobalEntry | Occupy A, then B; reload; add and remove C | Aggregated presence and the `areas` attribute follow the changes; no stale Area; stable order | | NOT TESTED | |
| 14 | A and B share one lamp in light groups | Occupy A then B | A switches the lamp on; B causes no command | | NOT TESTED | |
| 15 | As 14, light group states `occupied` and a second state with logic `all` | Meet one state only, then both; free A, then B | No ON until all states are met; the lamp stays on until the last Area leaves; then one OFF | | NOT TESTED | |
| 16 | Lamp on by automation, Areas occupied | Switch it off by hand, then on by hand | Each manual on/off starts an override for the occupied Areas that use the lamp; automation does not undo it | | NOT TESTED | |
| 17 | Lamp on by automation | Change only brightness and colour by hand | No override starts | | NOT TESTED | |
| 18 | Switch group configured and its control switch on | Occupy and clear the Area; reload | The switch follows the group once; nothing switches during the reload | | NOT TESTED | |
| 19 | Wasp in a Box configured with a door sensor | Enter, close the door, stay still | Presence stays while the door is closed; ends after the door opens and the delay | | NOT TESTED | |
| 20a | Panel open in a browser | Reload; add and remove an Area | The panel refreshes by itself; no console error; no stale Area | | NOT TESTED | |
| 20b | Panel open; restorable state; approval | Remove the integration | No console error, no stale Area; record whether the sidebar panel stays until a restart | | NOT TESTED | |
| 21 | Area Climate or energy aggregation with stored values | Note the stored energy values; reload; restart Home Assistant | Values return; nothing is reset; no store is deleted | | NOT TESTED | |
| 22 | Cleaning Tracker enabled | Keep the Area occupied for 10 minutes; reload; restart while occupied | Values are at most 60 s old; no time is counted twice; the running session survives the restart; no device is switched | | NOT TESTED | |
| 23 | After scenarios 1 to 22 | Restart once more; observe for at least 10 full minutes and record start and end time | Same entities and states over the whole window (a shorter observation is at most a restricted PASS); no repeated reload; no new repair issue; no `Traceback` | | NOT TESTED | |

## After the test

Restore the initial state: restore the backup taken before scenario 1 (or remove the test Areas, entities and the
installed version), then confirm that the test instance starts without Adaptive Areas errors in the log.

Record the overall result here: **NOT TESTED** (no scenario of this revision carried out). A single FAIL blocks the claim "accepted on Home Assistant OS"; save
the diagnostics and the log excerpt with the scenario ID before changing anything.
