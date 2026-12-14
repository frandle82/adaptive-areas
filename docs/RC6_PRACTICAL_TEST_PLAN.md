# RC.6 practical acceptance plan (real Home Assistant OS)

> **Historical test plan.** It describes the state at its own date, not current behaviour or open work.
> Current facts: [CURRENT_STATE.md](CURRENT_STATE.md).

Status: planned, not executed. Installation needs a separate release and installation approval. The 21/21 checks of the RC.5 acceptance stay evidence for RC.5 only; they do not count as RC.6 checks.

RC.6 changes the Area editor (parked feature settings), the save validation of Climate control and the evaluation of the existing Repair checks. Light and climate control logic is unchanged.

If a fault occurs: first save the diagnostics export, the Area configuration (panel), the Repairs list and the logbook. No manual change of `.storage`.

## Preparation

1. Full HAOS backup.
2. Diagnostics export of the GlobalEntry with RC.5.
3. Note the current Repairs list of Adaptive Areas (screenshot).
4. Install RC.6 through the usual HACS update (only after approval) and restart Home Assistant completely.
4a. Close every open Adaptive Areas panel tab and reload the dashboard completely (hard reload) before the first configuration change. A tab that stayed open across the update still runs the RC.5 panel; it sends `light: {}` when Light automation is re-enabled, which RC.6 stores as explicitly cleared thresholds.
4b. Check the installed version: Settings → Devices & services → Adaptive Areas shows `1.7.0-rc.6`; the browser's network view loads `adaptive-areas-loader.js?v=1.7.0-rc.6`.

## 1. Restoring parked settings (test Area)

5. Light groups: configure two groups with lamps, non-default activation, blocking states and brightness mode; save.
6. Disable Light groups, save, close the editor, open it again, enable Light groups: every lamp and every group setting is shown; save; reopen: unchanged.
7. Same for Climate control (thermostat, presets, occupied delay) and Light automation (threshold and hysteresis shown, not empty).
7a. Re-enable Light automation, clear both threshold and hysteresis, save and reopen: both stay empty; reload the integration and reopen once more: they are still empty and no parked limits return.
8. Disable and enable a feature without saving in between: values unchanged. Change a value, disable, enable: the change is still there.
9. Cancel after enabling: nothing changes (reopen and compare).
10. Reload the integration, then restart Home Assistant: the restored settings are kept; light groups and the climate control switch exist.

## 2. Validation

11. Enable Climate control without a thermostat and save: a clear message, nothing saved (reopen and compare); other changes in the same save are not stored either.
12. Select the thermostat and save: accepted.
13. Clear the thermostat of an enabled Climate control: refused, nothing saved.

## 3. Repairs

14. In a test Area, enable Wasp in a Box without aggregates (or BLE trackers without trackers): one Repair "invalid feature configuration" appears after saving.
15. A second test Area with the same kind of problem: still one Repair, the count is 2.
16. Fix one Area: the Repair stays with count 1; fix the second: the Repair disappears.
17. Check the RC.5 list from step 3: a former `no_presence_sources` Repair disappears when every Area has a presence source; any new Repair names a real configuration problem.
17a. Reload the integration with two simultaneous problems, then restart Home Assistant completely: exactly the same single per-category issues and counts return, with no duplicates. Fix the problems independently again.

## 4. Compact runtime regression

18. Bright to dark while occupied: exactly one ON.
19. Dark to bright while occupied (`dark_on_bright_off`): exactly one OFF.
20. Clear to occupied while dark: ON.
21. Occupied to clear while dark: OFF (ALL).
22. Manual override: switch a group by hand while occupied; no automatic switching until clear.
23. Reload and restart: no switching without a state change; the initial decision follows the current state.
24. Meta ALL with partial occupancy: no OFF while a child Area is occupied.

## 5. Wasp in a Box after restart and reload (fix released in 1.7.0-rc.11)

