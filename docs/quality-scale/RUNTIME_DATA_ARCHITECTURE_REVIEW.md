# Runtime data architecture review (`runtime-data`)

Read-only review of `main` at `82d280e` (1.7.0-rc.19), produced by the `architecture-reviewer` agent and
checked against the source. Nothing is implemented. Question: how can Adaptive Areas meet the Quality Scale
rule `runtime-data` without changing current behaviour? Out of scope: implementation, FCFS logic, config schema
or storage changes, releases.

Home Assistant reference: the pinned test environment (HA 2026.10). The minimum supported version is 2026.8
(`hacs.json`, `requirements.txt`); 2026.8 was not checked separately. `ConfigEntry[T]` and `runtime_data` are
much older than both.

## 1. Verdict

- **Pursue it now, as a short series of small PRs.** Do not mark it partial: the rule applies and blocks Bronze.
- **What moves:** only per-entry state: the Areas and the tracked listeners, into a typed `ConfigEntry.runtime_data`.
- **What stays:** process-wide state stays in `hass.data`: FCFS, reload carries, logbook texts, registration flags.
  It is not entry data, and some of it must outlive `runtime_data`, which Home Assistant deletes on unload.
- **Cross-entry reads stay supported.** The iterator reads `runtime_data` from every entry of the domain. It must not
  use `async_loaded_entries`, because that changes which Areas are visible.
- No storage, schema or config-entry version change is needed.

## 2. Verified facts and corrections

| Claim | Result | Evidence |
| --- | --- | --- |
| `MODULE_DATA` defined in const.py | confirmed | `const.py:52`; keys `const.py:589-591` |
| Early map before `initialize` | confirmed, line 664 | `__init__.py:664-666`; Meta children `:670-672`; failure pop `:682` |
| Final map | confirmed, line 739 | `__init__.py:739-750`; `DATA_AREA_OBJECT` only for single-Area entries without `CONF_AREAS` (`:743-750`) |
| `setdefault` | confirmed, line 819 | `__init__.py:819` |
| Unload | lines 832-881 | inert/absent `:835-846`; platform unload failure returns False and keeps data `:853-865`; pop `:875-878` |
| Rollback clears entry data | confirmed | `_async_rollback_setup` `__init__.py:456-459`; called `:766`, `:788` |
| Services resolve at call time | confirmed | `async_setup` `__init__.py:465-468`; `services.py:57`; not-loaded check `services.py:45-49` |
| Direct `MODULE_DATA` readers | 4 modules | `__init__.py`, `helpers/area.py:248,258`, `repairs.py:278`, `config_flow.py` |
| Dead code | `config_flow.py:600-604` | follows the unconditional `return` at `config_flow.py:488-492`; would raise `KeyError` on a container runtime |
| Readers via helpers | 20 modules, 43 call lines | grep for `iter_runtime_areas` / `get_runtime_areas_for_entry` |
| websocket | no direct read | reaches Areas through `dashboard.py:1151`; registration flag `websocket.py:470-489` |
| Meta Areas look up children across entries | confirmed | `base/adaptive.py:779-800`, `:845-856`, `:938-976`; debounced reload `:978-995` |
| OptionsFlow | reads per-entry runtime | `config_flow.py:709-710` (hard index, legacy entries only); `:757-758` scans all runtimes, legacy `DATA_AREA_OBJECT` only |

Home Assistant behaviour that decides the design (`config_entries.py` of the pinned environment):

- `runtime_data` is deleted **only after a successful unload** (`:1136-1139`). A failed setup does **not** clear it;
  `FAILED_UNLOAD` keeps it.
- `async_loaded_entries` returns only `LOADED` entries (`:2326-2333`).
- Assigning `runtime_data` is allowed (`__setattr__` guards only frozen and update-only keys, `:596-607`).

## 3. State classification

| State | Owner | Target |
| --- | --- | --- |
| `areas: {area_id: AdaptiveArea}` | one entry | `runtime_data` |
| `tracked_listeners` | one entry | `runtime_data` |
| legacy `area_object` | one legacy entry | `runtime_data` (derived field or property) |
| FCFS `LampPriority`, `AutomaticLamps`, own reports, orphans, active groups | all entries (physical lamps are shared) | `hass.data` |
| `_RELOAD_CARRY`, `_RELOADING`, `_OCCUPANCY_CARRY` | must survive unload and reload | `hass.data`; inside `runtime_data` they would be lost (`config_entries.py:1138`) |
| `LOGBOOK_TEXTS`, panel pending, websocket flag, migration lock | domain | `hass.data` |

