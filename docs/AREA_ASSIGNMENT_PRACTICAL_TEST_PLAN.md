# Area assignment practical acceptance plan (real Home Assistant OS)

> **Historical test plan.** It describes the state at its own date, not current behaviour or open work.
> Current facts: [CURRENT_STATE.md](CURRENT_STATE.md).

Status: prepared, **not executed**. No check below counts as passed.

Test state: the pre-release `1.7.0-rc.19`. The short release checklist is [RC19_PRACTICAL_TEST_PLAN.md](RC19_PRACTICAL_TEST_PLAN.md). Use a **separate test instance**, never the production installation.

If a fault occurs: first save the diagnostics export, the Area configuration (panel) and the logbook. No manual change of `.storage`.

## Preparation

1. Full backup of the test instance.
2. Diagnostics export of the GlobalEntry and a note of every Area configuration before the update.
3. Install `1.7.0-rc.19` through HACS, restart Home Assistant, hard-reload the browser.

Test setup: Areas **A** and **B** on one floor; a device in A with a motion sensor **M**; lamps **L1** (in A) and **L2** (in B); two temperature sensors in each Area; a fan in A; a media player in B. Enable aggregates, fan groups and light control. Aggregates need their configured minimum number of sources.

After every registry change wait until the integration has reloaded, then check.

## Tests

Record per test: actual result, relevant log or state, passed or failed.

| ID | Action | Expected | Actual | Result |
| --- | --- | --- | --- | --- |
| P1 | Give an entity of the device in A its own Area B | It appears only in B (groups, aggregates), not in A | | |
| P2 | Remove that own Area again | It returns to A and leaves B | | |
| P3 | Set M's own Area to B, then trigger M | Only B becomes occupied; A stays clear | | |
| P4 | Move the whole device to B | Entities without own Area follow; entities with own Area stay | | |
| L1 | In A's overhead group select L2 in the panel; save; reopen | L2 is offered, saved and shown; its HA Area stays B | | |
| L2 | Repeat the selection in the options flow | Same result | | |
| L3 | Occupy and clear A | L1 and L2 follow A's rules | | |
| S1 | In A's switch groups select a switch of B; turn the group on and off | The switch of B is switched | | |
| R1 | Disable, enable, rename and detach a fan of A | A's fan group follows each change | | |
| R2 | Move a temperature sensor from A to B | A's aggregate drops it, B's includes it | | |
| R3 | Switch off the automatic reload for A and B, move a sensor | Aggregates follow; groups keep members until a reload | | |
| M1 | Compare floor and global aggregates after P1 to R2 | Every source counted once; floor values match their Areas | | |
| N1 | Add B's media player to A's include entities, select it as notification device, play on the area-aware player while A is occupied | It plays on that device | | |
| G1 | Enable media player groups, restart Home Assistant | The GlobalEntry loads without setup error | | |
| F1 | Shared lamp in A and B: run A1 to A4, B1 to B3 and C4 of [PR18_PRACTICAL_TEST_PLAN.md](PR18_PRACTICAL_TEST_PLAN.md) | As described there | | |
| C1 | Compare all Area configurations with the notes from preparation, before any deliberate change | Unchanged | | |
| C2 | Reload the integration and restart Home Assistant after the tests | Saved selections and memberships are kept | | |