Status for 1.7.0-rc.12: **pending, not executed** (regression check). The fix "prevent self-referencing presence sources" was released with 1.7.0-rc.11 (CHANGELOG, 1.7.0-rc.11). Results of the rc.11 acceptance are evidence for rc.11 only and are not carried over to rc.12. Automated coverage: `tests/test_aggregate_own_sources.py` (first setup, reload, restart).

Test Area: Aggregation and Wasp in a Box enabled, at least one motion and one door sensor (if the Area has only one of each, set the aggregate minimum to 1).

25. Before the test: note the Area's occupancy and presence aggregates and their `entity_id` attribute.
26. Detect presence (motion) with the door closed: Area occupied, Wasp in a Box on.
27. Restart Home Assistant (repeat once with an integration reload instead of a restart). With the door still closed and no motion, the Area stays occupied (wasp in the box).
28. Open the door and leave the Area without further motion: Wasp in a Box turns off, the Area clears after its configured timeout. Before the fix it stayed occupied.
29. The occupancy and presence aggregates list only real sensors in `entity_id`, never the Area state, BLE monitor or Wasp in a Box sensor; automations that used an aggregate which disappeared are noted.

## 6. Meta Area reloads with late child Areas (fix released in 1.7.0-rc.11)

Status for 1.7.0-rc.12: **pending, not executed** (regression check). The fix "reload floor Meta Areas for children loaded later" was released with 1.7.0-rc.11 (CHANGELOG, 1.7.0-rc.11). Results of the rc.11 acceptance are evidence for rc.11 only and are not carried over to rc.12. Relevant for installations with several Adaptive Areas config entries (before the GlobalEntry migration) and for Areas added at runtime.

30. After a Home Assistant restart: every floor, interior, exterior and global Meta Area lists all its child Areas (presence sources and aggregate `entity_id` attributes), including Areas whose entries finished last.
31. Add or reload a single child Area at runtime: the Meta Areas of its floor and type include it within a few seconds.
32. No reload cascade: in the log, each affected Meta Area reloads once per start or child load; no repeated reloads while nothing changes (watch for 10 minutes of normal operation).
33. Floor presence: occupying a child Area makes its floor Meta Area occupied; clearing all children clears it.
34. Start and load time: note the time until the Adaptive Areas entities are available after a restart, compared with rc.10.

The scope of a renewed stability observation is decided separately after the final diff review.

## 7. RC.11 overview (pending)

Status: **pending, not executed.** Covers 1.7.0-rc.11 together with the still pending RC.10 acceptance, sections 5 (Wasp in a Box) and 6 (Meta Area reloads).

35. Area cards: same width and height on desktop, tablet and phone, across floors; no text, status dot, icon or switch outside a card; no notice or warning line on any card; no notices counter in the summary line.
36. Presence (occupied, clear, unknown) and all active secondary states are visible on each card; only configured and enabled controls are shown, switched-off controls stay operable, switches follow the real entity state.
37. Measurement line: temperature in the Home Assistant unit, humidity %, lx, power W, energy kWh "total"; values match the aggregate entities; unavailable values are left out.
38. Room usage: bars and total occupied time match the logbook of the Area state for the last 24 hours; unknown periods are hatched; an Area without recorder history shows "No history in the last 24 h".
39. Opening the panel: the overview appears without waiting for the history; exactly one `history/history_during_period` request (browser developer tools, WebSocket frames).
40. Analysis: an aggregate without sources is listed under "Information" and does not count as a problem; unavailable sources are warnings.
41. Light and dark theme on desktop and phone.

## 8. Panel cold start (1.7.0-rc.12)

Status: **pending, not executed.** Applies to 1.7.0-rc.12, which contains the fix "restore properties assigned before custom element upgrade" (CHANGELOG, 1.7.0-rc.12). Finding from the 1.7.0-rc.11 acceptance: the first opening of the panel in a new browser document showed only the loading indicator (measured: 200 s until it appeared); later switches took about 1 s. Automated coverage: `tests/frontend/cold-start.mjs` (headless Chrome with a simulated backend; not a real Home Assistant frontend).

