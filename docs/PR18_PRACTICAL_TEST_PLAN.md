# PR #18 practical acceptance plan (real Home Assistant OS)

> **Historical test plan.** It describes the state at its own date, not current behaviour or open work.
> Current facts: [CURRENT_STATE.md](CURRENT_STATE.md).

Status: planned. **No practical test on Home Assistant OS has been performed yet.** Use a **separate test instance**, never the production installation.

One-off exception for PR #18: this acceptance may use an exactly identified commit on a separate test instance, without a release or tag. The release rules in `CONTRIBUTING.md` stay unchanged.

Record before testing: date, tester, Home Assistant version, installation method used (HACS or manual), checksum result.

Test state: PR #18, commit `d886ad71275dd4aa3f330c63e88aabe3b3ce2795`. No tag and no release exist for it. The manifest still says `1.7.0-rc.17`, so the version number does not identify the test state; use the checksums below.

If a fault occurs: first save the diagnostics export, the Area configuration (panel), the logbook and the recorded `call_service` events. No manual change of `.storage`.

## Preparation

1. Full backup of the test instance. Shared lamps saved with this state are refused or paused by `1.7.0-rc.17`; going back needs the backup.
2. Install the commit. **Neither way has been tried for this repository yet.**

   HACS (unconfirmed): with `frandle82/adaptive-areas` added as an integration, run in Developer tools → Actions (the name of the update entity may differ):

   ```yaml
   action: update.install
   target:
     entity_id: update.adaptive_areas_update
   data:
     version: d886ad71275dd4aa3f330c63e88aabe3b3ce2795
   ```

   The [HACS documentation](https://www.hacs.xyz/docs/use/entities/update/) says a full commit SHA is accepted.

   Manual fallback: on a computer with the repository, create the exact code and replace the folder `/config/custom_components/adaptive_areas` on the test instance with the one from the archive (remove the old folder first, so that no file stays behind):

   ```bash
   git fetch origin
   git archive --format=zip -o adaptive_areas-d886ad7.zip d886ad71275dd4aa3f330c63e88aabe3b3ce2795 custom_components/adaptive_areas
   ```

3. Restart Home Assistant.
4. Verify the installed files in a terminal on the instance: `sha256sum` in `/config/custom_components/adaptive_areas/`.

   | File | SHA-256 |
   | --- | --- |
   | `light.py` | `dbed5d468e0768b5024bfa70e84c94132ba1eb2c321d59452be5969e6a4b78ca` |
   | `binary_sensor/presence.py` | `f83de1f0705799b2e1d868398b9454def12f803e7c2e2c3bab85f5c9d3e5f4fc` |
   | `helpers/light_automatic.py` | `ab834a1cfeba954d6c7784da14adcf710ac860e9aca37ae99c39ccfd3cfab0e3` |
   | `helpers/light_priority.py` | `cb4c95d2485bde92235b167e2818c191b8ae89d49340760d6f1437e3b7966800` |

5. Hard-reload the browser (the panel's cache key is the unchanged version number).
6. Enable debug logging for `custom_components.adaptive_areas.light`. In Developer tools → Events listen to `call_service` and keep the light calls of every test.

Test setup: two test Areas **A** and **B**, each with its own motion source and light control switched on; one lamp **L** in the overhead group of both; activation "occupied", brightness "ignore", a short clear timeout. One further Area **C** with a lamp used nowhere else. Sleep state (blocking) available in A and C.

Evidence: the group entity's attributes `manual_override` and `controlling`, the lamp's history, the panel's light diagnosis, the recorded events.

## Tests

Record per test: actual result, relevant log or event, passed or failed.

| ID | Initial state | Action | Expected | Actual | Log / event | Result |
| --- | --- | --- | --- | --- | --- | --- |
| A1 | A, B clear; L off | Enter A | L on | | | |
| A2 | after A1 | Enter B | L stays on | | | |
| A3 | after A2 | Leave A | L stays on; no off reaches L | | | |
| A4 | after A3 | Leave B | L goes off once | | | |
| B1 | all clear | Trigger A and B within one second | L on; no flicker | | | |
| B2 | after B1 | Leave the Area that came second | L stays on | | | |
| B3 | both occupied again | Leave the Area that came first | L stays on (the other takes over); off only when it leaves too | | | |
| C1 | A occupied, L on by automation | Switch L off by hand | Override in A; new motion does not switch on | | | |
| C2 | after C1 | Leave A | Override ends | | | |
| C3 | A occupied, L off | Switch L on by hand | Override in A | | | |
| C4 | A occupied, L on by automation | Dim in the UI, at the device, and `light.turn_on` with brightness only | No override; leaving still switches off | | | |
| C5 | as C4 | Change colour or colour temperature (if supported) | No override | | | |
| C6 | A has an override | Activate the sleep state | Override ends | | | |
| D1 | A occupied, L switched on by hand | Save an unrelated setting of C | L stays on; no off; override still set | | | |
| D2 | A, B occupied, L on; leave A | Save an unrelated setting of C, then leave B | No call during the reload; L goes off once at the end | | | |
| E1 | Only A occupied, L switched on by automation, no override | Remove L from A's group (or delete A) | L goes off once | | | |
| E2 | as E1, but L switched on by hand | Same removal | L stays on | | | |
| F1 | A occupied until "extended" | Save an unrelated setting | Still extended; dependent lamps unchanged | | | |
| F2 | after F1 | Leave until clear, enter again later | Not extended until the time has passed again | | | |
| G1 | Slow lamp (reports after more than 5 s), if available | Enter | No override from the late report | | | |
| G2 | Slow lamp | Enter and leave quickly | L ends up off | | | |
| H1 | A occupied, L on | Restart Home Assistant OS | Automation starts; no repeated commands; no override; leaving switches off | | | |
| H2 | all clear, L off | Restart | Nothing is switched on; next entry works | | | |
| I1 | C clear | Enter and leave C | Lamp on and off as before | | | |
| I2 | C | Disable the group activation; use the blocking state | No automatic on; behaviour as configured | | | |
| J1 (optional) | A, B occupied | Change the entity ID of A's group | Priority and waiting place kept; no call | | | |

"Once" means one change in the lamp's history. A native light group forwards a call, so the event list can show two `call_service` events for one command.

## Known limitations (not failures)

- Switching one lamp of a group whose other lamps stay on does not reliably set an override.
- A button at the device pressed in the commanded direction before the device answered counts as the answer.
- A change at the device within 5 seconds of an own command counts as own.
- Template or derived lights may report as a change from outside.
- After a restart there is no override, and a clear Area switches a lit shared lamp off unless another Area claims it; an occupied Area that can only decide late may switch off and on again.
- Groups with unknown members (ZHA, MQTT, deCONZ light groups as members) get no priority.
- The panel shows "other" for the trigger `handover` or `release_check` and the reason `on_in_flight`.

## Assessment

- **Critical** (blocks the merge): a needed lamp is switched off, a lamp stays on although nobody needs it and nobody switched it, a manual choice is undone, repeated command loops, setup errors.
- **Deviation:** behaviour differs from the expected result without those effects; decide case by case.
- **Known limitation:** listed above.
- **Passed:** as expected, with evidence.

A test that was not run is "not run", never passed.

## Going back

Restore the backup, or install `1.7.0-rc.17` again (HACS redownload, `update.install` with version `1.7.0-rc.17`, or the manual way with the tag) and restart. After a commit installation HACS may not offer updates by itself.

Known downgrade limit: `1.7.0-rc.17` does not accept shared lamps. Configurations with a lamp in several Areas or groups, saved with the test state, are refused or paused there; restore the backup to go back completely.