## 4. Dependency diagram (target)

```
              ConfigEntry (legacy | GlobalEntry | inert container)
                     | .runtime_data : AdaptiveAreasRuntime
                     |    areas{id->AdaptiveArea}, tracked_listeners, legacy_area
                     v
 __init__.async_setup_entry --set early (before initialize)--> runtime_data
          | rollback / initialize failure --> del runtime_data   (HA will not)
 __init__.async_unload_entry --success--> HA deletes runtime_data
                     |
         helpers/area.py (single access point)
           get_runtime(entry) / get_runtime_areas_for_entry(hass, entry)
           iter_runtime_areas(hass): for e in async_entries(DOMAIN):
                                        getattr(e, "runtime_data", None)
                     ^
   +---------+-------+---------+-----------+------------+------------+
 platforms  base/adaptive  dashboard ->  services   repairs   config_flow
 (8 modules) Meta lookups  websocket     diagnostics,         OptionsFlow
                          (via dashboard) system_health, migration

 process-wide, unchanged: hass.data light.py FCFS/carry, presence carry,
                          LOGBOOK_TEXTS, panel flag, websocket flag, migration lock
```

## 5. Variants

- **A. `runtime_data` as single source of truth behind typed accessors (recommended).** Add an
  `AdaptiveAreasRuntime` dataclass and `type AdaptiveAreasConfigEntry = ConfigEntry[AdaptiveAreasRuntime]`.
  `iter_runtime_areas` walks `async_entries(DOMAIN)` and reads `getattr(entry, "runtime_data", None)`.
  Meets the rule, keeps one source of truth, needs no storage change. Touches setup, rollback, unload and about 94 test lines.
- **B. Keep `hass.data[MODULE_DATA]` and mirror into `runtime_data`.** Two sources of truth that can drift on the
  failed-setup and unload paths. Meets the rule only in name. Rejected.
- **C. Do nothing / document as partial.** The rule stays FAIL and Bronze stays blocked. Acceptable only while A is scheduled.

Iterator choice inside A: `async_loaded_entries` is wrong. It would hide the entry that is currently setting up
(GlobalEntry Meta Areas resolve children during their own `SETUP_IN_PROGRESS`, `__init__.py:670-672`) and entries in
`FAILED_UNLOAD`, which stay visible today (`__init__.py:861-865`). Use "every entry of the domain that has `runtime_data`".

## 6. Risks

| # | Risk | Verdict | Evidence / mitigation |
| --- | --- | --- | --- |
| R1 | Meta Areas need children visible before `initialize` | confirmed, manageable | `__init__.py:664-672`. Set `runtime_data` at the same point; at `:739` mutate the same object |
| R2 | Stale runtime after failed setup | confirmed, must handle | HA clears only on successful unload. Replace pops at `:682` and `:456-459` by an explicit guarded `del config_entry.runtime_data` |
| R3 | Iterator hides `SETUP_IN_PROGRESS` / `FAILED_UNLOAD` | confirmed with `async_loaded_entries`, refuted with the `getattr` iterator | `config_entries.py:2326-2333`; `__init__.py:861-865` |
| R4 | Reload loses carry or FCFS state | refuted | own `hass.data` keys (`light.py:164-216,398-412`; `presence.py:104-123`); must not move |
| R5 | Unload after platform unload fails | refuted | returns False without popping (`__init__.py:861-865`); HA keeps `runtime_data` on `FAILED_UNLOAD` |
| R6 | Inert container, GlobalEntry with no Areas | refuted | inert returns before any runtime exists (`:479-486`); unload returns True when `runtime_data` is missing; empty GlobalEntry gets an empty runtime (`:607-613`) |
| R7 | Services, websocket, diagnostics, system_health, migration break | refuted | they use the helpers only; changing the helper bodies is enough |
| R8 | Direct readers bypass helpers | confirmed, small | `repairs.py:278-281`, `config_flow.py:709-710,757-758`; route through accessors; dead block `config_flow.py:600-604` in its own commit |
| R9 | OptionsFlow on a legacy entry that is not loaded | open, pre-existing | raises `KeyError` today (`config_flow.py:709`), would raise `AttributeError`; keep equivalent; an abort is a separate decision |
| R10 | Iteration order changes | open, low | dict insertion order becomes entry registration order; check "first match" consumers (`config_flow.py:757`, dashboard lists) |
| R11 | Stored entries or IDs change | refuted | only in-memory objects move |
| R12 | Test churn | confirmed | 94 lines in 24 test files mention `MODULE_DATA`; 7 write it (`tests/test_area_reload.py:582`, `tests/test_environment.py:854,940,2371,2551,2596,2652`); the pattern `hass.data[MODULE_DATA][<entry>.entry_id][DATA_AREA_OBJECT]` occurs 43 times |
| R13 | Exterior climate source scan sees only legacy runtimes | open, out of scope | `config_flow.py:757-758`; preserve the behaviour |

