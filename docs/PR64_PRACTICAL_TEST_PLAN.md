# PR #64 practical acceptance: Meta Area energy with a late source (real Home Assistant OS)

> **Historical test plan.** It describes the state at its own date, not current behaviour or open work.
> Current facts: [CURRENT_STATE.md](CURRENT_STATE.md).

Status: prepared, **NOT TESTED**. No step counts as passed until *Actual* and *Result* are filled in.
Instance: the isolated HAOS test instance only (`10.1.1.137`), never production. Virtual devices only.

## Preconditions (record each, stop on a deviation)

1. Instance identity (HAOS and Core version, installation ID that matches the test instance).
2. Host and VM clock, time synchronisation; the Mac stays awake for the whole run (`caffeinate -dimsu`). Timestamps of an
   interval with a clock jump are not evidence.
3. Digest and per-file list of the installed integration, then the digest of the candidate (PR #64 head commit).
4. Full backup taken, its slug noted, and the restore path proved with a marker before the run (as in round 8).
5. Install exactly the candidate (file copy is allowed on the test instance; record that it is no marketplace proof).

## Scenarios

| # | Step | Expected | Actual | Result |
| --- | --- | --- | --- | --- |
| 1 | Two Areas A and C count energy (virtual meters); `global` aggregates both | `global` source count 2 | | |
| 2 | Delete C, add C again with the same Area ID, enable energy, **no reload** | `global` source count 2 within seconds | | |
| 3 | Raise both meters by 9 kWh | A +9, C +9, `global` +18 (round 8 showed +14) | | |
| 4 | Delete and add two Areas at once | every source counted once | | |
| 5 | `.storage` generations: `adaptive_areas.energy_index` and `energy_aggregate.<id>.<lifecycle_id>` | new generation for C, old one untouched, no extra write by discovery | | |
| 6 | Recorder statistics (5 min) of A, C, `global` | no negative change, `global` change equals the sum | | |
| 7 | Reload the entry, then restart Home Assistant | totals and source counts unchanged | | |
| 8 | Shared virtual lamps, first come first served | as in `PR18_PRACTICAL_TEST_PLAN.md` | | |
| 9 | Manual ON and OFF override | only on/off starts an override | | |
| 10 | Cleaning Tracker persistence over reload | value kept | | |
| 11 | Meta Area presence | follows its members | | |
| 12 | Panel opens, edits and closes; remove the integration at the end only if planned | no error in the log | | |
| 13 | Log review | no new error or warning of the integration | | |

Stop the acceptance at an unexpected product error. Restore the backup afterwards and prove the digest, entries and
entities equal the state before the run.
