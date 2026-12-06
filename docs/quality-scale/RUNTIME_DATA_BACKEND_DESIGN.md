# Runtime data backend migration: implementation design (step 3)

Status: implemented in the step 3 PR (`refactor(runtime): migrate entry state to ConfigEntry.runtime_data`); the document stays the binding reference. Basis (when written): `main` at `b49836c` (typed accessors and
test helpers are merged; `runtime-data` is still FAIL). The strategic decision is in
`RUNTIME_DATA_ARCHITECTURE_REVIEW.md` (variant A); this document makes step 3 implementable
without a new fundamental discussion.

## 1. Scope and non-goals

- Move the per-entry runtime (`areas`, `tracked_listeners`, `legacy_area`) from
  `hass.data[MODULE_DATA][entry_id]` to `ConfigEntry.runtime_data` (`AdaptiveAreasRuntime`,
  `runtime_data.py`).
- Not changed: FCFS lamp priority, reload carry, occupancy carry, logbook texts, panel and websocket
  flags, migration lock (all stay in `hass.data`, see section 5). Stored config entries, options,
  unique IDs and registry data. No schema or version change, no Area behaviour change.
- Step 4 (typing the platform signatures with `AdaptiveAreasConfigEntry`) is done in its own PR: `async_setup_entry`, `async_unload_entry`, `async_remove_entry`, the eight platform `async_setup_entry` functions (light, switch, fan, cover, media_player, sensor, binary_sensor, number; there is no climate platform module) and the runtime accessors take `AdaptiveAreasConfigEntry`; platforms use `AddConfigEntryEntitiesCallback`. `pyproject.toml` keeps `[tool.mypy] ignore_errors = true`, so mypy does not enforce this yet.

## 2. Verified starting point

| Fact | Evidence (main `b49836c`) |
| --- | --- |
| Production code that touches `MODULE_DATA` directly | `__init__.py` (rollback `:458`, early map `:664-682`, final map `:739-750`, `setdefault` `:819`, unload `:835-880`) and `runtime_data.py` (the accessors) |
| Dead direct reader | `config_flow.py:605-608`, unreachable after `return` of `async_step_user`; removed by the Bronze entity compliance PR, otherwise remove in step 3 |
| Every other reader | goes through `runtime_data.py` accessors (23 modules, see `iter_runtime_areas` users) |
| Test code | only `tests/runtime_helpers.py` writers plus `tests/test_runtime_accessors.py` and `tests/test_runtime_helpers.py` know the layout |
| Home Assistant clears `runtime_data` | only after a successful unload (`config_entries.py:1136-1139`, guarded by `hasattr`); not after a failed setup; kept in `FAILED_UNLOAD` |
| `async_loaded_entries` | returns only `LOADED` entries; must not be used for the iterator |
| Setup replaces the early map by a second dict at `:739` | the first dict (Areas only) exists so Meta Areas resolve children before `initialize` |

## 3. Target design

```python
@dataclass
class AdaptiveAreasRuntime:
    areas: dict[str, AdaptiveArea]
    tracked_listeners: list[Callable[[], None]] = field(default_factory=list)
    legacy_area: AdaptiveArea | None = None
```

Accessors keep their public signatures; only their bodies change (they are the single access point):

- `get_runtime(hass, entry)`: `getattr(entry, "runtime_data", None)`, returned as the same snapshot copy as today.
  `entry` must be the live `ConfigEntry` object from `hass.config_entries`.
- `iter_runtime_areas(hass)` and `iter_legacy_areas(hass)`: iterate `hass.config_entries.async_entries(DOMAIN)` and
  read `getattr(entry, "runtime_data", None)`. No state filter (`SETUP_IN_PROGRESS` and `FAILED_UNLOAD` stay visible).
- No accessor creates a runtime. Only `async_setup_entry` assigns it.

### Lifecycle of `runtime_data`

