# 1.7.0-rc.19 practical acceptance checklist (real Home Assistant OS)

> **Historical test plan.** It describes the state at its own date, not current behaviour or open work.
> Current facts: [CURRENT_STATE.md](CURRENT_STATE.md).

Status: prepared, **not executed**. No check below counts as passed.

Use a **separate test instance**. Install the pre-release `1.7.0-rc.19` through HACS (pre-releases must be selectable there); nothing is installed automatically. Record date, tester, Home Assistant version and the installed version.

## Preparation

1. Full backup of the test instance.
2. Before updating: diagnostics export and a note of every Area configuration, including switch groups already stored.
3. Update, restart Home Assistant, hard-reload the browser.

If a fault occurs: first save diagnostics, the Area configuration and the logbook. No manual change of `.storage`.

Switch groups act only while the Area's **Switch group control** switch is on.

## Checks

| ID | Action | Expected | Actual | Result |
| --- | --- | --- | --- | --- |
| 1 | Compare stored switch groups with the notes after the update, then save an unrelated setting | Groups unchanged | | not executed |
| 2 | Add and remove switches of a group in the panel, save, reopen | Shown as saved | | not executed |
| 3 | Remove all switches of a group; save, reload. Repeat in the options flow of a single-Area entry, if there is one | Group stays empty; nothing is switched | | not executed |
| 4 | Disable switch groups, occupy the Area, reload, enable again | Nothing switches while disabled; members and settings return | | not executed |
| 5 | Select a switch of another Home Assistant area; occupy and clear the controlling Area | That switch follows the group; its HA area is unchanged | | not executed |
| 6 | Exclude a stored switch; occupy and clear | Marked in the panel, not switched, still stored | | not executed |
| 7 | Change a group's states, members or action; occupy and clear | Only the new configuration acts, once | | not executed |
| 8 | Give an entity an own area different from its device's area | It counts only for its own area | | not executed |
| 9 | Move a motion sensor to another area, wait for the reload, trigger it | Only the new Area becomes occupied | | not executed |
| 10 | Shared lamp in two Areas: run A1 to A4 and B1 to B3 of [PR18_PRACTICAL_TEST_PLAN.md](PR18_PRACTICAL_TEST_PLAN.md) | First come, first served as described there | | not executed |
| 11 | Switch an automatically lit lamp off and on by hand; separately only dim it | On/off starts an override; dimming does not | | not executed |
| 12 | Reload the integration and restart Home Assistant with groups configured | No unexpected commands | | not executed |

Further area assignment checks: [AREA_ASSIGNMENT_PRACTICAL_TEST_PLAN.md](AREA_ASSIGNMENT_PRACTICAL_TEST_PLAN.md).