## 7. Migration steps (separate PRs, no storage change)

1. **Type and accessors, no behaviour change (S). Done: see VERIFICATION.md, "Runtime Data PR 1".** `AdaptiveAreasRuntime` (`areas`, `tracked_listeners`,
   `legacy_area`), the alias, `get_runtime` / `get_legacy_area` in `helpers/area.py` still backed by `hass.data`;
   route `repairs.py:278` and `config_flow.py:709,757` through them.
2. **Tests stop indexing `MODULE_DATA` directly (M, mechanical). Done: `tests/runtime_helpers.py`, see `docs/TESTING.md`.** Test helper `runtime_area(hass, entry)`; replace the
   89 non-import lines, and the 7 writes with a fake-entry helper. No production change.
3. **Switch the backend to `runtime_data` (M, highest risk, about 60 production lines).** Implementation design, test matrix T1-T17 and review: `RUNTIME_DATA_BACKEND_DESIGN.md`. Set at `:664`, mutate at
   `:739`, `del` instead of the pops at `:682` and `:458`; unload returns True when missing; drop the `setdefault`;
   helpers iterate `async_entries(DOMAIN)` with `getattr`. Keep `tracked_listeners` as a list; moving them to
   `async_on_unload` is not part of this rule.
4. **Typing and docs (S).** Annotate platform `async_setup_entry`, diagnostics and repairs with the alias; update
   ASSESSMENT, IMPLEMENTATION_PLAN, `docs/ARCHITECTURE.md`, `docs/DECISIONS.md` ("per-entry state in `runtime_data`;
   process-wide lamp and carry state stays in `hass.data` because it must survive unload").

Effort: about 2-3 working sessions; the risk sits in step 3. Rollback: revert step 3 alone; steps 1, 2 and 4 work with
either backend; nothing persistent changes. Coordinate step 2 (24 test files) with open branches that edit the same tests.

## 8. Tests and gates

Run after each step: `tests/test_setup_rollback.py`, `test_init.py`, `test_area_reload.py`, `test_migration_meta_e2e.py`,
`test_meta_area_state.py`, `test_meta_aggregates.py`, `test_light_multi_area_setup.py`,
`test_light_coordination_regression.py`, `test_light.py`, `test_action_setup.py`, `test_cleaning_tracker.py`,
`test_dashboard*.py`, `test_diagnostics.py`, `test_config_flow.py`, `test_environment.py`, then the full suite.

New regression tests for step 3:

1. A failure in `initialize`, in platform forwarding and after forwarding (`__init__.py:674-683, 761-774, 775-796`) each
   leaves no `runtime_data`; `iter_runtime_areas` no longer yields the Areas; a retry succeeds.
2. After a successful unload, `runtime_data` is gone.
3. After a failed platform unload (`FAILED_UNLOAD`), the Areas are still iterated, as today.
4. GlobalEntry Meta Areas resolve children while the entry is `SETUP_IN_PROGRESS`.
5. Legacy Meta Area plus container child, set up in both orders.
6. An inert migration container unloads with True without runtime.
7. A reload keeps manual override, FCFS priority and occupancy carry (check the executed service calls).
8. A service called while the entry is `NOT_LOADED` or `SETUP_IN_PROGRESS` still raises `area_not_loaded`.
9. `entry.data` and `entry.options` are identical before and after setup, reload and unload.

Gates: after step 3 `grep -rn MODULE_DATA custom_components/ tests/` finds nothing; `pre-commit` passes; mypy passes on touched modules.

## 9. Evidence notes

Graphify supplied the reader lists (20 modules), globals and cross-entry Meta lookups; source confirmed them. Corrections
to the Graphify-based brief: `__init__.py` line numbers were about 10 off; `config_flow.py:600-604` is unreachable; websocket
reaches runtime only via `dashboard.py:1151`; the brief did not cover HA's asymmetric `runtime_data` cleanup or the
`LOADED`-only filter of `async_loaded_entries`. Not verified: the exact use at `binary_sensor/presence.py:1161`, and R9/R10.
