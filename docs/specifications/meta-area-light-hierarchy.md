# Meta-Area light hierarchy (Phase 21)

**Status: implemented behind a global switch that is off by default** (branch
`feat/meta-area-light-hierarchy`, pull request not merged). With the switch off the behaviour is
exactly the former one: *first come, first served* per physical lamp
(`../DECISIONS.md`, [shared-lamp-commands.md](shared-lamp-commands.md)). Sections 1-13 are the
original analysis; section 14 records what was built and where it deliberately differs.

## 1. Goal and non-goals

Goal: define a deterministic precedence for **automatic** light control when a normal Area and
one or more Meta-Areas want to switch the same physical lamp.

Target priority (highest first):

1. Global Meta-Area
2. Floor Meta-Area
3. Interior / Exterior Meta-Area
4. Normal Area

Non-goals: no change to manual override rules, to light group membership, to the Home Assistant
area rules or to the `AGENTS.md` product rule "the user's configuration is authoritative". The
precedence only decides which *automatic command* is executed for a lamp; it never removes or
reassigns a group member.

## 2. Verified current state (source, `HEAD` 7ff33f8 plus Phase 20 working tree)

| Topic | Where | Fact |
| --- | --- | --- |
| Per-lamp claims | `helpers/light_priority.py` (`LampPriority`) | `request`/`release`/`owners`/`claim`; queue per lamp; the Area whose automatic ON executed first owns the lamp until it releases. Ties on restore are ordered by Area id. |
| Group resolution | `helpers/light_ownership.py` (`expand_members`, `resolve_group_tree`) | One resolution (`resolve_lamps`) over `entity_id`, declared members and `group_entities`: nested groups resolved to physical lamps, bounded by `MAX_GROUP_NODES=500` and `MAX_GROUP_DEPTH=16`; unresolved or unknown members are reported, never treated as conflict-free. |
| Ownership save/runtime | `helpers/light_ownership_runtime.py` | Sharing detection on physical entity ids; findings are informational and never block a save. |
| Command path | `light.py` `AreaLightGroup._run_group_command`, `_command_targets`, `_claimed_lamps`, `_manually_held_by` | ON leaves out lamps another Area owns; OFF releases the own need and leaves out lamps any group still needs or is about to switch on. With lamps left out, the remaining physical lamps are switched instead of the group entity. |
| Meta lights | `light.py` `AdaptiveLightGroup` (ALL group), `_meta_member_lights` | A Meta-Area has an ALL group whose members are the groups its children created. It is a presentation aggregate; it has no automatic decision and no claim. |
| Hierarchy | `base/adaptive.py` `get_child_areas` | Global: every non-Meta Area. Floor: Areas with the same `floor_id`. Interior/Exterior: Areas with that `type`. Sorted by Area id, deterministic. Meta-Areas are never children. |
| Manual override | `light.py` `_set_manual_override`, `_manually_held` | Only switching a light on or off by hand starts an override; dimming, colour and colour temperature do not. |
| Trace | `area.decision_trace`, `_trace_group` | Per Area, bounded, privacy-preserving; reason codes such as `held_by_other_group`, `stale_decision`, `manual_override_active`. |

Consequence: today a Meta-Area **does not issue automatic light commands at all**. Meta
precedence therefore needs a *new* source of control claims (Meta decision), not just a new
ordering of existing ones. This is the central implementation risk (section 11).

## 3. Hierarchy model

- `level(area)`: Global = 0, Floor = 1, Interior/Exterior = 2, Normal Area = 3 (lower is
  stronger).
- A lamp is **affected** by a Meta-Area only if it is a physical member of one of the Meta-Area's
  child Areas' light groups (resolved through `resolve_group_tree`) and is not in the Meta-Area's
  `exclude_entities`. Unaffected lamps are never claimed, never switched.
- Membership of a lamp in several Meta levels is normal (an Area is under Global, its Floor and
  its type). The strongest level with an active claim on the lamp decides.
