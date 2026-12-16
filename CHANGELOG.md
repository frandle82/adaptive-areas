## Unreleased

## 1.8.0 - 2026-12-16

**Create a Home Assistant backup before updating.**

**Migration:** none. The config entry stays at version 3.12; stored configuration, entities and unique IDs are unchanged. Reload the browser after the update so that the new panel is used.

**Compatibility:** Home Assistant 2026.8.0 or newer (`hacs.json`). The automated tests cover Home Assistant 2026.8.0 and 2026.10.4; newer releases and betas are not tested.

**Open:** the new dashboard was tested in a browser harness with a simulated Home Assistant, not on a real installation and not with third-party themes. The practical acceptance on Home Assistant OS follows the publication; a fault found there is fixed in a patch version.

This release changes the Control Center only. Presence, light, climate and switch automation are unchanged.

### Changed

- The Control Center has two main tabs, **Overview** and **Configuration**. Room details open by tapping a room tile and have the sub tabs **Information**, **Control** and **Decisions**; "Back to overview" returns to the tiles.
- Room tiles have one size and layout: occupancy, a secondary state, brightness, lights, climate and switch groups of the active functions, and up to three measurements with a "+n readings" hint. Automation switches, sources, warnings and configuration moved off the tiles.
- Function cards use a light background in the function colour with a thin border. "Executed" reads "Command sent"; "The device has reacted." appears only when the reported state changed to the one that was sent.

### Known limits

- Readings other than brightness are shown on room tiles to administrators only.
- Meta Areas have no tile; their room details open from their name above the tiles.

## 1.7.0 - 2026-12-15

**Create a Home Assistant backup before updating.**

**Migration:** this release has no migrations. It supports only the single "Adaptive Areas" entry at configuration version 3.12 (the GlobalEntry); the entry version and every stored format are unchanged. An entry below 3.12 is refused unchanged and not deleted. An older release cannot load a 3.12 entry: to go back, restore the backup.

**Compatibility:** Home Assistant 2026.8.0 or newer (`hacs.json`). The automated tests cover Home Assistant 2026.8.0 and 2026.10.4; newer releases and betas are not tested. The practical acceptance on Home Assistant OS follows the publication and is still open; a fault found there is fixed in a patch version. The Integration Quality Scale is assessed by the project itself ([assessment](docs/quality-scale/ASSESSMENT.md)); no tier is claimed.

**Behaviour changes** (marked below) concern shared lamps and switches, lost presence sensors and the start of Home Assistant. Read them before updating.

### Releases