| Moment | Today | Step 3 |
| --- | --- | --- |
| Early map (`:664`) | `hass.data[MODULE_DATA][id] = {areas}` | `config_entry.runtime_data = AdaptiveAreasRuntime(areas={...})` |
| After `initialize` (`:739`) | second dict replaces the first | **mutate the same object**: `runtime.tracked_listeners = tracked_listeners`; `runtime.legacy_area = ...` for a single-Area legacy entry. Never assign a new object: the early runtime may already have been read |
| `initialize` fails (`:674-682`) | pop | `_clear_runtime(entry)` then raise |
| Any failure after the early assignment | stale map, Areas and listeners (pre-existing leak) | covered completely by the setup failure matrix in section 3a |
| Rollback (`_async_rollback_setup`) | last step pops the entry data | last step `_clear_runtime(entry)` (still the last step, still runs even if an earlier step failed) |
| Unload success | `data.pop`, drop `MODULE_DATA` when empty, then `SIGNAL_AREAS_CHANGED` | call `_clear_runtime(entry)` **before** `async_dispatcher_send`, because HA deletes `runtime_data` only after `async_unload_entry` returns, and the signal handlers must not see unloaded Areas |
| Unload without runtime (inert container, second unload) | `MODULE_DATA` missing or entry missing: return True | `getattr(entry, "runtime_data", None) is None`: return True |
| Unload with failed platform unload | return False, nothing popped | unchanged; `runtime_data` stays (HA keeps it in `FAILED_UNLOAD`) |