- Meta levels are structural: independent of setup order, of the order of events and of the
  Global entities setting of Phase 20. **The hierarchy must not read the global presence entity**
  (it may be suspended); it reads the Area runtime state (`area.states`, `is_occupied`) of the
  Meta-Area object, which exists whether or not global entities are provided.

## 4. Vocabulary: three separate things

| Term | Meaning | Where it lives |
| --- | --- | --- |
| **Desired state** | What the owner's automation wants for a lamp (on / off / no wish). Pure function of Area state and configuration. | Per Area (and per Meta-Area) |
| **Control claim** | The right to execute a command for a lamp, with a level and a sequence number. Derived from the desired state, never from presence alone. | `LampPriority` (extended) |
| **Service call** | The `light.turn_on` / `turn_off` actually sent for a lamp, with context. | `_run_group_command` |

They must stay distinguishable in code, trace and Control Center: a desired state without a claim
is "wanted but outranked", a claim without a call is "decided, not yet sent".

## 5. Arbitration algorithm (target)

Decided **per physical lamp**, not per group. Inputs per lamp `L`: the set of active wishes
`W(L) = {(owner, level, action, seq)}` from all Areas and Meta-Areas for which `L` is affected.

1. Drop wishes of owners whose control is disabled, whose automation is paused, or that hold a
   manual override covering `L`.
2. If `L` is currently under a manual hold, no automatic wish is executed (section 8).
3. If group membership of any wish cannot be fully resolved (unknown, unavailable group,
   depth/node limit), treat `L` as **possibly contested**: the unresolved owner still takes part
   with its level. Unknown is never conflict-free.
4. Pick the minimum `level` among the remaining wishes. If one wish: it wins.
5. Several wishes at the same level:
   - Normal Areas: keep first come, first served (existing `LampPriority` queue).
   - Meta-Areas of the same level: deterministic order by `(level, area_id, entry_id)`, the same
     key as `get_child_areas`; both ON and OFF are resolved by this order, never by arrival.
6. The winner's `action` is executed **once** for `L`. Losing wishes are recorded as
   `outranked` and kept as pending wishes (not as service calls).
7. Different actions at different levels: the stronger level wins, ON or OFF alike
   (a Meta OFF beats a normal ON, a Meta ON beats a normal OFF).
8. Commands are grouped by action: all lamps of one decision that need `turn_on` go into one call,
   all `turn_off` into another. Never one call per owner for the same lamp.
9. Recompute for the affected lamps (not all lamps) whenever a claim appears, changes or is
   released, a Meta-Area is added or removed, group membership changes, or a lamp's availability
   changes.

Order independence: the result of steps 4-7 depends only on the set of wishes, never on which
request arrived first, except among equal-ranked normal Areas.

## 6. Turn-on / turn-off rules

- A Meta claim exists only while the Meta-Area's own automation currently needs the state
  (same `releases_need` logic as for Areas). "Never infer a need from presence alone."
- Meta ON claim: normal Areas' OFF for those lamps are suppressed (kept as pending, not sent).
- Meta OFF claim: normal Areas' ON for those lamps are suppressed. The normal Area keeps its
  desired state; when the Meta claim ends, the lamp is re-evaluated (section 7).
- A suppressed command is never replayed blindly. On release the wish is **re-derived** from the
  current Area state (the existing `release_check` trigger and `_wish_validity` pattern); a wish
  whose state is gone is dropped as `stale_decision`.
- Lamps that are excluded (`exclude_entities`) or not members are never in a call.
- Dimming, colour and colour temperature are not part of the claim; they follow the winning
  owner's configured scene.

## 7. Lifecycle rules

