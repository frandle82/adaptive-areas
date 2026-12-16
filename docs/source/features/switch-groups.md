# 🔀 Switch Groups

The **Switch Groups** feature builds up to two groups of `switch` entities that you choose yourself, **Sleep switches** and **Task switches**, plus one combined group of all their members. The groups are controlled by the state of the Area. Meta Areas do not offer this feature.

## Configuration

Enable **Switch groups** in the Adaptive Areas panel (**Configuration**, choose the Area).

| Option (per group) | Default | Description |
|---|---|---|
| **Switches** | empty | The members. Switches of every Home Assistant area can be chosen; their area assignment is not changed. Excluded switches and switches created by Adaptive Areas are not offered as new members. |
| **Active in these states** | none | Area states in which the action is carried out: occupied, extended, sleep, accented. |
| **React to changes of** | occupancy, state | Which changes of the Area state the group reacts to. |
| **Action** | turn on | Turn on or turn off. |
| **Run the opposite action automatically** | yes | Whether the group switches the opposite way when its conditions end or the Area becomes clear (see below). |

### The panel editor

The panel shows two group choices, **Sleep** and **Tasks**, each with its number of switches and its action. Choosing one opens its editor; unsaved input is kept when you switch between the groups. Each editor has the same sections:

1. **Select switches**: the members. Excluded members stay visible and are marked.
2. **When should it switch?**: occupied, extended, sleep, accent (several allowed).
3. **Which action should run?**: turn on or turn off.
4. **Opposite action**: yes or no.
5. **Advanced settings** (collapsed): the stored triggers of the former "React to changes of" setting, each on its own: **Change of occupancy**, **Change of brightness (dark)**, **Change of extended** and **Change of sleep**. A stored partial selection is shown exactly; the legacy value `state` is shown as the three state triggers it stands for and is kept as stored until you change the selection.

Below the sections, **Check behaviour** describes the current settings in words. It only states what the group does; it does not simulate transitions. The panel also shows a notice while the **Switch group control** switch of the Area is off. That switch is separate from enabling the feature: enabling decides whether the groups exist, the control switch pauses the automation.

The stored keys are `sleep_switches_inverse_action`, `task_switches_inverse_action` next to the existing ones.

## Disabling, emptying, removing

* **Disabling** the feature keeps the switches and settings. Nothing is switched while it is disabled, and enabling it again restores them, also after a reload.
* **Emptying** a group: remove all its switches and save. The group stays empty.
* **Removing a member**: remove it and save. There is no separate action that deletes the whole stored configuration.
* A field that a save **does not contain** stays as it is.

## Excluded switches

A switch the Area excludes is never switched. It is not offered as a new member. One that is already stored stays stored; the panel marks it as excluded, so you can remove it yourself. A switch of another Home Assistant area is not excluded by that.

## Behaviour

* Nothing happens while the **Switch group control** switch of the Area is off.
* While Home Assistant starts, no group is switched. Changes of the Area during the start are not carried out afterwards; the next change decides.
* While the Area is occupied and one of the selected states applies, the group carries out its **main action**. When that no longer holds, or when the Area becomes clear, it carries out the **opposite action** (for a group set to **turn off** that is switching on, subject to the order below). Without a selected state it only reacts to the Area becoming clear.
* With **Run the opposite action automatically** set to **no**, a group never carries out the opposite action by itself: Adaptive Areas leaves the switches as they are when the conditions end and when the Area becomes clear; other automations and manual use can still switch them. The main action, the manual override and the Switch group control switch are not affected, and the other group is independent. Existing installations have no stored value, which counts as **yes**.
* When the Area becomes clear, the combined group is turned off, but only if the opposite action is on for both groups. If one group opted out, the combined group does nothing at that point; the groups that still have the opposite action switch their own members.
* Switching a group by hand while the Area is occupied holds its switches until the Area is clear (see **Switching by hand**).
* Selected switches that are excluded, disabled or unknown to Home Assistant are not used. Unavailable switches stay selected; Home Assistant skips them.

## Switching by hand

Administrators find the switch groups of an Area under **Room details → Control → Switch groups**. Each group that exists shows its name and category, the state Home Assistant reports (on, off, unavailable or unknown), what the automation does with it, held switches and contradicting group requests. **On** and **Off** call `switch.turn_on` or `switch.turn_off` for that group with the user's context. The view shows only reported states; a sent command is not yet a confirmed change.

Every command to a switch group that does not come from its own automation is a manual choice: from the panel, from any other Home Assistant surface and from your own automations or scripts. It is recognised by its context, so it counts even if the group state does not change or an automatic command has not been reported yet. While the Area is occupied:

* The operated group's automation is paused, and its switches are held.
* A held switch is also left alone by every other group that contains it; their other switches stay automated.
* The combined group stands for all its switches, so operating it holds them all.
* The hold ends when the Area becomes clear. A choice made while the Area is already clear holds nothing.

### When a command fails

A manual command is sent to each switch of the group separately, with the context of the caller, so its outcome is known per switch. While it runs, all of them are held. Afterwards:

| Outcome | Manual hold of this command |
| --- | --- |
| Every call succeeds | All switches, as described above. A successful call does not prove that a device switched; the hold stays even if the device never reports the new state. |
| Every call fails and no switch reports the new state | None. The automation goes on as before. |
| Some calls fail | Only the switches that may have been switched. The failed ones stay with the automation. |
| A call fails but the switch reports the new state | That switch, because the command did reach it. |
| A call of an inner switch group fails | That group's switches stay held, because what it reached cannot be told. |