42. Quit the browser completely (all windows; on a phone also close the app or tab).
43. Start the browser, open Home Assistant and open Adaptive Areas directly: by its URL (`/adaptive-areas`) and, in a second attempt after another full quit, through the sidebar.
44. The overview appears without first switching to another dashboard and back. Note the time from opening to the visible overview.
45. Browser developer tools before opening: Console has no errors from Adaptive Areas. WebSocket frames (Network, `/api/websocket`, filter `adaptive_areas`): `get_dashboard_texts`, `get_overview` and, for administrators, `get_area_configuration` are each sent once, followed by exactly one `subscribe_updates`.
46. Switch to another dashboard and back, then open the configuration and analysis tabs and return to the overview: the panel behaves as before (no repeated loading indicator beyond a short reload, no second subscription in the WebSocket frames).
47. Leave the panel tab in the background for more than 5 minutes, then bring it back: the overview is shown again without a manual reload.
48. Repeat 42 to 46 on desktop and on a phone (Home Assistant Companion app or mobile browser).

## 9. Aggregating sensors (1.7.0-rc.12)

Status: **pending, not executed.** Applies to 1.7.0-rc.12 with the aggregating sensors rework and its fixes (CHANGELOG, 1.7.0-rc.12). Automated coverage: `tests/test_aggregate_catalog.py`, `tests/test_aggregate_selection.py`, `tests/test_aggregate_minimum.py`, `tests/test_aggregate_sources.py`, `tests/test_aggregate_requirement_cases.py`, browser checks AS1–AS25 in `tests/frontend/run.mjs` (headless Chrome, simulated `hass`, no Home Assistant theme). Record for every item: result, date, Home Assistant version, screenshot or diagnostics export on failure.

Preparation:

49. Full backup. With the previous version: diagnostics export of the GlobalEntry; list of all `adaptive_areas_aggregates_*` entities with entity ID, unique ID and state.
50. Note automations, scripts and dashboards on aggregates, especially CO₂/CO/PM/VOC limits, fan control tracking a pollutant, and occupancy or presence aggregates.
51. Choose test Areas: one with several CO₂ (or other pollutant) sensors, one with Wasp in a Box and exactly one door and one motion sensor, one floor or interior Meta Area with at least two members.

Migration:

52. Install the build. The GlobalEntry loads without errors or Repairs; config entry version 2.12 (diagnostics).
53. Every aggregate from item 49 still exists with the same entity ID and unique ID; none shows "not provided".
54. Area editor → More → Aggregating sensors: migrated Areas show their former types checked (including power and energy where they existed); stored types outside the catalog appear under "No longer offered", checked.
55. Restart Home Assistant and reload the integration: 53 and 54 unchanged; the selection is not migrated again.

Area editor:

56. Five groups (room climate, air quality, presence and room state, safety, energy) with icon, description and "n of m selected"; groups open and close; per type name, description, method and "Suitable sources: n · minimum m" matching the real sensors of the Area; the note "Suitable sources are counted for the saved Area settings." is shown, and after adding an included entity without saving the note says that the counts follow after saving. The energy group and its types warn about main meters and sub meters.
57. Change the minimum without saving: the shown minimum and the "not created yet" hints change immediately.
58. Enable Wasp in a Box without saving: door, motion and occupancy become checked, locked, "Required", "Needed by Wasp in a box", minimum 1; garage door is named below the groups. Change its wasp classes (for example occupancy off, presence on): the locked types follow. Disable it again: the types are released and show the stored selection.
59. Enable fan control and change the tracked class: the locked type follows the class. Set an illuminance threshold above 0 and back to 0: illuminance is locked and released.
60. Select and deselect types, save: the aggregate appears or disappears after the reload; other Areas unchanged. Save without touching the section: the stored selection is unchanged.
61. Change the selection and cancel: nothing is stored. Change the selection while another session changes the same Area, then save: the conflict notice appears and nothing is written.
62. "Restore default selection": catalog defaults again, power and energy off, stored legacy types kept; nothing is stored until Save.
63. Remove a "No longer offered" type and save: Home Assistant removes its entity (automations using it report the missing entity, expected); it can no longer be selected, also not in the legacy options flow.
64. New Area with Aggregation: default selection, no "No longer offered" group, source counts shown after saving.