| Event | Rule |
| --- | --- |
| Claim released | Recompute the lamp; the next lower level's pending wish is re-validated, then executed or dropped. |
| Reload / restart | Claims are runtime-only. No claim or pending wish survives; the initial evaluation runs with `trigger="initial"` and restored need ordering by `(level, area_id)`. No stale command is replayed. |
| Meta-Area removed | Its claims are released first (before entity removal), then lamps are recomputed. No service call is issued only because a Meta-Area vanished. |
| Meta-Area added | Becomes eligible after its first decision; no retroactive switching. |
| Group membership change | Re-resolve the tree, recompute only the lamps whose membership changed; lamps no longer affected lose the claim silently (no switch). |
| Global entities suspended (Phase 20) | No effect: hierarchy uses runtime Area objects. |
| Unload | Release all claims and cancel timers (`async_on_remove`). |

## 8. Manual override

Unchanged. Only a manual on/off starts an override. During an override on lamp `L`:

- no automatic wish of any level is executed for `L` (manual beats Meta);
- the override ends by the existing rules (`reset_control`, presence cleared);
- a Meta claim does not end or restart a normal Area's override, and a Meta-Area's own override
  affects only its own lamps.

## 9. Decision-trace requirements

All new reason codes are strings from a fixed list, no entity ids of other users' data, no
personal data (existing privacy rule). Needed codes (names provisional):
`outranked_by_meta`, `claim_held_by_higher_level`, `claim_released_recompute`,
`membership_unresolved_treated_as_contested`, `meta_removed_claims_released`,
`stale_wish_dropped`.

Each trace entry for a lamp decision must let the Control Center show: desired state, claim
holder (level and Area id), whether a service call was sent, and the reason. The Control
Center shows the three states of section 4 separately, with "Unknown" where a value is not
derivable. It never claims that a device reacted.

## 10. Conflict matrix (15 cases)

`N` = normal Area, `M` = Meta-Area of any level, `G` Global, `F` Floor, `T` Interior/Exterior.
"Expected" is the target behaviour; "Today" is the current first-come behaviour as verified in
`light.py`/`light_priority.py`.

| # | Case | Expected (target) | Today |
| --- | --- | --- | --- |
| 1 | N wants ON, M wants OFF for the same lamp | Meta OFF wins; N's ON is pending, not sent | Meta issues no command; N's ON runs |
| 2 | N wants OFF, M wants ON | Meta ON wins; N's OFF suppressed for that lamp, other lamps of N still switched off | Meta issues no command; N's OFF runs unless another group needs the lamp |
| 3 | F vs G | G wins | n/a |
| 4 | F vs T | F wins | n/a |
| 5 | Two Metas of the same level | Deterministic by `(level, area_id, entry_id)`, independent of arrival | n/a |
| 6 | Two N with a shared lamp | Unchanged: first come, first served | Same |
| 7 | Nested light groups | Resolve to physical lamps; claim per lamp; depth/node limits respected | Same resolution |
| 8 | Unknown group members | Treated as possibly contested; never as conflict-free; no refusal to save | Reported, not conflict-free |
| 9 | Unavailable lamp | Lamp skipped (HA ignores unavailable targets); claim kept; no failure counted as executed | Skipped, not reported as executed (`group_unavailable`) |
| 10 | Manual operation during Meta control | Manual hold wins for that lamp; automatic wishes of all levels paused | Manual hold respected per group |
| 11 | Release of a Meta claim | Lamp recomputed; N wish re-validated against current state, then executed or dropped | n/a for Meta; N: `release_check` |
| 12 | Reload during competing claims | No claim or wish survives; fresh initial evaluation; no replay | Same for N claims |
| 13 | Removal of a Meta-Area | Claims released first, lamps recomputed, no call solely due to removal | n/a |
| 14 | Simultaneous ON and OFF requests | Resolved by level then by section 5 rule 5; one call per action per lamp | In-flight sets prevent double calls among N |
| 15 | Group membership change during active control | Re-resolve, recompute changed lamps only; dropped lamps lose the claim without a switch | Re-resolved on next command |

## 11. Known risks

1. **Meta has no automatic decision today.** Introducing Meta claims is new behaviour, not a
   reorder. It must be gated behind an explicit, off-by-default switch, otherwise existing
   installations change behaviour.
