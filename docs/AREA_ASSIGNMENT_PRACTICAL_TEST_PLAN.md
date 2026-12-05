# Area assignment practical acceptance plan (real Home Assistant OS)

Status: prepared, **not executed**. No check below counts as passed.

Test state: `main` at `b9bfdf0` (PR #19 and PR #20). It is not released: `1.7.0-rc.18` points to `9f34955` and does not contain these changes. The manifest still says `1.7.0-rc.18`, so the version number does not identify the test state; use the checksums below.

Installation needs either a new pre-release (`CONTRIBUTING.md`, "Releases") or an explicit one-off exception as given for PR #18. Neither exists yet. Use a **separate test instance**, never the production installation.

If a fault occurs: first save the diagnostics export, the Area configuration (panel) and the logbook. No manual change of `.storage`.

## Preparation

1. Full backup of the test instance.
2. Diagnostics export of the GlobalEntry and a note of every Area configuration before the update.
3. Install the approved state, restart Home Assistant, hard-reload the browser.
4. Verify the installed files with `sha256sum` in `/config/custom_components/adaptive_areas/`:

| File | SHA-256 |
| --- | --- |
| `helpers/sources.py` | `85b73e847c282a6cbb75d7c9bb3ec6b15f7fe5bfbb900e7e2a999c1d1f84a257` |
| `base/adaptive.py` | `5dfecb861732ab669e45db8627c4231875f36e4d02c6c5e2c628c8549f790317` |
| `config_flow.py` | `0b108b20e653d7e326889169affa4d9e8fdda25649319ff4fa7881897e1a2d17` |
| `__init__.py` | `aae3894b8e8923efac49fd1c38f4e83ded3b83e3fb89df1e379f7cb79785b468` |
| `sensor/__init__.py` | `f41546e00495cb1c30456c52e6bdd58a497384efae7fcd704758ebc83d3c3f85` |
| `switch/__init__.py` | `e13a1a415e03abfabb1a58fe819fd789240bb9c39135988e5143fee397c7c46e` |
| `media_player/area_aware_media_player.py` | `a54039fa643521785fb6e6f05e919470e6137063c769361b1c543b39b5fd7fb5` |
| `frontend/adaptive-areas-panel.js` | `81a51d32d54ea7c6d9fd716ff3b7de566c92fda13f047e0485190d6a068d3db8` |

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
| S1 | Only with an existing stored switch group that contains a switch of B (see below): turn the group on and off | The switch of B is switched | | |
| R1 | Disable, enable, rename and detach a fan of A | A's fan group follows each change | | |
| R2 | Move a temperature sensor from A to B | A's aggregate drops it, B's includes it | | |
| R3 | Switch off the automatic reload for A and B, move a sensor | Aggregates follow; groups keep members until a reload | | |
| M1 | Compare floor and global aggregates after P1 to R2 | Every source counted once; floor values match their Areas | | |
| N1 | Add B's media player to A's include entities, select it as notification device, play on the area-aware player while A is occupied | It plays on that device | | |
| G1 | Enable media player groups, restart Home Assistant | The GlobalEntry loads without setup error | | |
| F1 | Shared lamp in A and B: run A1 to A4, B1 to B3 and C4 of [PR18_PRACTICAL_TEST_PLAN.md](PR18_PRACTICAL_TEST_PLAN.md) | As described there | | |
| C1 | Compare all Area configurations with the notes from preparation, before any deliberate change | Unchanged | | |
| C2 | Reload the integration and restart Home Assistant after the tests | Saved selections and memberships are kept | | |

## Switch groups

The test state `b9bfdf0` has no switch group editor, so S1 can be run there only with an already stored switch group; otherwise record it as not executed (automated coverage: `tests/test_entity_area_resolution.py`). In that state the options flow drops stored switch groups when it loads and saves an Area; do not open it for that Area before S1. A later test state that contains the switch group fix offers the editor in the panel; the checksums above then no longer apply and must be renewed.