- 1.7.0 is the first stable release. From now on only stable versions are published; there are no further release candidates. The text of a release is its changelog section.
- The installed integration folder now includes the MIT `LICENSE` file with the original copyright notice.
- Adaptive Areas originated from [Magic Areas](https://github.com/jseidl/magic-areas) and contains work from that project; it is published under the MIT License with the original copyright notice (see the README, "Origin and license").

### Added

- Administrators can control the climate of an Area in the Control Center (Room details → Climate control): apply one of its configured climate profiles and end a manual override. Thermostat state, automation, planned profile, override and last decision are shown.
- Manual climate override: after a profile applied there, or after any Home Assistant climate action on the thermostat that Adaptive Areas did not send, the automation waits until the Area changes between occupied and clear or the override is ended. It survives a reload and a restart. A change made at the thermostat itself is not recognised.
- Administrators can switch the switch groups of an Area on and off in the Control Center (Room details → Switch groups). The buttons use the Home Assistant switch actions and count as a manual choice. A command that fails completely leaves no manual hold; after a partly failed one only the switches it may have reached are held.
- Administrators can switch the light groups of an Area on and off in the Control Center (Room details → Light groups). The buttons use the Home Assistant light actions; automatic light control, manual override and Meta-Area priority are unchanged. A lamp that another Area uses is named; a group that contains a light group with unknown members is locked.

### Fixed

- **Behaviour change:** every command to a switch group from outside its automation now holds its switches until the Area is clear, also when the group state does not change. Before, only a visible on/off change of the group counted, and a command sent while an automatic one was still unreported could be overridden again.
- Switch groups decide together from the Area state instead of from what the devices currently report. A slowly reporting switch no longer stays on when the Area becomes clear, and groups that share a switch no longer switch it back and forth ([#81](https://github.com/frandle82/adaptive-areas/issues/81)).
- **Behaviour change:** when two active switch groups want the same switch in opposite states, it is left as it is instead of being switched by whichever group acted first.
- **Behaviour change:** when every measuring presence source of an Area is lost, the light and the switch groups no longer treat the clear timeout as a departure: no lights or switches are switched off and no manual override or hold ends. Before, the lights were switched off if Presence Hold, Wasp in a Box or the BLE monitor was configured, and the switch groups always acted. When absence is measured again, the held-back action is carried out once.
- **Behaviour change:** when every measuring presence source of an Area is lost, fans and media players are no longer switched off by the clear timeout; they keep running until absence is measured again, then the switch-off is carried out once. A Meta Area now counts as free only when no member is present and none is lost; before, one member that reported `off` outvoted a lost one for light and switch groups.
- **Behaviour change:** while Home Assistant starts, Adaptive Areas sends no automatic command to a device: Climate control, Fan control, Media player control and the switch groups wait until Home Assistant has started. Climate control then judges the current state once; fans, media players and switch groups do not replay the changes of the start, the next change of the Area decides. Before, a thermostat could be set while Home Assistant was still starting.
- **Behaviour change:** a running circulation-fan request of Area Climate is no longer ended by the clear timeout while every measuring presence source of the Area is lost. It stays as long as the comfort conditions give it and ends when absence is measured. No circulation starts from unknown presence alone. After a reload of an Area that is already clear nothing is kept.
- A manual hold of a whole switch group now survives a reload and a restart while its Area is occupied, and protects a shared switch in every Area; it ends if the Area is free by then. A hold on part of a group still ends with a reload.
- Switch groups of different Areas that share a physical switch are decided together: no Area wins by the order of its controller, a manual choice protects the switch in every Area, a command of one Area is no longer read as a manual choice in another, and a suppressed main action is carried out when the contradiction ends. A command that was already sent is not recalled.
- **Behaviour change:** when the combined switch group switches off at clear, a group set to turn off no longer switches its members on there. Before, that depended on how quickly the device reported. A group switches them back on if the other group has the opposite action off.
- The automatic light control now resolves ZHA groups and MQTT groups with the `group` option (`group_entities`), also nested ones. Shared lamps, excluded lamps and Meta-Area priorities apply to their members; before, they could be missed and several automations could switch the same lamp ([#83](https://github.com/frandle82/adaptive-areas/issues/83)).
- **Behaviour change:** a light group with unknown or incomplete members is no longer switched automatically when that could get around an exclusion, a shared lamp or a Meta-Area priority.
- deCONZ groups and Hue groups of the older bridge API, which never tell their members, stay switched automatically. They are left out only when their gateway has an excluded lamp or a manual override in the Area, or an opposite Meta-Area claim. **Remaining risk:** two such groups of one gateway can share lamps unnoticed, so one Area may switch off a lamp another Area still needs; overrides and exclusions of one Area do not protect against a group of another. List single lamps if that matters.
- Turning Climate control on now applies the profile of the current state at once. Before, a room that stayed empty got none until the next movement.
- **Behaviour change:** a climate action from a dashboard, automation or script is no longer overwritten by sleep or extended changes or by a reload.
- Climate control now evaluates the current state after a Home Assistant restart. Before, a room that stayed empty (or occupied) usually got no profile, because nothing changed after the start; a thermostat that became available later was not handled either.
- A thermostat that reports its presets or modes only after it became available now gets the current profile. Before, the profile stayed refused as unsupported.
- The clear profile is no longer applied while the presence of an Area cannot be measured (all sources unavailable; for a Meta Area: not every member reports absence).
- A clear timeout that ran out while Home Assistant was down no longer leaves the Area occupied for a moment at the start.
- An Area with its own brightness sensor (`area_illuminance_sensor`) now re-evaluates when that sensor changes. Before, only the global brightness sensor was watched: after a restart with a late Area sensor, or when the Area turned dark or bright, the light control did not react until another event (for example motion) occurred.

### Known limits

- **Catch-up after start, reload and restart:** when an Area was `clear` before a start, reload or restart, a switch-off that its absence would require is not carried out afterwards by fans, media players and parts of the switch groups. The next change of the Area decides. Nothing is remembered over a reload for these controllers.
- **Devices switched on by hand during a sensor outage:** when absence is measured again, the held-back switch-off is carried out. A fan, media player or switch that was switched on by hand in the meantime can be switched off with it, because these controllers have no information about who switched a device.
- **Different protection per function:** manual operation is treated differently by light groups, switch groups and climate control (see the table in the current state document); fans and media players have no manual override at all.
- **Start of Home Assistant:** changes that happen while Home Assistant starts are not replayed as commands by Fan control, Media player control and the switch groups. Climate control judges the current state once at the start.
- **Light overrides:** a manual light override survives a reload but not a restart of Home Assistant.
- **Shared thermostats:** several Areas that use the same thermostat can send competing commands; ending one Area's override lets it send while another is still held. Assign each thermostat to one Area.
- **Thermostat changes at the device:** a change made at the thermostat itself, in its app or by its schedule is not recognised as manual.
- **Light commands at the device:** a button pressed at the device in the same direction before the device answered cannot be told apart from an own command.
- **Configuration writes:** the backend has no atomic compare-and-write for the configuration; the panel compares before writing.
- **Acceptance:** the practical acceptance on Home Assistant OS follows the publication of this release and is still open. It covers light re-evaluation after a restart, climate after a restart, manual light, switch group and climate control, and the release process itself.

## 1.7.0-rc.22 - 2026-12-12

**Pre-release.** Create a Home Assistant backup before updating.

**Migration:** this release has no migrations. It supports only the single "Adaptive Areas" entry at configuration version 3.12 (the GlobalEntry); the entry version and every stored format are unchanged. An entry below 3.12 is refused unchanged and not deleted, and no automatic migration of older installations is offered (see 1.7.0-rc.21). An older release cannot load a 3.12 entry: to go back, restore the backup.

**Defaults:** global entities stay enabled (as before; their kinds still depend on the configured features). The hierarchical Meta-Area light control is **off** and must be enabled explicitly in the global settings.

### Added

### Added

- **Global entities** (Phase 20): the new setting "Enable global entities" in the global settings and a submenu with the selection of the kinds the Global Meta-Area provides (presence, aggregates, health, light groups, climate switch, cover groups, media player groups, area-aware media player). Stored as the optional keys `global_entities_enabled` and `global_entities` in `global_options`; the default keeps today's behaviour, so there is no migration and the entry version stays 3.12. Light groups and the climate switch require presence. Switching off suspends the entities (disabled by the integration, registry identity kept) instead of deleting them; Areas, other Meta-Areas, energy baselines and automatic light control are untouched and no device is commanded. See [Global Entities](docs/source/features/global-entities.md).
- **Hierarchical Meta-Area light control** (Phase 21, optional, off by default): the new global setting "Hierarchical Meta-Area light control" (`meta_light_hierarchy_enabled`) lets Meta-Areas coordinate automatic light commands per physical lamp: Global, then Floor, then Interior/Exterior, then normal Areas; a higher level wins for ON and for OFF, equal normal Areas keep first come, first served. A Meta-Area claims lamps only for the states you configure in its light group settings (extended, sleep, accented, dark, bright); presence alone never creates a claim and a Meta-Area never switches off because nobody is present. Manual ON/OFF keeps priority, unresolved groups are treated conservatively, claims are runtime data and are released on reload, removal or when the state ends (the lower Areas then decide again from their current state). The decision trace shows claims, suppressed wishes and sent calls with translated reason codes. With the switch off nothing changes; no migration, the entry version stays 3.12. A lamp that a call of a normal Area is still switching is withheld from the Meta call until that call ends (no timeout ever frees a conflict); a changed claim holder, level or action starts a new claim and is traced; a failed call is tried once per claim. See [Meta-Areas](docs/source/concepts/meta-areas.md) and `docs/specifications/meta-area-light-hierarchy.md`.

### Fixed

- An OFF decision that arrived while the ON service call of a lamp was still unanswered no longer loses that lamp: the lamp is part of the withheld OFF and is switched off when the call ends, if the area still does not need it. The decision is validated again before it is executed; a new need, a manual ON/OFF, a higher-priority claim or a lamp another area needs keeps precedence, a failed ON leaves no wish and no retry. Only `light.py` changed; eight regression tests were added.

### Known limits

- Disabling a global aggregate entity as a user logs one Home Assistant warning ("incorrectly being triggered for updates while it is disabled"). The effect is cosmetic; it is not fixed in this release.
- On Home Assistant OS, the Meta-Area hierarchy scenarios were assessed partly by hand, not all by automated evaluation. The unit tests cover the hierarchy; not every conceivable tie between Meta-Areas can be configured in practice.
- Tested on an isolated Home Assistant OS clone (Core 2026.12.0, Supervisor 2026.12.0, HAOS 18.4); the automated test harness supports up to 2026.10.4 and CI also tests 2026.8.0. No statement about long-term production stability is made.
- The limits of 1.7.0-rc.21 still apply where they are not mentioned above.

## 1.7.0-rc.21 - 2026-12-10

**Migration:** this release has no migrations. It supports only the single "Adaptive Areas" entry at configuration version 3.12 (the GlobalEntry), which 1.7.0-rc.20 introduced. For such an entry, entity IDs, Area settings and stored cleaning and energy data are unchanged, and this release changes neither the entry version nor a stored format. An entry below 3.12 (single-Area entries, a GlobalEntry of a release before rc.20, the Magic Areas import) is refused unchanged and not deleted; **check the entry version before updating** and update such an installation to 1.7.0-rc.20 first. An older release cannot load a 3.12 entry: create a Home Assistant backup before updating; to go back, restore that backup.

### Added

- Panel control center: the main tabs are now **Overview**, **Room details** and **Configuration**. Room details is read-only and has two views: **Functions** (one expandable row per function with separate blocks for configured, runtime status, trigger, condition, configured reaction and last traced decision) and **Decisions** (the existing decision trace). Every function row links to its configuration section. Conditions the panel cannot evaluate show "Unknown"; the panel never claims that a device reacted.
- Configuration is grouped into General, Presence & states, Devices & automations and Sensors & evaluation. A hint shows unsaved changes. Opening an editor, switching tabs or switching Areas changes no stored value.
- Overview counters tell apart enabled functions, functions that are working now and technical problems. Cards open the room details.
- Switch groups: the Sleep and Tasks groups can switch the opposite way or leave the switches alone. The new option **Run the opposite action automatically** (`sleep_switches_inverse_action`, `task_switches_inverse_action`) is on by default, so existing installations behave as before. When it is off, a group does not run the opposite action when its conditions end or the Area becomes clear; the main action, manual override and the Switch group control switch are unchanged. The combined group then no longer switches all members off when the Area becomes clear. No migration: the key is optional and a missing value means on.

### Changed

- Control center layout (Phase 15a): function cards are neutral surfaces with a small status marker and show the name, the status, up to three conditions and the last traced decision first; **Show details** opens triggers, conditions, reaction, runtime control and the link to the configuration. The decision view is a compact event log (time and function, decision and result) with details on request and a short note instead of the long explanation. Area cards no longer reserve empty space and show no empty history chart. The general configuration is split into Room properties, Entities and analysis and Enable functions. Secondary text, links and error text use theme-derived colours that keep WCAG AA contrast in the default light and dark themes. No stored value, backend interface or automation decision changed.
- Panel navigation: the former **Analysis** tab moved to the "more actions" menu; the per-Area runtime status and decision history are part of Room details. No backend interface, stored value or automation decision changed.
- Switch groups: the panel has its own editor with a Sleep and a Tasks group, sections for switches, states, action and opposite action, collapsed advanced settings and a live summary of the resulting behaviour. Stored values and their meaning are unchanged.

### Removed

- **Supported installation base:** Adaptive Areas now supports only the single "Adaptive Areas" entry at configuration version 3.12 (the GlobalEntry). Entries of earlier versions are no longer migrated: entries with one Area each (versions up to 2.12), a GlobalEntry below 3.12 and the Magic Areas import. An unsupported entry is **not changed and not deleted**; Home Assistant shows it as failed ("Migration error"), its Areas and entities are missing, and nothing is removed from the registries or `.storage`. Remove it and set up Adaptive Areas anew. See [Supported installation](docs/source/how-to/supported-installation.md). Create a backup before updating an installation that may still use an earlier format.
- The per-Area options flow of single-Area entries and the repair for the former single-entry migration. The GlobalEntry never had an options flow; the panel configures it.
- The one-time migrations of earlier versions (light group keys, aggregation selection, room usage, pollutant and cleaning threshold units). Stored settings that are already in the current format are unchanged.
- The native diagnostics sections for presence evaluation and the decision trace of single-Area entries. The decision trace stays available in the panel (`adaptive_areas/get_decision_trace`).

### Known limits

- Only the GlobalEntry at configuration version 3.12 is supported. There is no native Home Assistant diagnostics section for presence evaluation or the decision trace of a GlobalEntry; the decision trace is available in the panel.
- Any change to the Area configuration reloads the whole GlobalEntry; there is no reload of a single Area.
- Removing an Area that is occupied while its light is on sends one `turn_off` for that Area's own light.
- Not yet accepted on Home Assistant OS: this release itself, the control center and the switch group editor with real light and dark themes, and the update path from an installation older than rc.20.
- Compatibility with Home Assistant 2026.12 is not covered by automated tests: the test harness supports up to Home Assistant 2026.10.4, and the CI also tests the minimum version 2026.8.0. Compatibility with the Home Assistant beta is not claimed.

## 1.7.0-rc.20 - 2026-12-09

**Migration:** the GlobalEntry moves to config entry version 3.12. Entity IDs, Area settings and stored cleaning and energy data are unchanged; single-Area entries stay on 2.12. An older release cannot load the GlobalEntry afterwards: create a Home Assistant backup before updating. To go back, restore that backup.

### Added

- Removing an Area also writes a checked copy of its cleaning and energy data. The originals stay; there is no function yet to restore or delete them.
- Meta Areas (Global, Interior, Exterior and floors) can be added and removed in the panel. Their members follow the floor and the Area type; the Area editor lists them.

### Changed

- **Check your automations:** the presence sensor of an Area is `unknown` instead of `off` while no presence source can tell (no source, or all `unavailable`/`unknown`; Presence Hold, Wasp in a Box and the BLE monitor alone do not count). A Meta Area is `off` only when every member is `off`. Triggers and conditions on `off` do not act on `unknown`. The built-in control is unchanged. The `clear_area_count` attribute of Meta Areas no longer counts members with unknown presence.
- The state of a loaded entry is kept in Home Assistant's `ConfigEntry.runtime_data` instead of a shared dictionary (code quality; no change for users).
- The `areas` attribute of Meta presence sensors lists the Areas in a stable order (by Area id), independent of the order in which entries were set up.
- The options flow of an Area that is not loaded shows its stored settings read-only and ends with a clear message instead of an error. Nothing is written.

### Fixed

- An energy aggregate (Area or Meta Area) no longer loses the stored reading of a source that is not readable when Home Assistant starts, for example because its integration loads later. Before, the stored reading was dropped and saved away, so the source's later value only became a new baseline and its consumption since the last stored reading was missing from the total (10 kWh stored, source back at 8 after 5: the total stayed 10 instead of 13). The stored reading is kept until the source is proven removed (registry entry deleted or moved to another Area, disabled, or excluded). Each stored source now also records its entity registry ID (an optional key; older files are read as before and get it on the next save). A renamed entity keeps its reading; a different entity that reuses an entity ID does not inherit it and starts from its current reading (`source_identity_changes` attribute, warning in the log). Readings stored before this version have no registry ID and keep their entity ID; an entity ID reused before the update cannot be told apart. No migration.
- A Meta Area (for example Global) now counts the energy aggregate of an Area that was added again, without a reload. The new
  sensor publishes its first state only after its first total is written; until then the Meta Area did not watch it and
  never looked again. It now watches every candidate source and rereads its children once they are known.
- An Area that is added again after being deleted no longer takes over presence, switch or other stored entity
  states of its predecessor, also for functions enabled later. Home Assistant keeps the state of a removed entity for
  seven days. Existing Areas restore as before; each receives a lifecycle identity once. The same now holds for cleaning and
  energy data: an added Area uses storage of its own. Its energy total starts at 0 and reports `last_reset`, so
  Home Assistant's statistics neither fall by the former total nor count meter readings twice.
- **Energy data loss:** a missing or damaged energy store no longer makes the sensor start again from 0 or from the current meter readings, which could show as negative consumption in the statistics. The sensor stays unavailable and records nothing until the data is restored or you confirm a new count under Settings → Repairs. An energy count recorded for the first time now starts at 0 also in existing Areas. Users who come from 1.6.8 or earlier may be asked to confirm once.
- A running clear timeout keeps its deadline over a reload or restart. Before, the full timeout started again, and the next unrelated change (for example brightness) could end it at once.
- A running clear timeout is no longer restarted by a presence source that comes back from `unavailable` or only changes its attributes, and no longer ends early when the only source becomes `unavailable`.
- Removing, disabling or unloading the last entry of the integration removes the sidebar panel at once. Before, it
  stayed until a restart and still offered to add Areas. Reload and a failed unload keep it.
- A configuration entry written by a newer major version is never lowered by the integration itself. Home Assistant already refuses such an entry before the integration runs; the integration now checks it as well.
- A Meta Area without members is `unknown` at once. Before, it could stay occupied until its clear timeout ended, because the last state was restored after the reload; otherwise it was shown as off.
- The editor of a Meta Area no longer shows the misleading type "Interior".
- A regular Area whose ID equals a floor ID (or `global`, `interior`, `exterior`) is no longer built as a Meta Area. It uses its own sensors and features again, so its lights may start to follow the configured automation. Meta Areas are now recognised by their stored type.
- The Cleaning Tracker updates its values every minute again while an Area is occupied, instead of only at the end of the occupancy or when cleaning becomes due.
- A Cleaning Tracker session that is running when Home Assistant shuts down is stored instead of being lost.
- The cleanup of devices left behind by removed Areas no longer reads `DeviceEntry.config_entries`, which Home Assistant has deprecated.
- A setup that fails halfway now releases everything it created (listeners, Areas, platforms) and tells other Areas to refresh, so a failed entry no longer keeps its Areas listed.
- Removing an entry whose unload had failed now releases its Areas, timers and listeners and tells other Areas to refresh, instead of leaving them running until a restart.

### Known limits

- Replacing the physical meter behind the same entity registry entry is not detected by the energy aggregate.
- Energy readings stored before this version have no registry ID; an entity ID that was reused before the update cannot be told apart.
- Not yet accepted on Home Assistant OS: restoring a full Home Assistant backup, the panel lifecycle in a browser, and the UI confirmation of the "start again at 0" repair for the energy data.
- Compatibility with the Home Assistant beta is not claimed: the beta job cannot install its test environment, so no test has run against it.

## 1.7.0-rc.19 - 2026-12-05

Pre-release for practical validation. This is not a stable release. It has not been accepted on a real Home Assistant OS installation. No migration; entity IDs and the stored configuration structure are unchanged.

**Create a full Home Assistant backup before updating.**

### Changed

- Disabling switch groups keeps their settings, in the panel and in the options flow; enabling them again restores them.
- Switch groups can be configured again, in the Adaptive Areas panel (**Configuration**, section **Switch groups**) and in the options flow of single-Area entries. Both use the existing stored settings; there is no migration. Switches of every Home Assistant Area can be selected.
- Home Assistant Area assignment is the same for every automatically discovered entity: its own Area wins over its device's Area, so an entity is never counted in two Areas. This affects presence, light, fan, cover, media player and switch discovery, aggregates, thresholds, Area Climate and the legacy climate source migration.
- Explicitly selected notification devices and switch group members stay valid when Home Assistant places them in another Area.
- `graphify-out/` now carries a versioned, code-only dependency graph of the repository.
- Agent instructions, handover notes and a practical test plan describe the current behaviour.

### Fixed

- Setting up an entry no longer deletes its stored switch groups, and the options flow no longer deletes them when it loads or saves an Area. Settings that were already deleted cannot be restored.
- An Area with stored switch groups can be saved from the panel again; the save was refused as an unsupported feature selection.
- A save that leaves out switch group settings keeps them; a group is emptied only when it is sent empty.
- The panel's entity picker uses the area of a parent device when neither the entity nor its device has one.
- The panel no longer offers excluded switches as new switch group members and marks stored ones as excluded.
- After a reload, a switch group no longer also reacts with its former configuration.
- Light groups offer lights of every Home Assistant area in the options flow and the dashboard; the options flow no longer refuses such a lamp, including one that was already saved.
- An entity with its own Home Assistant area is no longer also counted for the area of its device.
- A GlobalEntry with a media player group no longer fails to set up on Home Assistant 2026.10 because of an Area assignment Home Assistant refuses.
- Disabling, enabling, renaming or detaching an entity of an Area now updates its groups.
- Floor and Meta Areas no longer pick up sensors of a Home Assistant Area that happens to share their ID.
- Aggregates no longer keep a sensor that was moved away while the automatic reload is switched off.

### Known limitations

- The CI beta job cannot resolve its dependencies (Home Assistant 2026.12.0b7 and the pinned test harness), so no test runs against the beta. Beta compatibility is not claimed.
- Switch group settings that an earlier version already deleted are not restored.
- The options flow shows a stored excluded switch without a mark; the panel marks it.
- There is no action that deletes the whole stored switch group configuration; groups can be emptied.

## 1.7.0-rc.18 - 2026-12-05

Pre-release for practical validation. This is not a stable release.

### Changed

- A lamp may be used in several light groups and Areas. Saving no longer refuses it, the dashboard no longer locks lamps assigned elsewhere, and shared lamps are controlled automatically instead of being paused.
- First come, first served: the Area that switched a shared lamp on first has priority until its own automation no longer needs it; then the next Area with a need takes over.
- An automatic command of any Area is no longer treated as manual intervention by another Area, and a manual choice is not undone by another Area.
- A light group that only lists a shared lamp, without ever having asked for it, never keeps the lamp on, also after a start.
- An automatic on whose reason is gone before it runs (for example the Area is already clear) is no longer sent.
- Two light groups that switch the same lamp on or off at the same moment send one call for it.
- An off that a shared lamp had to wait with is carried out once when the last need ends, unless it is no longer wanted or somebody switched the lamp. It survives a configuration reload.
- Only switching a light on or off counts as manual intervention. Dimming, colour and colour temperature changes start no override and change no priority.
- A configuration reload keeps a manual override and switches nothing by itself, so saving one Area no longer switches off lamps you switched on by hand. This replaces the earlier rule that every reload ends the override. A Home Assistant restart still starts without one.
- Removing a claim in the configuration (Area, light group, lamp, activation or feature) switches an automatically lit lamp off once when nobody else needs it; a technical reload does not.
- The extended state is no longer lost on a configuration reload, so lights activated by it are no longer switched off by saving a setting. After a restart the occupation starts anew.
- Unavailable light groups and groups with unknown members are saved.
- A change that newly lets a group member switch an excluded lamp is refused in the options flow, the dashboard and on Area creation; an existing case no longer blocks other changes.
- The only other light group refusal is a newly added light entity that does not exist.
- The light runtime status no longer has the `ownership_blocked` field.

### Fixed

- A late failure of an older command no longer removes the priority of a newer one.
- Leaving while an on is still on its way no longer leaves the lamp lit.
- When an Area's on fails, a waiting Area takes over without new motion, without repeated calls.
- A device that reports an own command late is no longer treated as a manual change.
- Renaming a light group entity keeps its priority, waiting off and manual override.
- An unavailable light group is no longer mistaken for a single lamp: its declared members are used for shared and excluded lamps.
- The options flow names the entity in the message about a light that does not exist.

## 1.7.0-rc.17 - 2026-12-04

Pre-release for practical validation. This is not a stable release. RC.16 passed its practical acceptance. RC.17 extends climate control from preset switching to climate profiles. No migration; entity IDs and existing preset configurations are unchanged.

**Create a full Home Assistant backup before updating.** Saving an Area under 1.7.0-rc.16 or older after a downgrade permanently removes its individual climate profiles.

### Added

- A climate profile per area state (clear, occupied, extended, sleep): not configured, no change, device preset or individual settings (operating mode, target temperature or range, switching off, fan, target humidity, vertical and horizontal airflow), offered according to the device's capabilities.
- Devices without presets can be controlled.
- Server-side validation of new and changed profiles; invalid saves are refused as a whole.
- Runtime status shows the effective profile, action, reason and last result.
- A non-blocking hint in the Area editor and the runtime status when the same climate entity is assigned to several Areas.

### Changed

- A profile is sent only when the effective action changes, so manual changes stay until then. Previously the preset could be set again on every area state change.
- Climate actions are awaited; failures are reported once, and a failing sequence stops without retry.
- A newer profile stops an older sequence and then sends all of its settings, so a state the device has not reported yet cannot suppress a command such as switching off.
- An unavailable thermostat or an unsupported preset is no longer called.
- Without `occupied` or `clear` nothing is sent.
- Diagnostics and execution use the same decision (they differed for empty preset assignments).
- The options flow no longer aborts for thermostats without presets and leaves individual profiles untouched.
- Panel: four collapsible profile sections replace the four preset fields.

### Known limits

- The same climate entity can still be selected in several Areas; this is only reported, not prevented.
- If all presence sources of an Area are unavailable, it counts as clear as before, so the clear profile can apply.
- Devices that report their state with a delay can cause a skipped or repeated setting; there is no waiting or retry.
- No automated tests for Home Assistant 2026.12 (no compatible test harness yet).
- Downgrade: older versions ignore profiles and apply a still stored preset; saving the Area there permanently removes the profiles.

## 1.7.0-rc.16 - 2026-12-04

Pre-release for practical validation. This is not a stable release. RC.16 applies the RC.15 design to the whole dashboard and replaces the Area dropdown of the configuration. It changes the panel and UI texts only: runtime control, data sources, entity IDs and stored options are unchanged, and there is no migration. RC.15 passed its practical acceptance (27 of 27 points); the Home Assistant version was not confirmed.

### Changed

- **Area selection:** fields grouped by floor replace the dropdown; higher-level Areas come first, Areas without a floor last. On narrow screens the selection scrolls horizontally. The question about unsaved changes is unchanged.
- **Global settings:** collapsible card with a summary line, and a Cancel button that restores the stored values without a request.
- **Overview and detail page:** area cards and detail cards use the coloured edge and tinted header; automation rows, measurements and detail headings have icons.
- **Analysis, cleaning and room usage:** the same card design.
- A detail page without notices says so; the entity count of the entity lists no longer wraps on phones; the climate status in the analysis names its function.

### Tests

- Browser checks AB1 to AB6 (Area selection, meta Area), GS1 to GS3 (global settings) and LK1 to LK5 (other views) in `tests/frontend/run.mjs`.

## 1.7.0-rc.15 - 2026-12-04

Pre-release for practical validation. This is not a stable release. RC.15 turns the Area configuration into one page with collapsible sections. It changes the panel and UI texts only: runtime control, aggregation, Area climate, entity IDs, internal keys and stored options are unchanged, and there is no migration. RC.14 passed its practical acceptance (19 of 19 points; the Home Assistant version was not stated); older acceptance points that were not explicitly accepted remain open.

### Changed

- **One configuration page:** all available sections are shown below each other and several can be open at once. General and Presence are always available; the others appear while their function is enabled. Save and Cancel apply to the whole Area and stay reachable.
- **Navigation:** on wide screens the side menu now opens and scrolls to a section and highlights the current one. On narrow screens there is no section menu; the sections follow the Area selection directly. The main navigation is unchanged.
- **"More features" is gone:** presence hold, BLE tracking, Wasp in a box, fans, area-aware media player, cleaning tracker, health and Area climate each have their own section with the existing fields. The feature switches under General are grouped by topic.
- **Light control** is hidden while neither of its two functions is enabled. The Area brightness sensor and the accent entity are then edited under General.
- **Design:** narrow function colour per section, one summary line in each heading, a single chevron, fewer chips, no repeated headings, more compact layout on phones.
- **Labels:** device classes, domains and states are shown with names instead of raw values; German texts say "Bereich" instead of "Area"; the climate occupancy delay names its unit.

### Tests

- Browser checks CP1 to CP13 (page, navigation, sections, colours and summaries) in `tests/frontend/run.mjs`; checks that expected one visible section at a time follow the new behaviour.

## 1.7.0-rc.14 - 2026-12-04

Pre-release for practical validation. This is not a stable release. RC.14 gives climate control and room sensors their own menus in the Area editor. It changes the panel and UI texts only: runtime control, aggregation, entity IDs, unique IDs and stored options are unchanged, and there is no migration. RC.13 passed its practical acceptance; the older open acceptance points of the practical test plan keep their status.

### Changed

- **Climate control (panel):** own section and collapsible block, shown while the feature is enabled. General settings (thermostat, occupancy delay), then the presets in the order the runtime applies them (clear; while present: sleep, extended, occupied). A summary follows the unsaved form values. Hints appear for a missing thermostat, no assigned preset, presets the thermostat does not offer and a sleep preset in an Area without a sleep entity.
- **Room sensors (renaming):** "Aggregated sensors" / "Aggregating sensors" are now called "Room sensors" (German "Raumsensoren") in the panel and the options flow (English and German). Internal keys, entity names and IDs are unchanged.
- **Room sensors (panel):** own section and collapsible block with a description, the existing settings with explanations, the five type groups and a summary: selected types, distribution over the groups, minimum number of sources and the types other enabled features need.
- Climate control and room sensors are no longer part of "More features". The other functions there and the feature switches under General are unchanged. Light control and Area climate are unchanged.

### Tests

- Browser checks CM1 to CM7 (climate menu) and RS1 to RS7 (room sensor menu, including 360, 768 and 1280 px) in `tests/frontend/run.mjs`; RD5, RD6, AS1, AS13 and AS22 follow the new places and names.

## 1.7.0-rc.13 - 2026-12-02

Pre-release for practical validation. This is not a stable release. RC.13 reorganises the light configuration in the Area editor. The runtime light control, entity IDs, ownership rules and stored options are unchanged. The open acceptance points of RC.12 remain open.

### Changed

- **Light control (panel only):** light automation and light groups are shown as one collapsible section "Light control" in the Area editor. General settings come first (brightness source, brightness limits with a dark / in between / bright scale, accent state), followed by the four light groups. Each group is collapsible and shows its name, the number of lights, its configuration state and its brightness mode. Inside a group the order is: lights, brightness dependency, activating states, blocking states and a summary of the resulting switching behaviour that follows the form values immediately.
- The four brightness modes have clearer names and explanations (English and German) that follow the implemented behaviour, including unknown brightness and the manual override.
- Blocking area states are listed with translated names.
- The total lighting (ALL) is explained in its own block.
- The internal keys `light` and `light_groups` stay. Each function is still switched on separately under General → Features; no function is enabled by this update. Collapsing the section or a group keeps all unsaved changes.

## 1.7.0-rc.12 - 2026-12-01

Pre-release for practical validation. This is not a stable release. RC.12 fixes the panel cold start, reworks the aggregating sensors (grouped selection of 22 types, configuration version 2.12) and fixes the energy aggregate unit, the statistical attributes and aggregates that appear at runtime. Tested automatically with Home Assistant 2026.10.4; compatibility with the Home Assistant beta is not tested. The practical acceptance on Home Assistant OS is pending.

### Interface compared with 1.7.0-rc.11

- Config entry minor version 2.12 with a migration of the stored aggregate selection (see Upgrade notes). Entity IDs and unique IDs of existing aggregates are unchanged.
- Additive in `get_area_configuration`: `aggregate_selection` (catalog, defaults, stored legacy types, requirement and minimum rules; per Area and for new Areas) and `aggregate_sources` (suitable sources per loaded Area and type). The aggregates entry of `feature_options` no longer lists device class choices.
- New selector translation keys `aggregate_sensor_device_classes` and `aggregate_binary_sensor_device_classes` and two new `data_description` texts; new dashboard text keys for the aggregating sensors section.

### Changed

- **Aggregating sensors (behaviour change):** the selection is reduced to 22 types in five groups: room climate (temperature, humidity, illuminance; average), air quality (CO₂, CO, PM2.5, PM10, VOC, VOC parts; highest value), presence and room state (motion, occupancy, presence, window, door, optional opening; on when any source is on), safety (smoke, gas, moisture, CO alarm, optional safety; on when any source is on) and energy (optional power and energy; sum). New Areas select every non-optional type; power and energy are off by default. Other device classes are no longer offered. The catalog (`helpers/aggregate_catalog.py`) is the single source for the backend, the options flow and the panel.
- **BREAKING (behaviour change) – air pollutant aggregates:** CO₂, CO, PM2.5, PM10 and VOC aggregates report the highest source value instead of the average. Entity and unique IDs are unchanged, but the value differs as soon as an Area has more than one source. Automations with fixed limits react earlier, fan control that tracks one of these classes follows the highest room value, and long-term statistics show a step.
- Aggregates that Wasp in a Box (wasp and box classes), fan control (tracked device class) and the illuminance threshold read are created while these features are enabled, also when the type is not selected, and they need one suitable source instead of the configured minimum. Selected types keep the configured minimum. Without a suitable source nothing is created.
- Panel Area editor, section More: the device class lists of the aggregates settings are replaced by "Aggregating sensors": five collapsible groups with icon, description and selection count; per type a name, description, aggregation method, the number of suitable sources and the effective minimum; required types are locked and name the feature that needs them; a "No longer offered" group only when such types are stored; "Restore default selection" (keeps stored legacy types); a note that the source counts refer to the saved Area settings; Home Assistant's device class names for types outside the catalog; a warning about main meters and sub meters in the energy group. The section follows unsaved changes of Wasp in a Box, its classes, fan control and its tracked class, the illuminance threshold and the minimum. Saving, cancelling and conflict handling use the existing path of the Area editor. English and German.
- The legacy per-Area options flow offers only the catalog types (plus stored legacy types) with grouped labels.

### Fixed

- **Energy aggregate unit:** the energy aggregate keeps its total in kWh but published it with the most common source unit, so meters reporting Wh (for example smart plugs) showed a value 1000 times too small (1000 Wh + 2000 Wh appeared as "3.0 Wh"). It now always publishes kWh. Present since 1.6.9 (persistent energy totals), so installations updating from 1.6.18 are affected too. See the upgrade notes for existing values and statistics.
- Energy aggregate: `source_count`, `available_count` and `unavailable_count` were not updated when a source was added or removed while the total did not change.
- `minimum`, `maximum` and `spread` of numeric aggregates were calculated from the raw source values, without unit conversion and including sources with an incompatible unit (for example 20 °C and 68 °F gave a spread of 48). They now use the values the aggregate is calculated from: valid sources only, converted into the aggregate unit.
- A source reporting NaN or infinity made Home Assistant refuse the aggregate value, so the aggregate kept its old value. Non-finite readings are now left out; without a valid reading the aggregate has no value.
- Aggregates another feature needs did not work when their first source was added at runtime: a new sensor aggregate (for example the temperature tracked by fan control) was created but never added to Home Assistant, and Wasp in a Box ignored a door or wasp aggregate that did not exist at its setup. Both now follow such aggregates without a reload. The sensor aggregate part was present since 1.6.10.
- A source added at runtime to an existing binary aggregate was not evaluated (its changes were calculated but not published), and each re-added source added another listener. A binary aggregate whose last source is removed is now unavailable instead of keeping the last state of the removed source, the same as sensor aggregates.

- The panel stayed on its loading indicator when it was opened for the first time in a new browser document (for example after a browser restart) and appeared only after Home Assistant created it again, for example after switching to another dashboard and back. Home Assistant loads `adaptive-areas-loader.js` as a module script and creates the panel once the script's load event fires. That event does not wait for the loader's imports, so the panel element was created and received `hass`, `panel`, `narrow` and `route` before it was defined. These values became own properties of the element and hid the panel's `hass` setter after the definition, so the panel never started loading and sent no WebSocket request. The panel now takes over properties assigned before its definition when it is connected (`hass` last, because it starts loading). The loader is unchanged. The fault existed since the loader was introduced in 1.6.19-rc.15.

### Tests

- Aggregating sensors: catalog and defaults (`tests/test_aggregate_catalog.py`), migration, unit handling, pollutant maximum, requirements and Meta Areas on a real Home Assistant instance (`tests/test_aggregate_selection.py`, `tests/test_aggregate_minimum.py`), source counting (`tests/test_aggregate_sources.py`), and one set of requirement cases that the backend records and the panel must reproduce (`tests/test_aggregate_requirement_cases.py`, browser checks AS1–AS25 in `tests/frontend/run.mjs`).
- New browser regression checks `tests/frontend/cold-start.mjs`: they serve the real loader, entity picker and panel over HTTP with the cache headers of Home Assistant's static path, load the loader as a module script and create the element before its definition, as Home Assistant does. Covered: new document with a new profile and with the browser cache, early property assignment, take-over of all properties, one initialisation and one subscription, a later `hass` update, reconnecting the element, opening the panel again in the same document, tab navigation, delayed picker and panel modules and a delayed backend answer. The checks fail without the fix.

### Upgrade notes (aggregating sensors)

- Config entry version 2.12. Areas without a stored aggregate selection receive the former default selection, so every existing aggregate stays with its entity ID and unique ID. Explicit selections are unchanged. The migration runs once per entry; no registry entry is removed by the update.
- Types that are no longer offered (for example `current`, `pressure`, `ozone`, `connectivity`, `tamper`) stay active and appear in the panel under "No longer offered". Removing one and saving removes its aggregate entity; automations and dashboards using it stop working, and it cannot be selected again.
- Aggregates needed by Wasp in a Box, fan control or the illuminance threshold are created from a single suitable source. New entities can appear (for example a door aggregate in an Area with one door sensor), and fan control can start acting in Areas with one sensor of its tracked class. Switching such a feature off removes an aggregate that does not reach the configured minimum on its own; automations using it lose the entity.
- **Energy aggregates with Wh sources (affected installations only):** the value jumps once to the correct size at the update (for example from "3.0 Wh" to 3000 Wh). Home Assistant keeps the unit the entity had before (Wh) as its display unit and converts the corrected kWh value, so the unit of the long-term statistics does not change. The statistics and the Energy dashboard record the correction as one consumption step of the size of the former error; former values stay too small. Nothing is changed in the recorder automatically. To remove the step, use Developer tools → Statistics → adjust sum for the aggregate at the hour of the update. Aggregates whose sources report kWh are not affected.
- Downgrade: make a full Home Assistant backup first. Going back to 1.7.0-rc.11 keeps the stored selections (pollutants return to the average, one-source aggregates disappear); an Area saved under this version without a selection receives the former defaults when it is updated again. Details: `docs/source/features/aggregation.md`, "Downgrade".
- Check automations on the changed aggregates: numeric triggers and conditions on `…_aggregate_carbon_dioxide`, `…_carbon_monoxide`, `…_pm25`, `…_pm10`, `…_volatile_organic_compounds(_parts)` (now the maximum), and automations and dashboards on legacy aggregates you remove.

## 1.7.0-rc.11 - 2026-11-30

Pre-release for practical validation. This is not a stable release. RC.11 completes the overview of the panel: uniform Area cards without diagnostic notices, measurements, power and energy of existing aggregates, and the room usage of the last 24 hours. It also contains the Wasp in a Box, floor Meta Area and source-order fixes listed below. Light, climate and presence control logic is unchanged. Area Climate is unchanged.

### Upgrade

- Update through HACS and restart Home Assistant. Then close every open Adaptive Areas panel tab and reload the browser completely.

### Interface compared with 1.7.0-rc.10

- Unchanged: entity IDs and unique IDs of all remaining entities, devices, config entry and Area schema, services, events, WebSocket command types and parameters, Repair issue IDs.
- Extended (administrators only, additive): `get_overview` and the update events add `presence.entity_id` (the Area state entity) and `measurements` (entity IDs of existing temperature, humidity, power and energy sensor aggregates).
- Changed: `get_diagnostics` reports `empty_aggregate` with severity `info` (was `warning`) and `diagnostics_unavailable` with severity `error` (was `warning`), and adds `error_count`.
- New dashboard text keys for measurements, room usage and the analysis levels.

### Changed

- Area cards have the same width and height in each layout, also across floors; controls are aligned at the bottom of the card; the Area name is shortened with an ellipsis and shown in full as a tooltip.
- Area cards no longer show notice or warning lines, and the summary line no longer has a notices counter. Technical issues stay in the summary line; details are in the analysis.
- Brightness is shown as dark or bright in the status line and the illuminance in lx in the new measurement line.
- Analysis: information, warnings and errors are separated. Information (for example an aggregate without sources) is listed under "Information" and is no longer counted as a problem; the verdict reports problems only for warnings and errors.

### Added

- Measurement line on the Area card from existing aggregates: temperature in the Home Assistant temperature unit, humidity in %, illuminance in lx, current power in W and the energy meter total in kWh (labelled "total", not a daily value). Values are rounded uniformly and formatted with the user's number format; unavailable values are left out, never shown as 0.
- Room usage of the last 24 hours on the Area card: occupied periods on a common 24-hour axis, the total occupied time and unknown time shown separately. The data comes from one bundled request to the native Home Assistant history after the overview is shown; the overview does not wait for it. Without history nothing is invented ("No history in the last 24 h").

### Fixed

- Wasp in a Box never released an Area after a Home Assistant restart or an integration reload. The Area's occupancy aggregate contained the Area's own state sensor, and Wasp in a Box reads that aggregate as a wasp, so the occupied Area kept the wasp and the wasp kept the Area occupied, also after the door opened. An Area's binary aggregates no longer use the Area's own presence chain (Area state, BLE tracker monitor, Wasp in a Box sensor) as sources; the illuminance threshold stays a source. Meta Areas are unchanged.
- A floor Meta Area ignored a child Area that was loaded after it (legacy single-Area entries are set up in no fixed order, also at runtime): the floor's aggregates kept the child out until the next reload. A floor Meta Area now schedules its existing debounced reload for every Area loaded on its floor, like the interior, exterior and global Meta Areas do for theirs.
- The Area detail of the panel listed the presence sources in the setup order of the Areas, so the list changed between starts. It is sorted now, like the other source lists.
- Diagnostics classified an aggregate without sources and a failed diagnostics build both as warnings; see Changed.

### Upgrade notes

- An occupancy or presence aggregate that reached the minimum number of sources only through the Area's own state, BLE monitor or Wasp in a Box sensor is no longer created; Home Assistant removes its entity, and automations using it lose it. Entity IDs and unique IDs of the remaining aggregates are unchanged. No configuration migration.

## 1.7.0-rc.10 - 2026-11-30

Pre-release for practical validation. This is not a stable release. RC.10 redesigns the Adaptive Areas panel: navigation, Area cards, the Area configuration and the analysis. Only the panel changes. Light, climate and presence decisions, the backend, the configuration schema and all interfaces are unchanged. Area Climate is unchanged.

### Upgrade

- Update through HACS and restart Home Assistant. Then close every open Adaptive Areas panel tab and reload the browser completely.

### Interface compared with 1.7.0-rc.9

- Unchanged: entity IDs, unique IDs, devices, config entry and Area schema, services, events, WebSocket command types and parameters, Repair issue IDs.
- Changed (panel only): new dashboard text keys `navConfiguration`, `cfgMore`, `moreActions` and `featureRetainedHint`; the `dashboard` label reads "Overview" ("Übersicht").

### Changed

- One top navigation with Overview, Configuration and Analysis at the same position on every screen width. Global settings, Add Area, the integration page, Cleaning and Room usage are in the "More actions" menu. The previous grouped navigation and its mobile toggle are removed.
- Overview: a compact summary line (occupied, unknown, notices, technical issues) that also filters the cards; Meta Areas as one line each; floor Meta Areas in the floor heading. Area cards show the Area icon, presence, brightness, active secondary states, the light and climate control switches and a direct link to the Area configuration. A warning line is shown only when there is a problem.
- Switches: the native `ha-switch` is used when Home Assistant provides it; otherwise a switch with the same states is drawn. On uses the theme's primary colour, off is neutral, an unavailable entity gives a disabled switch with a reason. A click calls the service only; the switch moves when Home Assistant reports the new entity state.
- Area configuration: Area selector and section navigation (General, Presence, Light control, More features) on the left, the settings of the section on the right; on small screens the navigation is a 2×2 grid above the settings. All sections stay in one form, so unsaved changes are kept when the section changes. Sections of enabled features appear at once; disabled features are hidden and their settings are kept. Save and Cancel are active only when something changed and stay reachable at the bottom while scrolling. A changed section is marked; a validation error, also one reported by the browser for a hidden section, shows and marks the affected section. After saving, the editor stays on the Area.
- Analysis: status, current problems with Area, description, hint, an action to open the Area configuration and collapsed technical details; links to Repairs, System log, Logbook and the integration page.

## 1.7.0-rc.9 - 2026-11-29

Pre-release for practical validation. This is not a stable release. RC.9 fixes System Health and completes the feature settings in the panel. Light, climate and presence decisions are unchanged. Area Climate and Climate control are unchanged.

### Upgrade

- Update through HACS and restart Home Assistant. Then close every open Adaptive Areas panel tab and reload the browser completely.

### Interface compared with 1.7.0-rc.8

- Unchanged: entity IDs, unique IDs, devices, config entry and Area schema, services, events, WebSocket command types and parameters, Repair issue IDs.
- New (additive): `get_area_configuration` returns `feature_options` with the default values and choices of the feature sections.
- Changed: the Fan groups setpoint also accepts a whole number and stores it as a decimal number.

### Fixed

- System Health: the Adaptive Areas entry failed with `AssertionError` and the log showed `RuntimeWarning: coroutine 'async_register' was never awaited`. Home Assistant calls the registration synchronously; it is now a synchronous callback.
- System Health counted config entries as Areas. With the GlobalEntry, all Areas were reported as one regular Area without interior or exterior Areas. It now counts the configured Areas: regular, interior, exterior, Meta and floor Meta Areas.
- The panel offered every feature to Meta Areas, and saving a feature that is not available to Meta Areas failed. It now offers only the features available to the Area.

### Added

- The Area editor configures Aggregated sensors, Cleaning tracker, Fans, Area-aware media player, Presence hold switch, BLE tracking, Wasp in a box and Health. Their sections show the current settings or, for a newly enabled feature, the defaults. The media players of the Area-aware media player are limited to the Area. Settings are kept when a feature is disabled and enabled again.

## 1.7.0-rc.8 - 2026-11-29

Pre-release for practical validation. This is not a stable release. RC.8 fixes a frontend error that was reported in the system log during the RC.7 acceptance. Light, climate and presence decisions, the backend and all interfaces are unchanged.

### Upgrade

- Update through HACS and restart Home Assistant. Then close every open Adaptive Areas panel tab and reload the browser completely; the panel module URL carries the integration version, so the reload loads the RC.8 panel.

### Fixed

- The system log could show `Failed to execute 'define' on 'CustomElementRegistry': the name "adaptive-areas-panel" has already been used with this registry`. Every integration version loads the panel under its own versioned URL, so a browser tab that stayed open after an update ran the new panel module next to the old one, and the second registration failed. The panel element is now defined only when it does not exist yet, as the entity picker already did. A tab that stays open keeps the older panel until it is fully reloaded.

## 1.7.0-rc.7 - 2026-11-28

Pre-release for practical validation. This is not a stable release. RC.7 completes 1.7.0: it fixes the panel saves that stayed unanswered, finishes the update from 1.6.x, and simplifies the panel (thermostat presets as a selection, Area-scoped entity selection, light and climate control switches on the overview, one Analysis view, understandable save errors). Light, climate and presence decisions are unchanged.

### Upgrade

- Create a Home Assistant backup. Update through HACS and restart Home Assistant completely. Then close every open Adaptive Areas panel tab and reload the dashboard completely before the first configuration change; a tab that stayed open keeps running the older panel.

### Interface compared with 1.7.0-rc.6

- Unchanged: entity IDs, unique IDs, devices, config entry and Area schema, services, events, WebSocket command types and parameters, Repair issue IDs and categories, manifest dependencies.
- New (additive): the overview DTO and its update events have a field `automation` with the Light control and Climate control switch entity per Area. Administrators always receive the entity ID; other users only when Home Assistant grants them read access to that entity.
- Changed: `create_area`, `update_area`, `delete_area` and `update_global_configuration` answer after the reload of the Adaptive Areas entry instead of after every running Home Assistant task. A failed reload is returned as `{"base": "GlobalEntry reload failed (<state>)"}`.
- Changed (migration from single-Area entries only): light groups of an Area without a dark entity are stored with brightness mode `ignore` instead of `require_dark` or `dark_on_bright_off`.
- New: functional entries through the `logbook.log` service when the logbook is loaded. New panel and logbook texts in `dashboard_texts/`.

### Added

- Functional entries in the native Home Assistant logbook through `logbook.log`: a failed automatic switch-on or switch-off of a light group, a Climate control preset that could not be set, and the start and end of a manual light override. One entry per new failure state, no repeated identical entries. Texts follow the system language (German or English, English fallback; a language change applies after a restart). Technical details stay in the system log. Nothing is written when the logbook is not loaded.
- The overview shows a Light control switch on each Area card with light groups and a Climate control switch on each card with Climate control (Meta Area cards: Climate control only). They operate the existing control switch entities through `switch.turn_on`/`switch.turn_off`, show their real state, stay usable while off, and are shown disabled when the entity is unavailable or missing. Non-administrators see a switch only when Home Assistant grants them read access to its entity. The overview DTO has a new additive field `automation`.

### Changed

- The four analysis views (Light control, Climate control, Decision trace, Diagnostics) are replaced by one Analysis view: current status, current problems with Area and a hint for the fix, links to the native Home Assistant system log, Repairs and integration page (and the logbook when it is loaded), and closed troubleshooting details with one Area selection (light group control path, climate runtime, recent decisions), loaded only when opened. The configuration summaries and the repeated presence, Lux and threshold values of the old views are removed. All WebSocket commands and DTO fields are unchanged.
- Area editor: the feature selection is open directly below the general settings, followed by the sections of the enabled features (Light automation, Light groups, Area Climate, Climate control); presence and states follow. A feature enabled during editing opens its section. Cancel is also shown next to Save. The threshold check of Light automation runs only while Light automation is enabled.
- The Area editor offers only entities of the Home Assistant Area (an entity's own Area before its device's Area) for the light groups, the thermostat, the brightness sensor, excluded entities and keep-only entities, plus entities the Area includes explicitly. Light groups no longer offer the groups that Adaptive Areas creates itself. Meta Areas, included entities and global settings are not filtered. A stored entity outside the Area stays selected and is marked.
- Climate control presets are chosen from the presets that the selected thermostat offers (`preset_modes`) instead of being typed in. The lists follow a change of thermostat; a stored preset that the thermostat does not offer stays selected and is marked.

### Fixed

- Save errors in the panel are shown as understandable, translated sentences with the label of the affected field instead of technical field keys and English backend texts. An error of the global settings that concerned no single field was not shown at all; it is now shown above the global settings.
- Update from 1.6.x: light groups of an Area without a dark entity switched on with every activation in 1.6.18, because such an Area counted as dark. After the update they no longer switched on, because a missing brightness source is unknown. The migration now stores `ignore` for their `require_dark` and `dark_on_bright_off` groups, which keeps the previous behaviour. Areas with a dark entity keep their mode. Areas that were already migrated are not changed.
- Saving an Area or the global settings in the panel could stay unanswered: the button stayed disabled and the form stayed open, although the settings were already stored. The save waited for every running task of Home Assistant, for example an automation or script in a `delay` or `wait_for_trigger`. It now waits only for the reload of the Adaptive Areas entry. A save whose reload fails is reported as an error instead of as saved.
- Update from 1.6.x: the single-Area entries start together, and all but one failed with "Overwriting panel adaptive-areas" until the migration was run. The panel is now registered once.
- The migration Repair could stay open for as long as an unrelated automation or script was running. Its settle wait after the activation is now bounded.

### Known limitations

- Areas that were migrated with an earlier release candidate are not changed: a light group with `require_dark` or `dark_on_bright_off` and no brightness source still does not switch on automatically. Set its brightness mode to ignore or configure a brightness source; the `brightness_configuration` Repair points to it.
- A Climate control preset failure inside the thermostat's own handler is not seen, because the call is not blocking; it stays in the system log only.
- A change of the Home Assistant language applies to logbook texts after the next restart.
- Practical Home Assistant OS acceptance is pending; RC.7 is not approved for stable production use.

## 1.7.0-rc.6 - 2026-11-28

Pre-release for practical validation. This is not a stable release. Targeted corrections of configuration and validation faults found after 1.7.0-rc.5 (1.7.0-rc.2 to rc.5 are affected; 1.6.18 has no panel and is not affected). The automatic light, climate and presence control is unchanged; there is no migration and no new feature.

### Upgrade

- Restart Home Assistant after the update. Then close every open Adaptive Areas panel tab and reload the dashboard completely before the first configuration change. The panel is loaded with the integration version (`adaptive-areas-loader.js?v=<version>`), so a reloaded page gets the RC.6 panel; a tab that stayed open keeps running the older panel.

### Interface compared with 1.7.0-rc.5

- Unchanged: entity IDs, unique IDs, devices, config entry and Area schema (no migration), services, events, WebSocket command types, parameters and DTO fields, Repair issue IDs and categories, manifest, dependencies and CI.
- Changed (stricter): `adaptive_areas/create_area` and `adaptive_areas/update_area` refuse an enabled Climate control without a thermostat with the error `{"climate:entity_id": "climate_entity_required"}`; nothing is stored and the entry is not reloaded. A stored Climate configuration that is saved unchanged is not checked again, so older incomplete configurations do not block other changes.
- Changed (semantics of an existing payload): before, `features.light: {}` on re-enabling restored the parked Lux thresholds. Now `features.light: {}` means that Light automation is enabled without its optional Lux thresholds and removes them explicitly. The schema and the WebSocket commands are unchanged. The panel sends the parked values when they are retained unchanged and sends `{}` only after both threshold fields are explicitly cleared. Other parked features keep their existing restore semantics.
- Changed (correct values): the existing Repair checks of a GlobalEntry now evaluate every Area. Issues that were missing can now appear (feature configuration, brightness limits, Area Climate, missing or invalid Area Climate entities), and `no_presence_sources` is no longer reported when every Area has a presence source.
- New panel text: `climate_entity_required` in `dashboard_texts/`.

### Fixed

- Re-enabling a disabled feature in the panel lost its stored settings. The panel showed empty fields and saved them: all lamp assignments and non-default activations of the light groups, and the thermostat, presets and occupancy delay of Climate control. The panel now shows the parked settings (`retained_features`) when a feature is enabled again and sends them; the Light automation thresholds are shown instead of empty fields. An enabled feature without panel fields (for example Presence Hold) keeps its settings when it is switched off and on again before saving. A value cleared explicitly is saved as cleared. Settings already lost before this fix are not restored; only a Home Assistant backup has them.
- Clearing both optional Light automation threshold fields now keeps the explicit empty configuration instead of silently restoring the parked limits.
- An enabled Climate control without a thermostat could be saved through the panel, although the options flow requires one; the controller then did not start and only logged an error. It is now refused on every save path, also for Meta Areas.
- The Repair checks of a GlobalEntry read only the top level of the entry, where no Area configuration is stored: feature problems (Climate without thermostat, Wasp in a Box without aggregates, BLE trackers without trackers), missing brightness limits and Area Climate problems were never reported, and missing presence sources were reported although the Areas had sources. Every Area is evaluated now; the issue IDs stay one per entry and category. A GlobalEntry is evaluated at the successful end of each setup and reload, like a single-Area entry.

### Known limitations

- Settings lost with 1.7.0-rc.2 to rc.5 are not restored automatically; only a Home Assistant backup has them.
- An older panel that stays open across the update sends `light: {}` when Light automation is re-enabled; RC.6 stores that as cleared thresholds. Reload the dashboard completely after the update (see Upgrade).
- New Repairs can appear for configuration problems that earlier versions did not detect. The Repair text gives the number of affected Areas, not their names.
- Beta CI is blocked before test execution by an external dependency conflict: Home Assistant 2026.12.0b2 conflicts with `pytest-homeassistant-custom-component` 0.13.375, which pins Home Assistant 2026.10.4. Beta compatibility is therefore not claimed.
- Practical Home Assistant OS acceptance is pending (`docs/RC6_PRACTICAL_TEST_PLAN.md`); RC.6 is not approved for stable production use.

## 1.7.0-rc.5 - 2026-11-28

Pre-release for practical validation. This is not a stable release. RC.5 contains
verified lifecycle fixes and improved diagnostics, but the original Home Assistant OS
regression seen with RC.4 has not yet been proven fixed on a real installation.

1.7.0-rc.4 was published, but its practical validation on Home Assistant OS failed: the brightness-dependent light control of an Area still did not switch, and its accent group reported a manual override although nothing was switched by hand. The cause of that override is not yet proven. See `docs/CURRENT_STATE.md`.

### Interface compared with 1.7.0-rc.4

- Unchanged: entity IDs, unique IDs, devices, config entries and options, services, events and dispatcher signals, WebSocket command types and parameters, translations in `translations/` and `strings.json`, manifest, dependencies and CI.
- Extended (backward compatible): `get_light_runtime_status` `control_path.groups[]` gains `controlling`, `manual_override` and `last_decision`; decision trace entries (WebSocket and diagnostics export) gain `group`; new trace triggers `initial`, `automation_enabled`, `group_state_changed`, new decisions `manual_override_started` and `manual_override_ended`, new reason codes (all `TransitionReason` values, `stale_decision`, `ownership_conflict`, `command_pending`, `failed_not_retried`, `group_unavailable`, `initial_pending`, `control_switch_unknown`, `manual_on`, `manual_off`, `origin_user_account`, `origin_parent_context`, `origin_unattributed`); new panel texts in `dashboard_texts/`.
- No trace code of 1.7.0-rc.4 was removed. The codes `origin_user`, `origin_automation`, `override_restored` and `state_restored` existed only on the unreleased development branch and were renamed or removed before any release.
- Behaviour: the light group attributes `manual_override` and `controlling` keep their names but are no longer restored after a restart or reload (see Changed). The light control switch keeps restoring its own state.

### Changed

- A manual override of a light group now lasts for the current setup only. It is no longer restored after a Home Assistant restart or an integration reload, also when the Area is still occupied. A reload ends an override on purpose; the regular initial decision then applies to the current state. Within a running setup the override rules are unchanged.

### Fixed

- The initial light decision after a start or reload was lost when the native light group was not available yet (before Home Assistant has started), and it was taken although the light control switch, the presence or a needed brightness were still unknown. It now completes once its inputs exist and decides from the state at that moment; nothing earlier is replayed and a failed call is not repeated. The trace shows `initial_pending` with the missing input meanwhile.
- Unloading the integration while a Meta Area was extended left a clear timer of its presence entity running; a pending evaluation started by the removal of a child ran after the Meta Area's own cleanup. It is now cancelled with the entity.
- The trace reason of an automatic call reads "Service call sent (device state not confirmed)": a returned call is no proof that the device switched.
- Light group listeners (group state, Area state and presence activity) ran in Home Assistant's executor threads because they were not marked as callbacks, and read and wrote the group's override and decision state from there. They now run on the event loop. Light control rules are unchanged.
- An automatic light command to a light group that is unavailable (a native group is unavailable until Home Assistant has started) was traced as executed, although Home Assistant skips such a call without an error. It is now traced as skipped with the reason `group_unavailable`.
- The origin classes of a manual override claimed more than a Home Assistant Context proves. They are now `origin_user_account` (a call under a user account: frontend, app, API or voice assistant), `origin_parent_context` (a derived context, for example an automation, script or scene) and `origin_unattributed` (also an automation with a time or sun trigger).
- The decision trace in the panel lost the reason of every light group decision ("No reason recorded"). The public trace allowlist did not contain the reason codes of the shared light decision (`manual_override`, `no_transition`, `dark_on`, …) nor the triggers `initial` and `automation_enabled`. They are now passed through and labelled in English and German.

### Added

- The light diagnosis in the panel shows each light group on its own: its actual entity ID, state, automatic control, group-specific manual override and its last traced decision with the full reason. An override of the ALL group no longer looks like an override of the accent group. Light group entries of the decision trace name their group category.
- The decision trace records when a light group's manual override starts (with the change and its more precise origin class: user account, derived context, or not attributable) and when it ends (area clear or blocking state). No entity, user or context IDs are recorded.
- Additional lifecycle regression tests cover deterministic native light-group initialization, setup-generation-scoped overrides, pending initial decisions, failed calls, reloads, setup rollback and Meta Area presence cleanup.
- `docs/RC5_PRACTICAL_TEST_PLAN.md` defines the Home Assistant OS acceptance procedure for RC.5.

### Known limitations

- The original Home Assistant OS light-control regression is not yet proven fixed. The exact template light already works with RC.4 in the automated test environment, so practical validation on the affected installation is still required.
- A delayed device response without an attributable Home Assistant Context can still be treated as an external change.
- Beta CI is blocked before test execution by an external dependency conflict: Home Assistant 2026.12.0b2 conflicts with `pytest-homeassistant-custom-component` 0.13.375, which pins Home Assistant 2026.10.4. Beta compatibility is therefore not claimed.
- Practical Home Assistant OS acceptance is pending; RC.5 is not approved for stable production use.

## 1.7.0-rc.4 - 2026-11-27

Pre-release for practical validation. This is not a stable release. Practical validation on a Home Assistant instance is still pending; it is not yet proven that the fault seen in the RC.3 field test is fixed on Home Assistant OS.

Changes compared with 1.7.0-rc.3: corrections of the GlobalEntry entity identity and lifecycle after the RC.3 field test. No stored schema migration, no entity ID or unique ID migration.

### Fixed

- Generated entities belong to an Area through its Adaptive Areas device, identified by the stable Area ID. Before, name parts of unique IDs decided ownership: "Bad" owned the entities of "Bad OG", and a floor "OG" owned those of every "… OG" Area. A Meta Area's cleanup then removed its children's live entities, so every reload switched them between present and absent. This made light control appear to "work again" after a device assignment, which reloads the integration.
- Explicitly configured light group members create their groups even when no light is assigned to the Home Assistant Area.
- Light groups read the Area's actual light control switch. A renamed switch, or one that Home Assistant gave a suffix such as `_2`, enables and disables the automation; another entity with the default ID is never read.
- Presence Hold, BLE tracker, Wasp in a Box, Meta child states, fan, media player and switch groups, the illuminance threshold source and the dashboard resolve generated entities through the entity registry instead of composed entity IDs.
- Platform cleanup compares unique IDs, so renamed generated entities are no longer removed.
- Deleting an Area removes its generated entities and its device from the registries. Physical devices, other Areas and entities of other integrations are not touched. Leftovers of Areas deleted with an earlier version are removed on the next setup; generated entities without an Area device are left unchanged.
- A deleted Home Assistant Area or floor no longer stops the whole GlobalEntry. The other Areas run; the affected Area keeps its configuration and entities, and the `missing_area` Repair names the entry.
- The GlobalEntry no longer raises a false `missing_area` Repair issue.
- `reload_on_registry_change` and the registry reload references are read per Area.
- Starting Home Assistant no longer reloads the GlobalEntry a second time.
- A failed platform unload is reported as failed; Area deletion then reports an error.
- Deleting the last Area of a migrated GlobalEntry keeps the entry loaded.
- Migration verification identifies Areas by device, not by name parts.
- Area Climate reads the Area's actual Health sensor (`…_health_problem`, by unique ID). Before, it read `binary_sensor.adaptive_areas_health_<area>`, which never exists, so a Health alarm never raised `health_alert`. Areas with Area Climate and Area Health enabled now show this notice when the Health sensor is on.
- Renaming a Home Assistant Area or floor no longer changes entity IDs or unique IDs. The Area keeps the ID part its registered entities already use. Before (also in 1.6.18), a rename replaced all entities of the Area, so automations lost them.
- Two Areas whose names produce the same ID part (for example an Area and a floor both named "Keller", with different IDs) no longer share unique IDs. The Area added later uses its Area ID as ID part; existing Areas keep theirs.
- The GlobalEntry no longer offers the per-Area "Configure" dialog, which failed with an error. Its Areas are configured in the Adaptive Areas panel; legacy entries keep their options flow.
- Automatic removal of a removed Area's device and entities is skipped while a migration is unfinished, when the stored Area configuration or the global options are incomplete or inconsistent, and when a device's ownership is ambiguous (several Area identifiers or several config entries).
- A Meta Area's ALL light group exists on the first setup. Before, it appeared only after a second setup because the Meta Area read its children's groups from the registry before they were registered.
- An Area keeps its identity when single generated entities were removed from the registry; any of its remaining entities carries the ID part.
- Creating an Area whose ID belongs to a configured floor or Meta Area is refused with an explicit message.
- A structurally invalid stored Area configuration (not a mapping, empty, missing name, or an `id` that differs from its key) stops the GlobalEntry setup with an error naming the Area; nothing is set up as if it were valid and nothing is removed. An explicitly empty Area configuration is no longer mistaken for the entry's own data.
- Devices and entities of removed Areas are removed only at the end of a successful setup; a failed unload, a failed Area initialisation or a failed platform setup removes nothing.
- A configured Area whose Home Assistant Area is temporarily missing keeps its identity reserved; a new Area can no longer take over its registered entities.
- Internal references never fall back to another entity that holds a generated entity's default ID (for example a leftover entity holding the Presence Hold ID); such a source is skipped until the real entity is registered.

### Added

- The dashboard light status reports the actual light control switch (`control_path.control_switch`: entity ID and whether it is on). A light group whose registry entry has no loaded entity is shown as not present.
- Regression tests with real registries and a GlobalEntry (R01–R28), including a real native light group (group helper) whose membership changes at runtime.

### Upgrade notes

- Make a Home Assistant backup before installing.
- Existing entity IDs and unique IDs are kept; automations need no change.
- Leftover devices and entities of Areas deleted with an earlier version are removed on the first successful setup when their ownership is unambiguous. Check the entity list for unexpected `_2` entities and unavailable entities after the update.
- Rollback means restoring the backup or installing 1.7.0-rc.3.

### Known limitations

- An Area and a floor with the same technical ID cannot both be configured in the GlobalEntry (one key space in the stored configuration). No schema migration in RC.4.
- The global weather entity is stored and shown in the panel but has no runtime consumer.
- Validation against the Home Assistant 2026.12 beta is blocked by an upstream dependency conflict between Home Assistant 2026.12.0b2 and the test harness (`pytest-homeassistant-custom-component` 0.13.375 pins Home Assistant 2026.10.4); no beta test ran.
- The practical acceptance on Home Assistant OS (`docs/HANDOVER.md`) is pending.

## 1.7.0-rc.3 - 2026-11-25

Pre-release for practical validation. This is not a stable release. Practical validation on a Home Assistant instance is still pending.

Changes compared with 1.7.0-rc.2.

### Changed

- Automatic light control runs only through explicitly configured individual light groups (overhead, sleep, accent or task lights). The former policy-only control path is removed.
- Lamps that are in no light group are never switched automatically by Adaptive Areas, even when Lux limits are set. Manual operation of these lamps is unchanged. To keep automatic control, add the lamp to an individual light group of its Area. No default group is created.
- Automatic group commands are direct native Home Assistant light service calls with the group entity as target. The origin registry for automatic group calls is limited to the newest 256 context IDs.
- A physical light belongs to at most one individual light group. Shared lamps are refused on save; a stored or runtime conflict blocks automatic control and is diagnosed, never repaired automatically. ALL groups stay OFF-only.
- The dashboard light diagnosis shows the automatic control path (`control_path`) and the override state. The policy-only lamp list, the policy decision and the dispatch fields are removed from the status payload.
- Brightness has one classification (DARK, BRIGHT, UNKNOWN) from the Lux limits and the numeric Area illuminance sensor, or the global lux sensor. UNKNOWN is neither DARK nor BRIGHT. The four brightness modes keep their tasks: `ignore`, `require_dark`, `turn_off`, `dark_on_bright_off`.
- Decided: with `turn_off`, an occupied Area whose brightness is `unknown` switches its group on, as `ignore` does. `require_dark` and `dark_on_bright_off` do not switch on from `unknown`. A sensor outage alone never sends a command. 1.6.18 switched a `turn_off` group off in this case; the difference is intended.
- Without any brightness source, `require_dark` and `dark_on_bright_off` do not switch lights on. A repair reports the missing configuration.
- Meta-Areas: DARK when any relevant child is DARK; BRIGHT only when all relevant children are BRIGHT; otherwise UNKNOWN. A relevant child without a brightness source is UNKNOWN. Meta-Areas send no automatic light command.
- Meta-Areas publish `dark_started` and `dark_ended` on the `adaptive_areas_area_event` bus event when their derived brightness changes. Automations that listen to this event for Meta-Areas will see these events for the first time. No new event types.
- The public illuminance threshold entity is unchanged and informational. Area brightness and light control do not read it.
- A group already off no longer receives a redundant `turn_off` when the Area becomes occupied while bright.

### Fixed

- Meta-Area brightness no longer reports BRIGHT regardless of its children. A child with unknown brightness, or a missing child state, no longer makes the Meta-Area BRIGHT.
- Native repairs report incomplete brightness configuration (missing Lux limits, invalid limits, missing source, legacy `dark_entity` without limits). A repair disappears after the correction.
- Dead translation keys for `dark_entity` were removed. The stored key is still accepted; no stored configuration changes.

### Upgrade notes

- Check the Light diagnosis and the repairs after the upgrade.
- Lamps that were controlled through the former policy-only path must be added to an individual light group to stay under automatic control.
- Check automations that read Meta-Area `dark` or `bright` states or listen to `adaptive_areas_area_event`.
- Check `turn_off` groups in an Area with a sensor outage: they now switch on when occupied.
- Backup before upgrading; rollback means restoring the backup or installing 1.7.0-rc.2 with its configuration.

### Known limitations

- A native light group whose members change at runtime is checked on every automatic command. The check is covered by an automated test with a modelled native group; the behaviour with a real `light.group` configuration entry is not covered.
- The root cause of the original 1.6.18 report on a real Home Assistant OS installation is not proven.
- Meta-Area brightness stays UNKNOWN while any relevant child has no brightness source (intended).
- The practical acceptance on Home Assistant OS (30 cases, `docs/RC3_PRACTICAL_TEST_PLAN.md`) is pending.

## 1.7.0-rc.2 - 2026-11-24

Pre-release for practical validation. This is not a stable release. Practical validation on a Home Assistant instance is still pending.

Changes compared with 1.7.0-rc.1.

### Fixed

- Light control: explicitly configured light group members are honored, also when they are outside their Home Assistant area.
- Light ownership: a physical light is controlled by one Area only, across Areas.
- Light groups: an excluded lamp inside a nested Home Assistant light group is never switched through the group; such a configuration is refused on save.
- Automatic light commands no longer trigger a manual override. A real manual action still does.
- ALL group: its automatic OFF at final CLEAR is correct and never switches on.
- Light diagnostics show the actual control path: group control, ALL, policy-only lamps and blocked configurations.

### Added

- Area illuminance sensor: one optional numeric sensor per Area (domain `sensor`, device class `illuminance` or unit `lx`). Dashboard, Options Flow and the save validation use the same rules.
- The Area brightness classification is central: DARK and BRIGHT come from the Area sensor (or the global light sensor) and the configured light limits, with hysteresis. Without a configured limit the state is UNKNOWN; UNKNOWN is never read as dark or bright.

### Changed

- Feature visibility in the Area editor follows the local draft immediately. Nothing is saved until the regular save.
- Disabling a feature keeps its configuration (inactive). Enabling it again restores the settings.
- Presence domains: `binary_sensor` and `media_player` are the defaults. Device classes use the same selection as the domains; the default device classes are `motion` and `occupancy`.
- Default vacancy delay (presence release) is one minute.

### Compatibility

- `area_illuminance_sensor` and `retained_features` are additive optional configuration keys.
- No schema version increase and no migration is required.
- Legacy `dark_entity` values remain stored but are no longer evaluated. Binary darkness sources must be replaced by a numeric illuminance sensor where the Dark state is needed.
- Without configured brightness limits the brightness classification remains UNKNOWN.
- A configured but unavailable Area illuminance sensor does not fall back to the global sensor.
- Policy-only lamp control remains supported.

## 1.7.0-rc.1 - 2026-11-24

Pre-release for practical validation. This is not a stable release. Practical validation on a Home Assistant instance is still pending.

### Added

- Exclusive light group ownership: a physical light may belong to one individual light group only (ceiling, sleep, accent or task lights). The rule applies across Areas, including the global entry. Nested Home Assistant light groups are resolved to their physical members. The ALL group is excluded from this rule.
- Dashboard: lights that are already assigned to another individual light group are locked and name the owning group and Area.
- Server-side validation in the Options Flow and on dashboard save rejects conflicting assignments. Error messages are localised (English and German). A rejected save leaves the previous valid configuration unchanged.

### Changed

- Light control uses one event-driven decision path for automatic light groups: transition decision, dispatch, group command, execution.
- Transitions are decided explicitly, and redundant automatic switching commands are avoided.
- No automatic retries when the decision basis is unchanged. There are no additional timers, deferred queues or periodic reconciliation.
- Manual overrides and blockers are handled as separate states.
- ALL switches off automatically only. It never switches on automatically.
- Group control and policy-only control are separated. Lights of automatic groups are never policy targets.
- Brightness classification and UNKNOWN states are handled consistently. Missing sensor data is not guessed.

### Removed

- The retired option `vacancy_delay` (vacancy timer) has no effect any more. Existing stored values are tolerated and ignored.
- The internal vacancy helper module was removed. The vacancy OFF now follows the common decision path.

### Compatibility

- No schema change and no migration.
- Existing configurations with a light in more than one individual light group are **not** changed automatically. The affected groups are excluded from automatic actions as a whole. Conflict-free groups keep working. The conflict is reported as a runtime diagnosis.
- To resolve a conflict, remove the duplicate assignment in the dashboard or in the Options Flow. Manual control of the lights in Home Assistant remains possible.
- Later registry or membership changes are reported as runtime deviations. They are not repaired automatically.

### Known issues

- Home Assistant beta tests are blocked. The beta job fails with `ResolutionImpossible`, because the test harness `pytest-homeassistant-custom-component` 0.13.375 pins Home Assistant 2026.10.4. No beta compatibility is claimed.
- Home Assistant 2026.11.x has not been validated in practice. The automated stable target is Home Assistant 2026.10.4.
- The vacancy delay value is still shown read-only in the light control tab of the dashboard. It has no effect.
- The original field reports (an Area stays dark although the brightness is exceeded; lights do not switch on at a change from bright to dark) are not confirmed as resolved on a real instance.

### Tests

- Stable test suite (Home Assistant 2026.10.4, pytest-homeassistant-custom-component 0.13.375, Python 3.14): 957 passed.
- Browser harness: 398 of 398 checks passed.
- Coverage: 91 %.
- Lint: ruff, black and pre-commit passed.

## 1.6.19-rc.17 - 2026-11-22

### Added

- Brightness diagnostics in the dashboard, for test and diagnosis in a real Home Assistant instance:
  - Area detail shows the actual darkness source: the configured darkness entity with its state, the derived area status, and a note when no darkness entity is configured (the default assumption "dark" is labelled as such), when the entity is not found, or when it is unavailable (the last valid state remains).
  - Light automation shows the global light sensor with its entity ID, the current lux value, the stored on and off limits, the policy decision and reason code, presence, the light targets with their availability, and the active manual override mode.
  - Policy wish, override block and duplicate suppression are reported separately.
  - The dispatched action is labelled as a service call that was issued. It is not presented as a confirmed light switch. If no runtime record exists, it is shown as "not recorded".
  - The aggregation threshold sensor is shown as a separate configuration, with its own threshold and hysteresis, not mixed with the percentage hysteresis of the light automation.

### Fixed

- The dashboard consistency check read the darkness entity from the wrong configuration path and could never report a contradiction. It now reads the same path as the area logic (`secondary_states.dark_entity`).

### Compatibility

- No change to light switching, presence, dedupe or override rules. No schema change, no migration, no new persistence.
- The light runtime status now also contains entity IDs and stored limits. It is available to administrators only.

### Known issues

- The original field reports are not yet fixed or finally explained: the area stays dark although the expected brightness is exceeded, and the lights do not switch on at a change from bright to dark. This release is for targeted diagnosis in a real Home Assistant instance.
- Home Assistant stable tests passed. The Home Assistant beta test is BLOCKED by a test-infrastructure incompatibility and was not completed successfully. No beta compatibility is claimed.
- Real-world acceptance of the diagnosis is still pending.

## 1.6.19-rc.16 - 2026-11-22

### Added

- Percentage-based hysteresis for the light automation in the dashboard. The Area editor takes a threshold T in lx and a hysteresis H in percent. Stored limits: `on = T × (1 − H / 200)` (turn on below) and `off = T × (1 + H / 200)` (turn off above). Example: T = 100 lx, H = 20 % gives turn on below 90 lx and turn off above 110 lx. The display shows at most one decimal place; the calculation uses full precision without intermediate rounding.

### Compatibility

- Stored lux limits stay stored in `turn_on_below` and `turn_off_above`. No schema change and no automatic migration.
- Saving without changes leaves the stored limits unchanged.
- Changing only the threshold keeps the exact stored hysteresis; changing only the percentage recalculates from the exact threshold.
- Every valid stored pair (threshold greater than 0, 0 ≤ on ≤ off) is shown as a percentage. Invalid stored values are shown with both lux limits and are not overwritten silently; they are replaced only after an explicit user action.
- The backend accepts equal limits (0 % hysteresis).

### Limits

- H = 0 % is allowed: the light follows the threshold without a hold band.
- H = 200 % is allowed (turn on below 0 lx).
- T = 0 is not allowed; the backend rejects a stored threshold of 0.
- The aggregate threshold sensor is unchanged and keeps its own percentage hysteresis, which uses a different formula.

### Known issues

- Home Assistant beta tests are blocked by an incompatibility of the test harness (BLOCKED – TEST INFRASTRUCTURE INCOMPATIBILITY). The stable tests passed. No beta compatibility is claimed.
- The real-world acceptance of the percentage hysteresis in a Home Assistant instance is still pending.

## 1.6.19-rc.15 - 2026-11-22

### Fixed

- Automatic detection of suitable presence sensors: `binary_sensor` entities are discovered for the device classes `motion`, `occupancy` and `presence` without a manual include list. A missing device-class setting now falls back to these defaults instead of detecting nothing.
- Exclusion rules: `exclude_entities` always wins over `include_entities`, also for entities that are known only from loaded Area entities.
- Misleading presence hint when changing the domain selection: unsaved changes show a neutral note; the definitive warning appears only for the saved configuration without an effective presence source.

### Changed

- Entity selection is unified in one component (`aa-entity-picker`): searchable, single and multiple selection with chips, keyboard operation (arrow keys, Enter, Escape, Tab) and a stored-value safe 200-option limit. It is used for include, exclude, presence control, keep-only, darkness, accent and sleep entities, the Area temperature and humidity sensors, outdoor and surface sensors, relevant windows, the weather entity, the global light sensor, the climate entity and the lights of light groups.
- Form layout: consistent field heights, labels above fields, checkboxes aligned with their labels, and clearly separated section headings.
- The panel loads its JavaScript through a versioned loader. Updates load the JavaScript that belongs to the installed integration.
- Keyboard and basic accessibility: combobox roles, labelled remove buttons, status messages for selection changes.

### Compatibility

- `media_player`: only `playing` counts as a presence activity indicator. A media player that is `on` but idle is no longer presence. Existing configurations are kept; there is no data migration.
- `remote`: never discovered automatically. A remote counts only when it is explicitly included in the Area.
- Stored configuration values, including unsupported presence domains and values outside the current filters, are kept.

### Known issues

- Home Assistant stable was tested successfully. The automated Home Assistant beta test could not run successfully because of an incompatibility of the test harness with the beta release; it is blocked and not passed. No beta compatibility is claimed.
- Not yet verified: the real Home Assistant interface, a true 200 % browser zoom, a screen reader, and behaviour with real presence sensors.
- The status error observed on the test instance (a configured source shown as `unknown`) was not explained by this release.

## 1.6.19-rc.14 - 2026-11-22

### Added

- The native Home Assistant diagnostics of an Area include `presence.evaluation`: configured domains, device-class filter, manual include and exclude counts, each presence source with domain, device class, status, origin (manual or automatic), evaluation and raw signal, the presence control gate, the raw signal, the confirmed occupancy, the dashboard state and a reason code. Entity IDs are not exported.

### Compatibility

- The presence logic is unchanged. Existing diagnostic keys are unchanged; `presence.evaluation` is additional.
- A closed presence control gate does not confirm occupancy. The dashboard may still show `clear` when the Area is reliably not occupied; `unknown` only when no source is evaluable.

### Known issues

- The status error observed on the test instance (a configured source shown as `unknown`) is not yet explained. Use the new diagnostics to identify the cause.

## 1.6.19-rc.13 - 2026-11-22

### Added

- Presence domains in the Area editor are a checkbox dropdown offering exactly `binary_sensor`, `device_tracker`, `media_player` and `remote`. Several domains can be selected at once; the closed dropdown lists the selection.
- Entity lists (include, exclude, presence release, keep-only) are collapsed by default and show the number of selected entities.
- The Area editor shows a factual hint when the saved Area has no effective presence source.

### Changed

- Light limits are edited as threshold and hysteresis and stored unchanged as `turn_on_below` and `turn_off_above`.
- The global light sensor accepts sensors with device class `illuminance` or the exact unit `lx`.
- Lux inputs are compact numeric fields.
- Light groups are nested, keyboard-operable sections with item counts.

### Fixed

- Explicitly included presence entities without a registry entry are used as presence sources.
- Explicitly included presence sources bypass the `binary_sensor` device-class filter; exclusions still win.
- Explicitly included light entities without a registry entry are light targets.
- Entity selectors and lux inputs no longer overflow narrow containers.
- Integration translation files passed Home Assistant's hassfest validation again: the dashboard texts moved from the custom `dashboard` category in `translations/*.json` to `dashboard_texts/*.json`, loaded through `adaptive_areas/get_dashboard_texts`. The texts are unchanged.

### Compatibility

- Stored presence domains outside the four offered domains are kept and flagged. They are not deleted or migrated, and they are ignored by presence evaluation.
- The backend rejects a presence domain only when a save newly adds it. Explicit removal is allowed.
- An empty presence domain selection is allowed.
- Stored light limits are unchanged.

### Validation

- 660 Python tests passed (pytest-homeassistant-custom-component, Home Assistant 2026.10.4 test framework).
- 333 browser harness checks passed (headless Chrome with a simulated Home Assistant `hass` object and backend-generated fixtures).
- Ruff, Black, JSON validation and `git diff --check` passed. The repository pre-commit hooks passed on the staged files.

### Known limitations

- Not yet run in a real Home Assistant installation: presence domain dropdown, collapsed entity lists, saving with a real presence sensor, the configured lux sensor on the test instance, and browser zoom at 200 %.
- Opening the presence domain dropdown with very long entity IDs is not covered by the browser harness.
- The presence hint reflects the saved configuration, not unsaved form changes.

## 1.6.19-rc.12 - 2026-11-21

### Added

- Dashboard 2.0 Intelligence Center: the overview groups areas by floor, shows presence as occupied, not occupied or unknown, and marks technical issues, notices and unknown data separately. Meta-areas are aggregated and not counted in the physical figures.
- Native Home Assistant translations: all dashboard texts (English and German) are loaded through `frontend/get_translations` from `translations/en.json` and `translations/de.json`, with English as the fallback.
- Collapsible navigation on narrow containers, with keyboard and touch support.
- Central area editor with progressive disclosure: basic, function and advanced settings are grouped; validation errors open the section that contains the field.
- Decision trace and diagnostics with a clearer structure: each entry shows its decision, outcome and reason; diagnostics group technical issues, data availability and details.
- Backend diagnostics and overview data: explicit `presence.state` (`unknown` when no source is available), physical presence counts, floor metadata and Meta-area membership. Existing fields keep their meaning.

### Changed

- The area editor warns before a view switch or another area discards unsaved changes; a cancelled switch keeps the draft.
- Empty feature entries (a feature enabled without settings) count as changes of the editor draft.
- Language changes re-render the dashboard without losing an open draft, focus or section state.
- Area cards, trace entries and diagnostics wrap long values on small screens.

### Fixed

- Unsaved area changes were lost silently when the view was switched.
- A feature enabled without settings was not detected as a change.
- Areas without an available presence source were shown as not occupied; they are now shown as unknown.
- Environment values without notices were hidden on the dashboard.
- Area cards overflowed their track by a few pixels at 320 px width.
- Two text colours on the light theme did not reach the WCAG 2.2 AA contrast ratio of 4.5:1.

### Validation

- 635 Python tests passed (pytest-homeassistant-custom-component, Home Assistant 2026.10.4 test framework).
- 294 browser harness checks passed (Chromium with a simulated Home Assistant `hass` object and backend-generated fixtures).
- Repository pre-commit hooks passed.

### Known limitations

- Not yet run in a real Home Assistant installation: panel registration, the translation request in a live instance, language switching, WebSocket reconnect, real theme contrast and browser zoom at 200 %.
- Home Assistant 2026.8.0 compatibility is not verified at runtime.
- The three persisted fan lists stay excluded from the dashboard.
- Pre-release for testing and feedback.

## 1.6.19-rc.11 - 2026-11-19

### Added

- Dashboard 2.0: the area overview shows occupancy, configured light and climate activation, and sleep and extended state, using backend values only.
- Dashboard 2.0: light and climate runtime status, with dedicated light (policy and light groups) and climate configuration tabs. These tabs are administrator-only.

### Changed

- Dashboard 2.0: the thermostat selection shows friendly names; the entity id stays as fallback.
- Dashboard 2.0: visible panel texts are localized in English and German; empty states for light and climate control point to Areas → Features.
- Coalesce meta-area source refreshes to reduce repeated work.

### Fixed

- Dashboard 2.0: the global settings tab and the area editor were missing after an unreleased Dashboard 2.0 change. Both are restored.
- Saving an Area keeps its light, light group and climate configuration.
- Global settings: an unchanged, currently unavailable entity reference no longer blocks saving the other setting. Explicit removal still works.
- Avoid missing-name errors in config entry and registry listener logging.
- Refresh and remove meta-area sources after child entity registration and removal.
- Handle delayed area assignment during migration verification.
- Update device registry usage for Home Assistant 2026.10.
- Declare the `http` dependency for hassfest validation.

### Validation

- 563 tests passed against Home Assistant 2026.10.4.
- 562 tests passed and 1 skipped against Home Assistant 2026.8.1.
- Repository pre-commit hooks passed.

### Known limitations

- Visual acceptance in a real Home Assistant installation is pending.
- Dashboard localization currently supports English and German.
- Configuration tabs require administrator privileges.
- Pre-release for testing and feedback.

## 1.6.19-rc.6 - 2026-11-15

### Changed

- Redesign the Adaptive Areas panel with role-aware navigation, a whole-home
  summary, dense feature-aware Area cards, and responsive layouts.
- Move diagnostics into the admin settings view while keeping dashboard reads
  available to normal users.

### Validation

- 323 tests passed against the configured Home Assistant stable environment;
  1 test skipped.
- Repository pre-commit hooks and the whitespace check passed.

## 1.6.19-rc.5 - 2026-11-15

### Added

- Add read-model controls for configured lights and Adaptive Areas switches to
  the dashboard, using Home Assistant's service and entity-permission model.

### Validation

- 323 tests passed against the configured Home Assistant stable environment;
  1 test skipped.
- Repository pre-commit hooks and the whitespace check passed.

## 1.6.19-rc.4 - 2026-11-15

### Changed

- Enrich dashboard Area cards with existing presence coverage, light groups,
  public environment assessments, room usage, cleaning, and source coverage.
- Keep the presentation feature-aware and Home Assistant theme-native.

### Validation

- 322 tests passed against the configured Home Assistant stable environment;
  1 test skipped.
- Repository pre-commit hooks and the whitespace check passed.

## 1.6.19-rc.3 - 2026-11-15

### Fixed

- Keep dashboard diagnostics available when an optional Area diagnostic cannot
  be mapped, while reporting a compact warning for the affected Area.
- Show unavailable sources and empty aggregates as compact dashboard issues.

### Changed

- Separate the dashboard overview, Area list, Area details, and Diagnostics
  into distinct, localized Home Assistant-native views.

### Validation

- 322 tests passed against the configured Home Assistant stable environment;
  1 test skipped.
- Repository pre-commit hooks and the whitespace check passed.

## 1.6.19-rc.2 - 2026-11-15

### Fixed

- Restore the Adaptive Areas dashboard WebSocket command handlers by applying
  Home Assistant's required decorator order.
- Keep the overview visible when live-update subscription fails and show a
  controlled command/error-code message for dashboard requests.
- Use the installed integration version for the dashboard frontend asset URL.

### Validation

- 319 tests passed against the configured Home Assistant stable environment;
  1 test skipped.
- Repository pre-commit hooks and the whitespace check passed.

## 1.6.15 - 2026-10-20

### Fixed

- Preserve the prioritized order of public environment notices without a
  second alphabetical sort or order-destroying deduplication.
- Keep coverage notices last and limit public notices to the three most useful
  messages.
- Use stable singular/plural pollutant wording and severity-aware wording for
  very high pollutant values.

### Validation

- 301 tests passed against the configured Home Assistant stable environment;
  1 test skipped.
- Repository lint checks passed.

## 1.6.14 - 2026-10-20

### Added

- Add graduated environment assessment quality from basic climate sensing to
  comprehensive indoor/outdoor coverage.
- Keep temperature and humidity useful as the minimum environment assessment
  without presenting missing air-quality data as good.
- Add actionable humidity, mould-risk, and outdoor-air ventilation notices.

### Validation

- 297 tests passed against the configured Home Assistant stable environment;
  1 test skipped.
- Repository lint checks passed.

## 1.6.13 - 2026-10-20

### Fixed

- Prefer real rolling pollutant averages while marking live-value fallbacks as
  `instant_indicative` instead of presenting them as official 8-/24-hour means.
- Expose deterministic indoor and outdoor sensor-source mappings, including
  configured sources that are temporarily unavailable.
- Recommend brief ventilation when elevated CO2 conflicts with unfavorable or
  hazardous outdoor air quality.

### Validation

- 292 tests passed against the configured Home Assistant stable environment;
  1 test skipped.
- Repository lint checks passed.

## 1.6.9 - 2026-10-15

### Fixed

- Keep Adaptive Areas energy aggregates monotonic across unavailable sources,
  source resets, unit changes, and Home Assistant restarts.
- Persist per-source energy baselines and aggregate totals while preserving
  existing entity IDs and Energy Dashboard compatibility.

### Validation

- 291 tests passed against the configured Home Assistant stable environment;
  1 test skipped.
- Repository lint checks passed.

## 1.6.6 - 2026-09-21

### Fixed

- Limit automatic light control to lights explicitly assigned to Light Group
  categories.
- Keep unconfigured Area lights unchanged when an Area clears or its light
  policy is re-evaluated.
- Build the parent All Lights group from the deduplicated union of configured,
  valid category members while preserving activation, brightness, blocking,
  presence-activity, and manual-override behavior.

### Validation

- 276 tests passed against Home Assistant 2026.9.0, including configured scope,
  CLEAR, BRIGHT, blocking-state, presence-activity, empty configuration,
  duplicate membership, and removed-entity regressions.
- Repository-wide Ruff, Black, JSON, and whitespace checks passed.

## 1.6.5 - 2026-09-21

### Fixed

- Make `device_tracker` entities already discovered for an Area contribute to
  occupancy when their state is `home`.
- Preserve the 1.6.3 Area assignment and source discovery behavior while
  retaining domain-specific runtime evaluation.
- Keep presence-control entities as a separate confirmation mechanism and
  preserve the optional Area-ID and Area-name tracker states.

### Validation

- 274 tests passed against Home Assistant 2026.9.0, including tracker source
  counts, activity reports, presence control, Keep-Only, clear timeouts, and
  cross-Area discovery isolation.
- Repository-wide Ruff, Black, JSON, and whitespace checks passed.

## 1.6.4 - 2026-09-21

### Fixed

- Evaluate presence sources with domain-specific state semantics instead of a
  shared global active-state list.
- Resolve room-level `device_tracker` states deterministically against the
  configured Home Assistant Area ID or Area Registry name.
- Keep `home`, `not_home`, `work`, and `school` tracker states from occupying a
  room while retaining trackers as regular presence sources and optional
  presence-control entities.
- Keep source discovery, runtime activity, source counts, and configuration
  choices consistent without adding entities or heuristic person matching.

### Validation

- 269 tests passed against Home Assistant 2026.9.0, including tracker room
  states, global location states, source counts, presence control, Meta Areas,
  BLE tracking, Wasp in a Box, and existing presence behavior.
- Repository-wide Ruff, Black, JSON, and whitespace checks passed.

## 1.6.3 - 2026-09-12

### Fixed

- Apply the presence-control gate to source activity as well as occupancy.
- Ignore blocked active sensor reports, including unchanged reports, without
  updating activity timestamps or reasons or publishing presence activity.
- Preserve pending clear timeouts and prevent activity-driven light group
  reactivation while the presence-control gate is closed.
- Re-evaluate occupancy when the gate opens without generating artificial
  source activity; preserve the existing OR semantics for control entities.

### Validation

- 250 tests passed against Home Assistant 2026.9.0, including gate states,
  repeated reports, clear timeouts, Meta Areas, and light group regressions.
- Ruff, Black, and whitespace checks passed.

## 1.6.2 - 2026-09-08

### Fixed

- Re-evaluate real-area child light groups on presence activity, including
  unchanged active sensor reports, without artificial occupancy transitions or
  additional public area events.
- Turn on every target light when a group is only partially on, while skipping
  groups whose members are already on.
- Preserve activation conditions, brightness modes, blocking states, and manual
  overrides during activity-driven control.
- Suppress duplicate turn-on calls when occupancy transitions and presence
  activity occur together; expose activity decisions in the existing trace.

### Validation

- Regression coverage for repeated presence reports, partial groups, duplicate
  triggers, activation conditions, brightness modes, and manual overrides.

## 1.6.1 - 2026-09-06

### Fixed

- Applied the required source formatting to the Meta Area summary helper so the
  packaged release passes every repository quality gate.

## 1.6.0 - 2026-09-06

### Added

- Explainable Area presence state with source counts, timestamps, transition
  reasons, active states, and public `adaptive_areas_area_event` events.
- Meta Area status and cleaning summaries derived from existing child Areas.
- Deterministic environment recommendations and aggregate quality attributes.
- Capability counts in the configuration flow plus richer diagnostics and
  system health data.

### Changed

- Consolidated cleaning information into the canonical cleaning-due binary
  sensor, including state, elapsed and remaining minutes, and capped score.
- Updated English and German translations and feature documentation.

### Removed

- Removed the redundant room-usage score sensor. Existing entity-registry
  entries are cleaned up automatically; automations should use the cleaning-due
  binary sensor and its attributes instead.

### Validation

- Passed the complete test suite against Home Assistant 2026.9.0.
- Passed all repository lint checks.