Required aggregates and sources:

65. Area with one door and one motion sensor, minimum 2, Wasp in a Box on: door and motion aggregates exist; motion makes the Area occupied; the door opening without motion turns Wasp in a Box off and the Area clears after its timeout. Repeat after a restart and after an integration reload.
66. A selected type with one source and minimum 2 shows "not created yet" and has no entity. A required type without a source shows "No suitable source – nothing is created." and has no entity.
67. Switch Wasp in a Box off (one door sensor, minimum 2) and save: the door aggregate disappears after the reload. Switch it on again: it returns with the same entity ID and unique ID.

Air pollutants and Meta Areas:

68. Area with two CO₂ sensors: the aggregate equals the higher value (before: the average); `minimum`, `maximum` and `spread` are plausible. One source unavailable: the remaining value; all unavailable: no value (never 0).
69. Automations with fixed limits and fan control on a pollutant: note earlier triggers; statistics show one step at the update.
70. Floor or interior Meta Area: the CO₂ aggregate equals the highest member aggregate, the temperature aggregate the average of the member aggregates; the panel counts member aggregates; no member is counted twice.

Presentation:

71. Desktop and phone (about 390 px, Companion app or browser): no horizontal scrolling, checkboxes reachable, light and dark theme readable (group borders, method and "Required" labels, icons).
72. German and English: all texts translated; types under "No longer offered" and required types outside the catalog (for example garage door) show Home Assistant's device class name in the UI language.
73. Energy aggregate with sources that report Wh (for example smart plugs), existing before the update: note value and unit before; after the update the value equals the sum of the sources (for example 3000 Wh instead of 3.0 Wh) and the unit is unchanged. The Energy dashboard and Developer tools → Statistics show one step at the update; correcting it with "adjust sum" is optional. A new energy aggregate shows kWh. An aggregate with kWh sources shows no change.
74. Mixed units: an Area with a temperature sensor in °C and one in °F (or power in W and kW): `minimum`, `maximum` and `spread` of the aggregate are in the aggregate unit and match the source values after conversion.
75. A source that reports NaN or is removed: the aggregate keeps updating from the other sources; no "non-finite value" error in the log.
76. Fan control tracking a class without a sensor in the Area, then add a matching sensor to the Area (no reload): the aggregate appears and fan control follows it. Remove it again: fan control stops acting on it.
77. Wasp in a Box with door aggregates that change at runtime. Setup: Aggregation and Wasp in a Box enabled, one motion sensor, no door sensor in the Area at the start; wasp timeout 0 (default). Run the steps once with **delay 0** and once with the **default delay of 90 s**. Expected behaviour of the existing logic: a change of the door aggregate (opened, closed, or unavailable) releases the wasp. With delay 0 an open door releases it at once; with a delay the wasp is released at once and re-evaluated after the delay, so it is on again only if motion is detected then. The mere appearance of the door aggregate is not evaluated.
    - Add the first door sensor (closed) while Home Assistant runs, no reload: the door aggregate appears; the wasp state does not change.
    - Motion on, then off: wasp on. Open the door: wasp off (both delays). With 90 s: after the delay the wasp stays off while there is no motion.
    - Add a second door sensor: opening either door releases the wasp.
    - Make the only remaining door sensor unavailable (for example remove its battery or disable it): the door aggregate becomes unavailable. Delay 0: the wasp is not released by this. Delay 90 s: the wasp is released at once (unchanged behaviour since before rc.12 for an unavailable door).
    - Remove the last door sensor from the Area: the door aggregate is unavailable; same expectation as the previous step for each delay.
    - Add a door sensor again, no reload: opening it releases the wasp again.
    - Restart Home Assistant with one door sensor present: note the wasp state after the start; then motion on and off sets the wasp, and opening the door releases it as above.
