# Current state

What is true of `main` today. History with dates, branches and pull requests is in
[history/current-state-log.md](history/current-state-log.md); decisions are in
[DECISIONS.md](DECISIONS.md). Last reviewed 2026-12-15 against `main` `5813f2a`
(PR #103), with the release commit of `1.7.0`. For a newer state ask Git (`git log origin/main`), not this file.

## Versions and release status

| Item | Value | Source |
| --- | --- | --- |
| Manifest version | `1.7.0` (release commit, not published; the last published version is the pre-release `1.7.0-rc.22`) | `custom_components/adaptive_areas/manifest.json` |
| Next release | stable `1.7.0`: prepared in the release pull request, not published; verification and publication need their own orders; the acceptance on Home Assistant OS follows the publication | [RELEASING.md](RELEASING.md) |
| Config entry version | 3.12, GlobalEntry only | `const.py` (`AdaptiveConfigEntryVersion`) |
| Minimum Home Assistant | 2026.8.0 | `hacs.json` |
| Tested Home Assistant | 2026.8.0 (`ha-min`) and 2026.10.4 (`ha-stable`); newer and beta releases are not covered | `tox.ini`, [TESTING.md](TESTING.md) |

Releases are stable versions only, published by a manual, approved workflow. Open before the first
use: the environment `release` with a required reviewer does not exist yet (without it `publish`
fails), and no real release has run through the new workflow. An old draft `1.7.0` exists on
GitHub; it is not to be published by hand. Anyone with write access can still publish a release in
the GitHub interface, which bypasses all checks.

## Architecture in brief

- One config entry, the GlobalEntry. `options[areas]` holds every Area and Meta Area,
  `options[global_options]` the global settings, `options[lifecycles]` the generation of each
  Area ID, `options["retained_generations"]` the generations of deleted Areas. Earlier formats are
  refused without writing; there is no options flow and no automatic migration.
- Runtime objects live in `runtime_data` of the entry (`runtime_data.py`). The context registry of
  own climate commands still lives in `hass.data` (to be checked at the final quality scale
  review).
- Python decides; the panel only presents and sends commands over WebSocket.

Data flow, identity and lifecycle: [ARCHITECTURE.md](ARCHITECTURE.md).

## Functions

Presence tracking (several source kinds, clear timeout, secondary states `dark`/`bright`, `sleep`,
`extended`, `accented`), Presence Hold, Wasp in a Box, BLE tracker monitor, Meta Areas (global,
interior, exterior, floors), light groups with brightness-based automatic control, switch groups,
climate control with profiles, fan groups, cover groups, media player groups, area-aware media
player, sensor aggregates, health sensor, environment assessment (Area Climate), Cleaning Tracker
and room usage (reporting only), switchable global entities, native diagnostics, Repairs, System
Health and Decision Trace. User documentation: [source/features/](source/features/index.md).

## Control Center

The sidebar panel of the integration. Two main tabs; analysis, cleaning, room usage, adding
Areas, global settings and the integration page are in the "more actions" menu. Binding reference:
[specifications/dashboard.md](specifications/dashboard.md) §2.

| View | Who | Content |
| --- | --- | --- |
| Overview | all users | summary filters, search, room tiles of equal size by floor (occupancy, secondary state, brightness, active functions, up to three measurements) |
| Room details (opened from a tile) | all users; controls and decisions for administrators | Information, Control (automation switches, light and switch groups, climate profile and override), Decisions |
| Configuration | administrators | one page per Area: General; Presence & states; Devices & automations; Sensors & analysis |

A command shown as sent is not a confirmed device state: the panel shows what Home Assistant
reports and never switches optimistically.

## Automatic control and manual operation

| | Light groups | Switch groups | Climate control |
| --- | --- | --- | --- |
| Automatic control | presence, states, brightness mode; optional Meta-Area hierarchy (off by default) | one decision for all switch groups of all Areas (central coordinator; shared switches protected across Areas) | profile per Area state; clear profile only on a measured absence |
| Manual operation | native group entity or Room details | native group entity or Room details | Room details (apply a configured profile, end the override) or any climate action |
| What starts an override | a change from outside that switches the group between on and off, while occupied. Dimming and colour do not | a command to the group entity that the controller did not send, or a change recognised from the group state | a `climate.*` action to the thermostat that Adaptive Areas did not send, or an applied profile |
| Ends | Area becomes clear | Area becomes clear (also while the control is off) | confirmed change between occupied and measured absence, or "End override" |
| Configuration reload | kept | a hold of a whole group is restored; a partial hold ends | kept |
| Home Assistant restart | lost | a hold of a whole group is restored; a partial hold ends | kept, if the measured presence and thermostat still match |
| Shared devices | per lamp, first come, first served; an own override or need is per group | a held switch is held for every group; contradicting active main actions leave it untouched | a shared thermostat is held by every Area using it; each ends its own override |

There is no uniform rule across the three. Details:
[light groups](source/features/light-groups.md),
[switch groups](source/features/switch-groups.md),
[climate control](source/features/climate-control.md).

## Meta Areas

- A Meta Area is `on` while occupied, `off` only when every loaded member is `off`, otherwise
  `unknown`. Brightness: dark if any child is dark, bright only if all are bright, else unknown.
- Without the hierarchy setting, lamps shared between Areas follow first come, first served.
  With it (Global > Floor > Interior/Exterior > Area, per lamp) a Meta Area claims lamps only for
  states the user configured; presence alone claims nothing.

## Decision Trace and diagnostics

The last 20 presence transitions and automatic decisions per Area, in memory only, lost on reload
and restart, shown in Room details (administrators). Each entry names trigger, Area states,
decision, outcome, reason codes and a target count, no entity IDs. `executed` means a service call
was sent, not that the device reacted. The native diagnostics download contains a redacted entry
summary; it contains neither the trace nor a presence evaluation.

## Open technical risks and limits

- Start-up: climate control, fan control, media player control and the switch groups send no command until Home Assistant has started. Climate control judges the current state once at the start; fans, media players and switch groups do not replay the events of the start, the next change decides. Meta Area light control is not examined for this ([DECISIONS.md](DECISIONS.md), "Start-up: no automatic device command").
- M2c-A (deferred): after a start, reload or restart with a stored `clear`, fans, media players and parts of the switch groups do not carry out the switch-off that the absence would require; the next change of the Area decides. A catch-up in a running system (after a sensor outage) can also switch off a device that was switched on by hand meanwhile, because these controllers know nothing about who switched it. Light groups and climate control are not affected the same way.
- Own light commands are recognised by context and expectation; a button pressed at the device in
  the same direction before the device answered cannot be told apart.
- Changes at a thermostat, in its app or by its schedule are not recognised as manual.
- The backend has no atomic compare-and-write for configuration; the panel compares before writing.
- Areas that share a thermostat can compete: nothing prevents the same climate entity in several
  Areas or Meta Areas, their automations can send contradicting commands, and ending one Area's
  override lets it send while another is still held. Assign each thermostat to one Area.
- Kept cleaning and energy copies have no restore and no permanent deletion.
- Own climate contexts in `hass.data` (see above). Quality scale: self-assessment with no claimed
  tier and partly dated evidence, see [quality-scale/ASSESSMENT.md](quality-scale/ASSESSMENT.md).

## Pending acceptance on Home Assistant OS

Not verified on a real installation: light re-evaluation after restart, climate after restart,
manual light groups, switch group decision and manual switch groups, device light groups, manual
climate control, entity Area resolution and light group selection, and the stable release process
itself. It is an open proof: the practical acceptance of `1.7.0` follows its publication (release order of
2026-12-15), and a fault found there is fixed in a patch version.
Automated tests and the browser harness with a simulated `hass` are no substitute.

## Work packages (guideline of 2026-12-12)

| Package | State |
| --- | --- |
| A light after restart | merged, PR #78 |
| D climate after restart | merged, PR #79 |
| B manual light groups in Room details | merged, PR #82; device light groups PR #84 |
| C switch groups (C1 decision, C2 manual) | merged, PR #85 and #86 |
| E manual climate control | merged, PR #87 |
| F stable release strategy | merged, PR #88 |
| G documentation consolidation | merged, PR #89 |
| H licence, origin and project presentation | merged, PR #90 |
| I Graphify views ([entry points](../graphify-out/README.md)) | merged, PR #91 |
| J MIT licence in the install package | merged, PR #92 |
| K1 repository inventory | done |
| K2-0 backup of the local Git states, restore verified | done |
| K2-A old worktrees | done: four worktrees removed, all branches kept |
| K2-B1 documentation errors found by K1 | merged, PR #93 |
| M1 switch groups shared between Areas | merged, PR #94 |
| M1b manual switch group holds after reload and restart | merged, PR #95 |
| M2a light and switch groups at unknown presence | merged, PR #96 |
| M2b fans, media players and Meta Areas at unknown presence | merged, PR #97 |
| M2c-B Area Climate circulation at unknown presence | merged, PR #101 |
| Start-up: no automatic device command (climate, fans, media players, switch groups) | merged, PR #103 |
| M2c-A catch-up after start, reload and restart | deliberately deferred for `1.7.0` (decision: document the limit): no ownership information for fans, media players and part of the switch groups; not implemented |
| Further cleanup (branches, stash, local folders, files) | not approved; needs its own order |

## Open before the stable release `1.7.0`

- Licence packaging is done (work package J, PR #92): the MIT licence with the original copyright
  notice is in `LICENSE` and, byte for byte, in `custom_components/adaptive_areas/LICENSE`;
  `tests/test_license.py` checks that both match. Delivery through HACS was checked against the HACS
  source code and a reproduction of its extraction, not by a real HACS installation on Home
  Assistant OS.
- Overall review against the Integration Quality Scale: done as a self-assessment ([quality-scale/ASSESSMENT.md](quality-scale/ASSESSMENT.md), 2026-12-15). No tier is proven or claimed.
- Practical acceptance on Home Assistant OS after the publication (see above).