2. **Priority inversion with OFF.** A stronger Meta OFF can darken a room whose normal Area is
   occupied. This must be a conscious product decision (section 6); it conflicts with the current
   "an occupied Area's lamp stays on" outcome.
3. **Reload ordering.** `LampPriority` restores by Area id; Meta levels must be part of that key.
4. **Stale replay.** Pending wishes must always be re-derived; a stored command must never be
   sent later.
5. **Unresolved groups** can make many lamps "contested" and suppress automation; needs a
   visible Control Center hint.
6. **Performance.** Recompute must be per affected lamp; whole-hierarchy recompute on each
   presence event is too costly in large installations (group tree bound is 500 nodes).
7. **Global entities setting (Phase 20)** must not become an input of the arbitration.

## 12. Test strategy

- Unit: pure arbitration function (wishes in, winner and suppressed set out) with property tests:
  order independence, determinism, idempotence.
- One test per matrix case (15), asserting **executed service calls**, as required by
  `AGENTS.md` for shared lamps: what is switched and what is left alone.
- Lifecycle: reload with competing claims, Meta removal, membership change, unload leaves no
  timers or claims.
- Regression: all of `test_light_priority*.py`, `test_light_ownership*.py`,
  `test_meta_area_hierarchy_regression.py` unchanged and green with the feature off.
- Decision trace: new codes exist, contain no entity ids of others, bounded size.
- Frontend: Control Center shows desired state, claim and call separately; DE and EN texts.

## 13. Planned implementation order

1. Pure arbitration function and `level` model, with tests, not wired.
2. Extend `LampPriority` claims with a level; behaviour unchanged for level 3 only.
3. Meta wishes derived from the Meta-Area state, behind an off-by-default option.
4. Wire arbitration into `_command_targets`; matrix tests 1-5, 14.
5. Lifecycle and recompute (cases 11-13, 15).
6. Decision trace codes and Control Center display.
7. Documentation and an acceptance plan on a copy of the HAOS installation.

Each step is its own PR; none changes automation decisions while the option is off.

## 14. Implementation (final design)

**Option.** `global_options.meta_light_hierarchy_enabled` (default `false`, only the exact value
`true` enables it). Independent of `global_entities_enabled`; no migration, entry version stays
3.12. With it off no Meta controller is registered and `AreaLightGroup` takes no hierarchy
branch.

**Arbitration core** (`helpers/light_hierarchy.py`, pure, no Home Assistant imports).
`HierarchyLevel` GLOBAL < FLOOR < TYPE (interior/exterior) < AREA. `arbitrate_lamp` collects
wishes per physical lamp and picks the lowest level number; equal Meta levels are decided by the
stable Area id; equal normal Areas keep first come, first served (`order`). The result does not
depend on input order. A manual hold yields no winner. `plan_calls` turns winners into one OFF
and one ON call per evaluation and skips lamps that are not `on`/`off` or already in the wished
state.