Holds from earlier commands or from changes at a device are never removed by a failed command, and two overlapping commands do not remove each other's holds. Nothing is sent to make up for the error: the next change of the Area state decides again. The error is shown to the caller and recorded in the Decision Trace (`manual_command_failed` or `manual_command_partly_failed`). If a device carries out a reported failure later and the group state changes with it, that counts as a manual change.

A group that contains another switch group is switched as a whole, and the switches behind the inner group are held too. If the members of an inner group cannot be determined, the panel locks the affected group and says why; the other groups stay usable. The lock applies to the panel only: Home Assistant's own group entity can still be operated, and is then treated as a manual choice as far as the members are known.

## One decision for all groups

The groups of an Area do not act one after the other. On a change of the Area state Adaptive Areas first collects what every group asks for, derives one target per switch and only then switches. The result does not depend on how quickly the devices report. For one switch this order applies:

1. A manual choice holds the switch until the Area is clear, also against another group that shares it.
2. The main action of a group whose states apply beats the opposite action of any group.
3. Among opposite actions, switching off wins over switching on.

Two main actions have equal rank. If one active group turns a switch on while another turns the same switch off, neither wins and no opposite action overrides them: the switch gets no command and keeps the state it has. The other switches of the Area are decided as usual, and the Decision Trace records the conflict. The next change of the Area state that leaves only one of the two active decides the switch again.

### Shared switches across Areas

A physical switch may belong to groups of several Areas. Its decision is made once, for all Areas together, by one central coordinator (the same order as above, applied to every group of every Area):

1. A manual choice holds the switch in **every** Area, not only where it was made. The hold ends by the rule of the Area that made it: when that Area becomes clear.
2. The main action of any Area whose states apply beats the opposite action of any Area.
3. Two main actions that contradict each other leave the switch untouched. Opposite actions among each other end off.

The order of the Areas never decides. Requests that arise in the same moment are judged together, whichever Area reported first. Switches that no one contests are switched as usual. When the contradiction ends without a new change of the Area state (an Area is removed, switched off or no longer applies), the main action that was held back is carried out then. A command that a group is only waiting for is not repeated by another Area, and a command of one Area is never read as a manual choice in another.

A group that contains members of unknown content does not block the independent switches. The affected switch gets no command while another Area asks for it with a main action; the Decision Trace says `switch_membership_unknown`. When the contradiction ends, `conflict_resolved` is recorded.

Because the combined group switches off at clear when both groups have the opposite action on, or when only one group exists and has it on, a group set to **turn off** does not switch its members back on in that case. It does so only if the other group exists and has the opposite action off.

A switch gets a command only if it needs one: not if it already has the state or a command to that state is still waiting for its report (for up to 60 seconds), and not while it is unavailable. An unknown state is not read as off. A failed call is not repeated; a later change of the Area state decides again.

## Reload and restart

The hold of a whole group is the `controlling` attribute of the group entity, which Home Assistant restores. No other data is stored.

* **Reload of an Area that is still occupied:** the hold stays. It still protects the switch in every Area that shares it, and nothing is switched while the setup runs.
* **Reload of an Area that is free by then:** the hold ends. It is judged once, at the first Area event after the presence of the Area has been evaluated, not by the state the Area has before that.
* **Restart of Home Assistant:** the same, from the group state Home Assistant last wrote to its restore store (at stop and regularly in between). An Area that was left while Home Assistant was down has its hold ended. After a crash the stored state may be older than the last manual choice, and then that choice is missing.
* **Hold on part of a group** (after a partly failed command) is only in memory: a reload or a restart ends it.
* A restored hold ends as before, when its Area becomes clear; another Area clearing never ends it.

## Lost presence sources

If every measuring presence source of an Area is `unavailable` or `unknown`, the Area still turns `clear` when its clear timeout ends, but nothing was measured: **no opposite action is sent and no manual hold ends**, also not for a switch the Area shares with another Area. The Decision Trace says `presence_unknown`. When a source measures absence again, the held-back clear is carried out once (`absence_confirmed`): the opposite actions run and the holds end as they would have then, unless the Area was occupied in between. A reload forgets a held-back clear; a restored hold also stays while nothing measures and ends when absence is measured. Presence Hold, Wasp in a Box and the BLE monitor do not count as a measurement by their existence. An Area with no measuring source at all keeps its behaviour. Fans, media players and Meta Areas are not covered yet (see Known limits).

## Known limits

* The panel always offers the four states.
* While no source measures, fans and media players still react to the clear timeout; a Meta Area is judged unconfirmed only when none of its members reports a usable state.
* A switch that two active groups want in opposite states stays as it is. A command that was already sent before the conflict arose is not withdrawn: it cannot be recalled, and an Area that only later asks for the opposite sends nothing new.
* Across Areas only requests of the same moment are judged together; a later request is judged against the groups that are active then. Devices that report slowly may pass through the state of the earlier command in the meantime (see the 60 second limit above).
* The unknown members of a group of another Area, which is already active, are not considered when judging a different switch.
* A hold on only part of a group, after a partly failed command, is kept in memory: a restart or reload ends it. See "Reload and restart" for the hold of a whole group.
* A switch changed by hand while its device has not yet reported an earlier command cannot be told apart from that report.
* Nested switch groups are followed only as far as they declare their members. A group that declares none cannot be told from a single switch. The rule for contradicting group requests follows nested groups as far as they declare their members.
* After a restart or reload the stored setting applies at once.
* The summary describes the settings; whether a switch actually reacts still depends on the device.
