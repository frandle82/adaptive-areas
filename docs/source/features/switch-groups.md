# 🔀 Switch Groups

The **Switch Groups** feature builds up to two groups of `switch` entities that you choose yourself, **Sleep switches** and **Task switches**, plus one combined group of all their members. The groups are controlled by the state of the Area. Meta Areas do not offer this feature.

## Configuration

Enable **Switch groups** in the Adaptive Areas panel (**Configuration**, choose the Area) or, for a single-Area entry, in its options flow. Both edit the same stored settings.

| Option (per group) | Default | Description |
|---|---|---|
| **Switches** | empty | The members. Switches of every Home Assistant area can be chosen; their area assignment is not changed. Excluded switches and switches created by Adaptive Areas are not offered. |
| **Active in these states** | none | Area states in which the action is carried out: occupied, extended, sleep, accented. |
| **React to changes of** | occupancy, state | Which changes of the Area state the group reacts to. |
| **Action** | turn on | Turn on or turn off. |

Settings that a save does not contain stay as they are. To empty a group, remove its switches and save. Disabling the feature in the panel keeps its settings for later; deselecting it in the options flow removes them.

## Behaviour

* Nothing happens while the **Switch group control** switch of the Area is off.
* While the Area is occupied and one of the selected states applies, the group carries out its action; otherwise it does the opposite. Without a selected state it only reacts to the Area becoming clear.
* When the Area becomes clear, each group does the opposite of its action (a group set to **turn off** is therefore turned on), and the combined group is turned off.
* Switching a group by hand while the Area is occupied pauses its automation until the Area is clear.
* Selected switches that are excluded, disabled or unknown to Home Assistant are not used. Unavailable switches stay selected; Home Assistant skips them.