**Meta decision rule** (`helpers/meta_light_control.py`). A Meta Area claims only when the user
configured states for it (`meta_light_on_states`, `meta_light_off_states` in its light group
configuration; selectable: extended, sleep, accented, dark, bright) and the Meta Area's own
calculated secondary states contain one of them. OFF wins over ON in the same Area. Presence
alone never creates a claim, and a Meta Area never derives OFF from absent presence. The Meta
states come from `meta_secondary_states(area)` (the child presence sensors' `states`), so the
Global Meta Area works while global entities are suspended.

**Deviation from section 5/6.** The spec planned to extend `LampPriority` with levels. The
implementation keeps `LampPriority` untouched and adds a separate `MetaLightControl` per `hass`
whose claims are *holds*: `AreaLightGroup._command_targets` and `_released_targets` subtract the
lamps a Meta claim holds (plus doubtful members of unresolved groups). This keeps level 3
behaviour byte-identical and makes unresolved groups conservative (never assumed free).

**Release and recompute.** When a claim ends, `host.reevaluate` makes every active group re-run
its decision from the current state (`async_meta_claim_released`); nothing stored is replayed.
`_applied` remembers executed (lamp, action) pairs per claim, so an unchanged claim repeats no
call; a failed call counts as attempted for that claim and is traced as `action_failed`, not
retried.

**Simultaneity and blocked service calls (Phase 21a).** Evaluations are coalesced (one task,
dirty flag, waits for the entry setup lock). Every claimed lamp that a call of a normal Area is
still switching is *withheld*: it is left out of the Meta call and traced as `call_in_flight`;
all other lamps are switched normally. There is **no timer and no polling**. The end of the
running call (`AreaLightGroup._run_group_command`, `finally`) calls
`MetaLightControl.in_flight_ended()`, which asks for a new evaluation only if a claim was
waiting. That evaluation reads the claims, manual choices and lamp states of that moment, so a
claim that ended meanwhile sends nothing and no stored command is replayed. A timeout must never
free a lamp: a slow service (or an ON that is still on its way) is exactly the case where a
contradicting OFF would end up in the wrong order. Judged again right before every call: still
the winner, not manually held, no call running, lamp still in the opposite state. Normal Areas
are safe against Meta calls by construction: `_winners` stays unchanged while a Meta call is
awaited (it changes only in the next evaluation), so `hold_for` keeps them away from those lamps.
The decision of an Area and the claim cannot interleave: an Area sets `_in_flight` and computes
its targets in one synchronous step, and the controller updates `_winners` and decides in one
synchronous step, so in either order of the same event-loop cycle exactly one of them sees the
other.

**Claim identity.** A claim is identified per lamp by `(owner, level, action)`
(`claim_key`). `_applied` stores the key that was attempted. A different owner, level or action
is a new lifecycle: `_applied` is dropped and the transfer is traced (`claim_transferred`). A new
claim does not imply a service call: the call plan still only contains lamps whose state differs
from the wished one, so Floor ON to Global ON on lit lamps sends nothing. A late answer of a
call is stored only for a lamp whose current winner is still the claim the call was made for and
only if the controller was not reset (`_generation`), so it never marks a newer claim as done.

**Failed calls.** One attempt per claim, success or failure; `action_failed` is traced. A failed
list is retried once *per lamp* so one broken device does not hold back the others; each lamp is
therefore tried at most twice per claim. A new holder, level or action is a new claim and is
tried again once. Release and re-activation of a claim also start a new lifecycle. There is no
timer-based or unbounded retry.

**Lifecycle.** Claims are runtime data. Registration follows the entry (`async_on_unload`);
reload rebuilds claims; removing a Meta Area or turning the switch off releases its claims
silently; membership changes and lamps becoming available again trigger an evaluation.

**Trace.** Group `hierarchy` on the claiming Meta Area. Reason codes: `meta_claim_on_state`,
`meta_claim_off_state`, `meta_claim_released`, `outranked_by_higher_level`,
`lost_to_same_level`, `manual_override_holds_lamp`, `membership_unresolved`, `lamp_unavailable`,
`action_failed`, `action_executed`, `claim_transferred`, `call_in_flight`. Outcomes `claimed`, `suppressed`, `released`. A sent call is
not a confirmed physical change. No entity ids or personal data are traced.

**Tests.** `tests/test_light_hierarchy_core.py` (core), `tests/test_meta_light_hierarchy.py`
(matrix cases 1-4, 6-10, 12-15 at service-call level, plus excluded lamp, suspended global
entities, unload, failed call), `tests/test_global_options.py`, panel group
`metaHierarchyRegression`. Case 5 (two equal Metas) is covered by the core unit test only; no
runtime scenario can produce two Meta Areas of the same level with the same lamp. Case 11 is
covered by the lamp-available-again test.

**Known limitations.** Dimming, colour and colour temperature are not part of a Meta claim. The
Control Center shows claims through the existing decision trace; there is no separate live claim
view. The hierarchy has not been verified on a real installation.
