# Shared lamps: competing automatic commands (decided 2026-12-05)

> **Historical analysis; the question is decided.** The sections below "Status" are the analysis
> as written before the decision, about the behaviour without coordination. They are not a
> description of the current behaviour and hold no open task.

## Status

**The question that was open:** what happens to a lamp that several Areas switch when their
automations disagree, and whether a command of another Area counts as manual intervention.

**Decision:** option A below was accepted first and replaced on the same day, before any release,
by **first come, first served** ([DECISIONS.md](../DECISIONS.md)).

**Implemented behaviour** (`helpers/light_priority.py`, `light.py`; full description in
[light groups, "Shared lamps"](../source/features/light-groups.md#-shared-lamps)):

- The Area whose automatic on was executed first has priority per physical lamp while its own
  automation needs it; other Areas with a need wait and take over without a new command.
- Automatic commands of any Area are not manual intervention.
- Of the questions listed under option A: an off because it is bright releases the priority
  instead of forcing the lamp off; an active blocking state also releases it; automatic commands
  only switch on or off, so there is no brightness or colour to arbitrate.

**Limits that remain:** the priority is not stored, so a restart starts without it and orders the
first decisions by Area ID. deCONZ and Hue v1 groups that list no members can overlap without
being noticed. Acceptance on Home Assistant OS is pending
([CURRENT_STATE.md](../CURRENT_STATE.md)).

## How commands were issued before

Each light group of each Area decides on its own (`light.py`, `_run_group_command`,
`helpers/light_transition.py`) and calls `light.turn_on`/`turn_off` for its own group. There is
no coordination between Areas. A group recognises its own calls by a request registry **per
Area** (`helpers/light_origin.py`). Any other change of a member is treated as manual
intervention.

## Measured behaviour with the pause switched off

Temporary probe in the test environment (Home Assistant 2026.10.4), not committed, no real
instance. Two Areas A and B, one shared lamp, occupancy activation.

| Situation | Result |
| --- | --- |
| A and B occupied, B becomes clear | B switches the lamp off although A is occupied. A records a **manual override** (`manual_off`) and does not switch it on again on A's next activity |
| Same with A and B swapped | Same result: whoever leaves first switches off |
| B occupied again later | B switches on; B's next clear darkens A again |
| Mixed groups (shared lamp plus own lamps) | A's group stays on through its own lamp, so no override; the next event of A restores the shared lamp. The result depends on the group composition |
| Reload while A occupied, B clear | Depends on the setup order: lamp off with an override in A, or lamp on |
| A person switches the lamp off, both occupied | Both Areas record an override (as intended) |
| One Area, two groups with different brightness modes | The group that reacts to the transition wins; no override |

Two separate problems: (1) a call of another Area counts as manual intervention, (2) nothing
says which command should hold when Areas disagree.

## Options

Problem (1) should be solved in every option: calls of Adaptive Areas from any Area are not
manual intervention.

| | A: shared lamp stays on while an Area needs it | B: last command wins, stated as the rule | C: keep the pause (status quo) |
| --- | --- | --- | --- |
| An Area leaves while another is occupied | its OFF leaves out the shared lamp | lamp goes off | nothing automatic |
| Lamp comes back for the other Area | not needed | only at that Area's next transition or activity | n/a |
| ON against OFF | ON holds | event order decides, also at reload | n/a |
| Priority between Areas | none; but a rule "ON holds" | none | none |
| Effort | coordination across Areas; OFF must address lamps instead of the whole group; reload and removal cases | small: shared recognition of own calls | none |
| Fits "several Areas may control the lamp" | yes | yes | no |

Questions to decide with option A: does a bright-triggered OFF count like a vacancy OFF; does a
blocking state (for example sleep) of one Area switch off a lamp another Area needs; which
brightness or colour applies when two Areas switch on with different settings.

Recommendation given: A. The expected behaviour of option B was a design assumption and was not
measured.
