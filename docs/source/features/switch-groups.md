# 🔀 Switch Groups

The **Switch Groups** feature builds up to two groups of `switch` entities that you choose yourself, **Sleep switches** and **Task switches**, plus one combined group of all their members. The groups are controlled by the state of the Area. Meta Areas do not offer this feature.

## Configuration

Enable **Switch groups** in the Adaptive Areas panel (**Configuration**, choose the Area) or, for a single-Area entry, in its options flow. Both edit the same stored settings.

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

The options flow offers the same stored values in a plainer form. Both write the same keys (`sleep_switches_inverse_action`, `task_switches_inverse_action` next to the existing ones).

## Disabling, emptying, removing

* **Disabling** the feature (panel or options flow) keeps the switches and settings. Nothing is switched while it is disabled, and enabling it again restores them, also after a reload.
* **Emptying** a group: remove all its switches and save. The group stays empty.
* **Removing a member**: remove it and save. There is no separate action that deletes the whole stored configuration.
* A field that a save **does not contain** stays as it is.

## Excluded switches

A switch the Area excludes is never switched. It is not offered as a new member. One that is already stored stays stored; the panel marks it as excluded, so you can remove it yourself. The options flow shows it without a mark. A switch of another Home Assistant area is not excluded by that.

## Behaviour

* Nothing happens while the **Switch group control** switch of the Area is off.
* While the Area is occupied and one of the selected states applies, the group carries out its **main action**. When that no longer holds, or when the Area becomes clear, it carries out the **opposite action** (a group set to **turn off** is therefore turned on). Without a selected state it only reacts to the Area becoming clear.
* With **Run the opposite action automatically** set to **no**, a group never carries out the opposite action by itself: Adaptive Areas leaves the switches as they are when the conditions end and when the Area becomes clear; other automations and manual use can still switch them. The main action, the manual override and the Switch group control switch are not affected, and the other group is independent. Existing installations have no stored value, which counts as **yes**.
* When the Area becomes clear, the combined group is turned off, but only if the opposite action is on for both groups. If one group opted out, the combined group does nothing at that point; the groups that still have the opposite action switch their own members.
* Switching a group by hand while the Area is occupied pauses its automation until the Area is clear.
* A switch that belongs to both groups follows each group's own setting.
* Selected switches that are excluded, disabled or unknown to Home Assistant are not used. Unavailable switches stay selected; Home Assistant skips them.

## Known limits

* The panel always offers the four states; the options flow offers the states the Area can currently detect.
* A switch that belongs to both groups is switched by whichever group acts first; a group with the opposite action off never switches it back, but the other group may, according to its own setting.
* After a restart or reload the stored setting applies at once.
* The summary describes the settings; whether a switch actually reacts still depends on the device.