`_clear_runtime(entry)`: `if hasattr(entry, "runtime_data"): object.__delattr__(entry, "runtime_data")` (idempotent, exactly what HA does
at `config_entries.py:1138-1139`; HA's later delete is guarded by `hasattr`, so the double delete is harmless).

## 3a. Setup failure matrix (decision A)

Binding rule: a failed setup leaves no orphaned Area object, no live listener, no background task and no `runtime_data`.
Home Assistant helps only partly: after a failed setup it runs the `async_on_unload` callbacks of the entry (`config_entries.py:1003-1005`) but leaves `runtime_data` in place, and its unload of a non-`LOADED` entry returns True
without calling `async_unload_entry` (`config_entries.py:1113-1116`). The setup code is therefore the only owner of cleanup.

**Ownership.** The runtime is created once, at the early assignment, and owns the resource lists from then on: `areas`, and
`tracked_listeners` (an empty list from the start, appended to as each listener is registered; there is no second assignment at
`:739`). Rollback must act on the live `entry.runtime_data` object, not on an accessor snapshot (`get_runtime` returns copies).
One function owns cleanup: `_async_rollback_setup`, extended so that it also covers the range before the platform forward
(`platforms=None` means "no platform forward was attempted"; an empty list means a forward without platforms).

**Order (reverse of acquisition), every step runs even if an earlier one failed:**
1. platforms (`async_unload_platforms`, only when a forward was attempted),
2. room usage of each Area (only from P5 on: `room_usage.async_unload` saves its store on every call, `room_usage.py:325-331`, so P1-P4 must not call it and a failed setup before the forward writes no storage), 3. `area.unload()` for every Area that was created for the runtime (idempotent; also the Area whose `initialize` failed midway),
4. every tracked listener exactly once, then empty the list (the update-listener remover raises `ValueError` on a second call, `config_entries.py:1301`, and a second bus removal is logged as an exception, `core.py:1840-1844`; nothing may register these removers with `async_on_unload`), 5. clear `runtime_data` (last, `object.__delattr__` guarded by `hasattr`).

**Failure of a cleanup step:** logged with the entry title and the step name, added as a note to the original error
(`error.add_note`), and the next step still runs. The original setup error is always the one that is re-raised; cleanup never
replaces it and never swallows it silently. `BaseException` (cancellation) triggers the same cleanup and is re-raised; the current `except Exception` around `initialize` (`__init__.py:679`) must become `except BaseException`.

**Change signal:** a rollback sends `SIGNAL_AREAS_CHANGED` after clearing the runtime (today it is sent only at `:816` and `:880`). Otherwise the cached `child_areas` of Meta Areas of other entries (`binary_sensor/__init__.py:105`, `light.py:455`, `dashboard.py:356`) keep stale slugs and the panel is not refreshed (`websocket.py:432`).

**Home Assistant state afterwards:** an exception from `async_setup_entry` gives `SETUP_ERROR` (`return False` before the early
assignment gives `SETUP_ERROR` as well and acquired nothing). The entry has no `runtime_data`, so the iterator no longer lists
its Areas. A later reload or a restart sets it up from scratch. Nothing in the cleanup depends on HA calling unload.

| Point | Acquired so far | Cleanup (in order) |
| --- | --- | --- |
| P0 `return False` / raise before `:664` (missing Area, invalid config, area creation failed) | nothing | none |
| P1 early assignment done, `get_child_areas()` raises (`:670-672`) | runtime with Areas (not initialised) | clear runtime |
| P2 `initialize()` raises for Area k (`:674-683`) | runtime; Areas 0..k-1 initialised; Area k partly initialised | `area.unload()` for Areas 0..k (the current code skips k), clear runtime |
| P3 listener registration raises (`:687-738`) | all Areas initialised; some listeners appended to `runtime.tracked_listeners` | Areas unload, cancel the listeners that were appended, clear runtime |
| P4 `available_platforms()` raises (`:753-759`) | Areas, all listeners | same as P3 |
| P5 `async_forward_entry_setups` raises (`:761-773`) | P4 plus a partial platform forward | platforms, room usage, Areas, listeners, runtime (existing rollback) |
| P6 post-forward loop raises (`:775-796`: presence sync, environment activation, Meta `load_entities`) | P5 complete | existing rollback |
| P7 `_assign_generated_entities_to_areas`, `_remove_orphaned_area_devices`, `async_evaluate_config_entry` raise (`:797-804`) | everything | **now rolled back too** (the `try` of P6 is extended over these calls); a failure here is not allowed to leave a loaded-looking runtime behind a failed entry. Documented exception to "a failed setup removes nothing from registries": `_assign_generated_entities_to_areas` and `_remove_orphaned_area_devices` have already run when `async_evaluate_config_entry` raises, so orphaned Area devices are already removed; they were orphans, and a retry rebuilds everything else. Reordering the evaluation before the orphan removal was rejected because it changes what the evaluation sees |
| P8 after `return True` | n/a | HA state machine; normal unload |

Cleanup failures to cover: a failing platform unload (continue, then Areas), a raising `area.unload()` (continue with the next Area),
a raising listener remove (continue), and a second `area.unload()` on an already unloaded Area (must be a no-op; pinned by a test
before the guard is added, because the rollback of P2 and the normal unload would otherwise both call it).

**Known gap, pinned by a test:** the Repair evaluation task started by `_evaluate` (`__init__.py:552-555`) is not tracked; cancelling its timer does not stop a task that already started. It only evaluates Repairs and must tolerate a missing runtime; a test asserts that a late evaluation after rollback does not raise or recreate state. Not verified: whether `assign_area_slugs` (`:662`) writes anything before P1.

**Do not rely on a retry of the failed state.** A failed *unload* is a different case (section 4, point 3): HA refuses to unload a
`FAILED_UNLOAD` entry again, so no rollback or recovery step may call unload a second time.

## 3b. Deterministic Area order (decision B)

- **Sort key: the Area id ascending, then the config entry id** (tie-break for the same Area id under a GlobalEntry and a legacy entry during migration; string order), applied in `get_child_areas()` (`base/adaptive.py:764-784`).
  The method returns slugs; the list is built from `iter_runtime_areas` in iteration order today, so it must collect
  `(area.id, area.slug)` pairs, sort by id, and then return the slugs. The accessors `iter_runtime_areas` and
  `get_runtime_areas_for_entry` keep their order contract (entry registry order, then the Area dict order of that entry);
  only the observable list is sorted, so no consumer of the iterators changes behaviour.
- **Visible change:** the `areas` attribute of Meta presence sensors (`binary_sensor/presence.py:1238`) and `child_areas` of the
  Meta Area. Both are lists of slugs; the content is unchanged, only the order is now stable. For a single GlobalEntry the order
  already follows its dict order; for several legacy entries it used to follow setup order.
- **Not affected:** Area assignment, membership, `dashboard.py:1170` and `meta_summary.py:27` (already sorted), services, environment.
  Sorting never decides which Area an entity or Meta Area belongs to; that stays with `floor_id` / `type`.
- **Tests:** two legacy entries set up in both orders give the same attribute; the order stays the same after a reload of either
  entry; GlobalEntry with the same Areas gives the same list; a Meta Area with no children gives `[]`; membership is identical to
  the unsorted result (set equality); a slug that sorts differently from its id keeps the id order.

## 3c. Options flow without a runtime (decision C)

Separation: **stored configuration** is `entry.data` / `entry.options`; it exists whether or not the entry is loaded and is never
derived from, or rewritten by, the runtime. **Runtime state** is the `AdaptiveArea` objects (live entity lists, states, candidates).
The legacy options flow needs the runtime for everything except the stored values (`self.area`, entity candidate lists,
the exterior-sensor scan).

Today `async_step_init` calls `require_legacy_area`, which raises `KeyError` for an entry without a loaded Area (an unhandled
500 in the flow). Required behaviour after step 3:

1. `async_step_init` checks `get_legacy_area(...)` first. With a runtime it behaves exactly as now.
2. Without a runtime it shows a **read-only step** `not_loaded`: a form without input fields whose description lists the stored
   values (Area id and name, enabled features, from `entry.data` / `entry.options`; no defaults filled in). Submitting it ends the
   flow with `async_abort(reason="entry_not_loaded")`. Nothing is written: no `async_create_entry`, no `async_update_entry`.
3. Nothing in this path may call code that creates, normalises or saves options; a missing runtime is never read as "empty Area".
4. New user-facing text is `options.abort.entry_not_loaded` and `options.step.not_loaded` (title, description). An options-flow abort belongs under `options.abort`, not `config.abort`; `strings.json` has only `step` and `error` there today, so the `abort` block is new. The keys are added to `strings.json`, `en.json` and `de.json` (the six other languages fall back to English); the placeholder text contains stored values only. This is the only string change allowed in the step 3 PR.
5. Later steps do not re-read the runtime: they use `self.area`, cached at `config_flow.py:557`. A flow opened while the entry was loaded would keep a stale Area and still save options (`_update_options`, `:552`) after the entry unloaded. Decision: `_update_options` checks `get_legacy_area(hass, entry) is self.area` and otherwise aborts with `entry_not_loaded` without writing. No options are ever written from a flow whose runtime is gone, and nothing is ever written by the read-only step.

Tests: an entry that unloads between two flow steps aborts at the save and writes nothing; unloaded legacy entry shows the read-only step and aborts with the translated reason; `entry.options` / `entry.data` are
identical before and after; no repair issue or registry change happens; an entry that unloads between two flow steps aborts instead
of raising; a loaded entry's flow is unchanged (existing tests); the GlobalEntry flow is unaffected (it has no options flow).

## 4. Behaviours that must not change

1. Meta Areas see the regular Areas of the same and of other entries during their own `SETUP_IN_PROGRESS`.
2. A failed setup leaves nothing behind: no runtime, no listener, no registry entry created by cleanup.
3. A failed unload keeps Areas, listeners and entities readable and usable. A second unload of a `FAILED_UNLOAD` entry is refused by Home Assistant (`config_entries.py:164,1110-1111`) and never reaches `async_unload_entry`; only a restart recovers it.
4. `SIGNAL_AREAS_CHANGED` listeners never read the Areas of the entry that has just been unloaded.
5. Iteration order (decision B in section 3b). Also `get_active_areas()` of a Meta Area lists its children in the same sorted order. Today it is the order in which each entry reached the early assignment (`:664`; the second assignment keeps the position; a reloaded entry moves to the end). It becomes the registry order of the entries. Reviewed consumers: the Meta presence sensor attribute `areas` (`binary_sensor/presence.py:1238`, built from `get_child_areas()`, `base/adaptive.py:784`) changes its order across legacy entries (a single GlobalEntry is unaffected); `dashboard.py:1170` and `meta_summary.py:27` sort; the media player order (`media_player/__init__.py:121`) only reaches a debug log; services and environment consumers aggregate. Decided: sort `get_child_areas()` by Area id, see section 3b.
6. Services resolve Areas at call time and keep raising `area_not_loaded` for entries that exist but are not `LOADED`.
7. No change to `entry.data`, `entry.options`, unique IDs or device identifiers.

## 5. Process-wide state stays in `hass.data`

| Key | Why it cannot be entry runtime |
| --- | --- |
| FCFS: lamp priority, automatic lamps, own reports, orphans, active groups (`light.py:406-418`, `helpers/light_priority.py`) | physical lamps are shared by Areas of several entries |
| Reload carry, reloading marks, occupancy carry (`light.py:170-219,1027`; `presence.py`) | must survive the unload that deletes `runtime_data` |
| Logbook texts, panel pending, websocket registration, migration lock | domain-wide |

No code of these paths is edited in step 3. The review must confirm by `git diff --stat` that `light.py`,
`helpers/light_priority.py` and the presence carry are untouched.

## 6. Walk-through of the 15 touch points

1. **`async_setup_entry`**: replace the early dict and the second dict as in section 3; drop `hass.data.setdefault(MODULE_DATA, {})`.
2. **`async_unload_entry`**: read the runtime from the entry; clear it before the signal; remove the `MODULE_DATA` bookkeeping.
3. **Setup rollback**: `_clear_runtime` as the final step of `_async_rollback_setup`; the existing "every step runs" guarantee stays.
4. **Failed setup**: all paths after the early assignment clear it (section 3); `return False` paths before `:664` never assign.
5. **Failed unload**: unchanged return value; the runtime stays; covered by a test.
6. **GlobalEntry**: one runtime with many Areas, `legacy_area` is `None`. An empty GlobalEntry gets an empty runtime (as today).
7. **Container entry** (inert migration container): returns before any assignment (`:479-486`); unload returns True.
8. **Several entries loaded at once**: each has its own object; `iter_runtime_areas` walks all entries; no shared mutable state between runtimes.
9. **Area iterators**: bodies change, signatures do not (see section 3). Check the "first match" consumers (point 5 of section 4).
10. **Global service handlers**: use the iterator at call time; unchanged.
11. **WebSocket API**: reaches Areas only through `dashboard.py`; no change.
12. **Config flow**: after the Bronze entity compliance PR the only reader is the options flow (`get_runtime` accessor); a legacy entry that is not loaded still raises today (`KeyError`), after step 3 the accessor must raise the same documented error, not `AttributeError`.
13. **Registry listeners**: stay in `tracked_listeners`; their callbacks read Areas through the accessor, never from a captured dict.
14. **Reload carry**: unchanged, process-wide (section 5).
15. **FCFS**: unchanged (section 5).

## 7. Test matrix

`tests/test_runtime_accessors.py`, `tests/test_runtime_helpers.py` and the writers in `tests/runtime_helpers.py` know the storage layout and are rewritten in the switch commit: `install_runtime` requires a `MockConfigEntry` that is added to `hass` (a plain string key cannot carry `runtime_data`, and an entry unknown to `hass.config_entries` is invisible to the iterator), and `clear_runtimes` walks the entries.

Existing tests that must stay green unchanged (they use the helpers): `test_setup_rollback.py`, `test_init.py`, `test_area_reload.py`,
`test_migration_meta_e2e.py`, `test_meta_area_state.py`, `test_light_multi_area_setup.py`, `test_light_coordination_regression.py`,
`test_action_setup.py`, `test_cleaning_tracker.py`, `test_dashboard*.py`, `test_diagnostics.py`, `test_config_flow.py`,


Tests to add before or with the switch (all use executed service calls or state, not internals):

| # | Scenario | Assertion |
| --- | --- | --- |
| T1 | normal setup | `entry.runtime_data` is an `AdaptiveAreasRuntime` with the Areas; `hass.data` has no `MODULE_DATA` |
| T2 | normal unload | `runtime_data` gone, Areas not iterated, `SIGNAL_AREAS_CHANGED` handler sees none of the unloaded Areas |
| T3 | reload | new runtime object, same Area ids; carry and FCFS state survive (existing light reload tests plus one executed-call check) |
| T4 | `initialize` raises | no runtime, retry succeeds |
| T5 | injected failure at `get_child_areas`, at a listener registration and at `available_platforms` (new guard) | no runtime, initialised Areas unloaded, no live listener, the Areas are no longer listed or served, retry succeeds |
| T5b | failure at `:797-804` after the forward | rolled back as in section 3a, P7 (decided, no longer an open gap) |
| T6 | platform forward fails; post-forward step fails | rollback clears the runtime last, even if an earlier cleanup step raises |
| T7 | rollback cleanup raises | original error is raised, runtime still cleared |
| T8 | failed platform unload | `FAILED_UNLOAD`, runtime kept and iterated; a second unload returns False without calling `async_unload_entry` |
| T9 | two entries set up concurrently | both runtimes independent; each Meta Area sees the other entry's children |
| T10 | GlobalEntry, legacy single-Area entry, legacy Meta entry plus container child, both setup orders | `legacy_area` only for the single-Area legacy entry |
| T11 | migration of a legacy entry (REMOVE_OLD phase) | the removed entry's runtime vanishes, the GlobalEntry keeps the same Area ids; stores untouched |
| T12 | registry change (area, device, entity update) during setup | no reload from a half-built runtime; no access to a missing runtime |
| T13 | global service call during reload | `area_not_loaded` for the reloading entry, success for others |
| T14 | FCFS with several light groups, manual on/off override, switch groups with shared members | executed calls identical before and after (run on both backends) |
| T15 | `entry.data` and `entry.options` identical before and after setup, reload and unload | equality |
| T16 | order of the Meta `areas` attribute across two legacy entries and after a reload | stable and documented (sorted by Area id if the recommended decision is taken) |
| T17 | options flow on a legacy entry that is not loaded | read-only step, translated abort, no write (section 3c) |
| T18 | failure immediately before the forward (P3, P4) | runtime cleared, initialised Areas unloaded, partial listeners cancelled, retry succeeds |
| T19 | failure during the forward (P5) | existing rollback order, runtime cleared last |
| T20 | failure after a successful forward (P6, P7) | platforms unloaded, entities gone from the state machine, runtime cleared |
| T21 | a cleanup step raises during a failed setup (platform unload, `area.unload`, listener) | the remaining steps still ran, original error raised with a note per failed step, nothing swallowed silently |
| T22 | partial cleanup (first Area's unload raises, second Area's succeeds) | second Area unloaded, runtime cleared |
| T23 | `area.unload()` called twice (rollback then HA) | no error, no double listener removal |
| T24 | FAILED_UNLOAD | runtime kept and iterated; HA's state machine refuses another unload; no code path in the integration calls unload a second time |
| T25 | two legacy entries present at once, one fails setup | the other keeps its runtime and entities; Meta Areas stop listing the failed entry's Areas |
| T26 | Meta `areas` attribute across two legacy entries, set up in both orders | identical and sorted by Area id (section 3b) |
| T27 | stored settings of an unloaded legacy entry | identical before and after opening the options flow (section 3c) |
| T28 | FCFS lamp claim and reload carry after a failed setup of one entry | the failed entry holds no claim; a lamp shared with another entry keeps that entry's priority; carries of other entries are untouched (check the executed service calls) |
| T29 | each tracked listener is called exactly once during rollback and the list is emptied afterwards | no `ValueError`, no logged exception |
| T30 | rollback sends `SIGNAL_AREAS_CHANGED`; a second entry's Meta `child_areas` and the panel refresh | stale slugs gone (needed for T25) |
| T31 | cancellation (`CancelledError`) during `initialize` | same cleanup as an exception, error re-raised |
| T32 | failure at P1-P4 | no room-usage store write (`hass_storage` unchanged) |
| T33 | the same Area id under a GlobalEntry and a legacy entry (migration) | stable order by (Area id, entry id) |
| T34 | P7: orphan device removal raises halfway | rollback runs, runtime cleared, original error raised |
| T35 | reload mark and carry after a failed setup, once the setup lock is released | both dropped (`light.py:188-221`); a late Repair evaluation task does not raise |

## 8. Implementation order (step 3 PR, one topic)

1. Test additions T1-T35 first, written against the accessors so they pass on the current backend (T1 and the leak cases of T5 are marked expected-fail until the commit that fixes or switches them).
2. Add the cleanup guard over `:664-762` and `:797-804` (decision A), still on `hass.data`: unload Areas, cancel listeners, pop the entry data. This is an observable fix (failed entries disappear), separate commit.
3. Switch the writers in `__init__.py` and `tests/runtime_helpers.py` (`install_runtime` creates `entry.runtime_data`; key-only installs need a MockConfigEntry): one commit.
4. Switch the accessor bodies in `runtime_data.py`, remove `MODULE_DATA` bookkeeping and the constants `DATA_AREAS`, `DATA_TRACKED_LISTENERS`, `DATA_AREA_OBJECT` if unused: one commit.
5. Step 4 (typing, docs, `DECISIONS.md`) in its own PR.

Intermediate states: after commit 2 the old backend is complete and correct; after commit 3 the writers and accessors must switch together
(split only if the helpers can write both places). Do not leave a state where writers use `runtime_data` and readers use `hass.data`.

## 9. Rollback strategy

Revert the step 3 PR alone: steps 1, 2 and 4 work with either backend; nothing persistent changes, so no data repair is needed.
If a regression appears after a release candidate, the revert restores the previous in-memory layout without a migration.

## 10. Acceptance criteria

- `grep -rn MODULE_DATA custom_components tests` finds nothing (except removed constants' history).
- Full suite green, combined coverage not below the current level (96.1 %), `tests/test_setup_rollback.py` unchanged.
- T1-T35 present and passing; T14 produces identical executed calls on both backends.
- `git diff --stat` shows no change in `light.py`, `helpers/light_priority.py`, `binary_sensor/presence.py` carry code or any storage file; `strings.json`, `en.json` and `de.json` change only by the `entry_not_loaded` keys of section 3c.
- Graphify `affected --depth 3` on `iter_runtime_areas` before and after lists the same dependents.
- `runtime-data` row in `ASSESSMENT.md` moves to PASS with evidence; Bronze count is then 14 PASS, 5 N/A.

## 11. Open points for the implementer (not decisions)

- **R9:** closed by decision C (section 3c).
- **R10:** closed by the review (section 4, point 5); only the Meta `areas` attribute order needs the recorded decision.
- **R13:** the exterior-sensor scan reads only legacy runtimes; preserve.
- HA minimum version 2026.8 was not checked separately for the `hasattr` guarded delete; verify by running the step 3 PR on HA 2026.8 as well.

## 12. Architecture review (agent `architecture-reviewer`)

Verdicts against source, and what changed in this document:

| Risk | Verdict | Change |
| --- | --- | --- |
| Clearing before `SIGNAL_AREAS_CHANGED` | confirmed safe (`__init__.py:875,880` today; no `__delattr__` override; HA's delete is guarded by `hasattr`) | use `object.__delattr__` directly |
| Unguarded listener block | confirmed leak, and larger than described: also `:670-672`, `:753-759` and `:797-804`; failed entries keep listing their Areas | one guard over `:664-762`, decision on `:797-804`, observable fix pinned by T5/T5b |
| Concurrent setup of several entries | refuted as a risk (HA sets up concurrently, `setup.py:473`; the runtime is assigned where the early map is; nothing outside `__init__.py` reads `tracked_listeners`) | none |
| Iteration order | confirmed observable (Meta `areas` attribute), and today's order was misdescribed | section 4 point 5, T16, recorded decision |
| Retry after `FAILED_UNLOAD` | design claim wrong: HA refuses the second unload | section 4 point 3 and T8 corrected |
| Tests listed as unchanged | wrong for the accessor and helper tests | section 7 |
| Test helper `install_runtime` with string keys | cannot work with `runtime_data` | section 7 |
| REMOVE_OLD migration | valid as written (`async_remove` unloads first, `migration.py:442`) | T11 unchanged |
| Optional safety net: iterate only `LOADED`, `SETUP_IN_PROGRESS`, `UNLOAD_IN_PROGRESS`, `FAILED_UNLOAD` | not adopted: a second behaviour change; the guard fixes the cause | open for the PR if a cleanup gap is found |

The reviewer ran no Graphify commands (the brief carried none); all verdicts come from source and the pinned Home Assistant. Not checked: Home Assistant 2026.8.

### Second review (same agent, after sections 3a-3c)

| Question | Verdict | Change made |
| --- | --- | --- |
| Area unload idempotent (`base/adaptive.py:204-225`, `room_usage.py:312-317`) | confirmed | none |
| `room_usage.async_unload` side effects | it saves its store on every call | P1-P4 never call it; T32 |
| Tracked listeners idempotent | refuted: second call raises or logs | call once, empty the list; T29 |
| HA cleans nothing after a failed setup | refuted: it runs `async_on_unload` callbacks, only `runtime_data` stays | text in 3a corrected |
| Change signal on rollback | missing; T25 would fail | rollback sends `SIGNAL_AREAS_CHANGED`; T30 |
| P2 catches only `Exception` | confirmed | `BaseException`; T31 |
| P7 and registry rule | rollback itself touches no registry; orphan removal already ran | documented exception, no reorder |
| Ownership of the listener list | confirmed workable (no closure holds it) | none |
| HA lifecycle (`SETUP_ERROR` recoverable, reload, double cleanup) | confirmed | none |
| Area sorting | safe; tie on migration | tie-break by entry id; T33 |
| Options flow | partly refuted: key under `options.abort`; later steps use cached `self.area`; section 10 forbade string changes | 3c items 4, 5 and section 10 corrected |
| Rollback strategy vs `FAILED_UNLOAD` | confirmed | none |
| FCFS and reload carry after a failed setup | open, leaning refuted (claim released at `light.py:924-926`, carry and mark dropped after the lock, `:188-221`) | T35 |

Remaining objections (open, not blocking the design): whether `assign_area_slugs` writes before P1 is not verified; the `ALL` category path of FCFS and `_async_drop_occupancy` in `presence.py` were not verified; the Repair evaluation task is untracked (known gap, pinned by T35); Home Assistant 2026.8 was not checked.

## 13. Review of the implementation (agent `architecture-reviewer`, step 3 PR)

Verdict: the implementation meets the design; no resource leak, double cleanup, hidden original error or exposure of unloaded Areas in the normal paths.

| Finding | Handling |
| --- | --- |
| L1: a cancellation inside a cleanup step skipped the remaining steps | fixed: `_run` remembers the first `BaseException`, finishes every step, clears the runtime, sends the signal and re-raises it last; test `test_cancellation_inside_the_rollback_does_not_skip_the_other_steps` |
| L2: removing an entry in `FAILED_UNLOAD` (Home Assistant deletes it from its registry, never unloads it again, then calls `async_remove_entry`) left its Areas, timers and listeners running without a signal | fixed in `async_remove_entry`: it releases the still attached runtime once (room usage, Areas, tracked listeners), clears it and sends one `SIGNAL_AREAS_CHANGED` when a runtime existed. The entry is already out of the registry, so no reader sees its Areas during the signal; a regular unload leaves no runtime, so there is no second signal. Tests: `test_removing_an_entry_in_failed_unload_releases_it_and_signals_once` and four neighbours in `test_runtime_data_lifecycle.py` |
| `get_active_areas()` order also follows the sorted child order | recorded in section 4 point 5; `test_active_areas_of_a_meta_area_are_stable_across_setup_orders` |
| P7 for a container entry | `test_final_step_failure_of_a_container_entry_is_rolled_back` |
| Pre-existing: after a partial forward, unloading a platform that never loaded may raise inside Home Assistant; the rollback notes the error and continues | unchanged, noted |
