# 💡 Light Groups

The **Light Groups** feature in Adaptive Areas helps you organize and automate your lights intelligently and contextually—starting with automatic [light group](https://www.home-assistant.io/integrations/light.group/) creation and adding state-aware behavior for smarter automation.

## ✅ Basic Functionality

This feature creates Home Assistant light groups for an Area from the lights you assign to the four groups below, plus one total group with all assigned lights. No light is added to a group automatically.

!!! warning
    No group will be created while no light is assigned to any group.

## 🏠 Lights and Home Assistant areas

- **Automatic assignment follows the Home Assistant area.** Where Adaptive Areas determines the lights of an Area itself, it uses the effective area: the entity's own area, otherwise the area of its device (a child device inherits its parent's area). Sharing a floor does not add lights.
- **In your light groups you decide.** You may assign lights of any Home Assistant area, in the panel. They are switched by the presence and light rules of the Adaptive Area that owns the group; their Home Assistant area stays unchanged.
- **Two different things.** Regular light groups are built from your configuration only. The automatically determined Home Assistant area is used to pre-filter other selections and for functions that find their entities themselves (for example presence, aggregates, fan and cover groups).
- Excluded entities stay excluded.

## 🌈 Available Light Groups

You can classify your lights into **predefined groups** for specific purposes:

- **Overhead Lights** – Main ceiling lights for general illumination.
- **Accent Lights** – Decorative or highlight lighting (e.g., under cabinets, wall sconces).
- **Task Lights** – Focused lights for workspaces, desks, or reading.
- **Sleep Lights** – Dim lighting suitable for nighttime or bedtime use.

Each of these groups—when populated—automatically gets a dedicated `light.group` in Home Assistant.
They can also be linked to an area's **secondary states** (e.g., `sleep`, `accented`, `extended`) for smarter automation.

!!! warning
    🧠 To enable automation, turn on the `Light Control ($Area)` switch created by Adaptive Areas.

## 🖥️ Configuring light control in the dashboard

In the Area editor, the section **Light control** combines the former light automation (brightness limits) and the light groups. Both are still switched on separately under *General → Features* ("Light control: brightness limits" and "Light control: light groups"). Nothing is enabled automatically, and collapsing the section or a group changes neither the activation nor any entered value.

- **General settings:** the brightness source (Area illuminance sensor), the brightness limits (threshold and hysteresis in %) with a scale that shows *dark*, *in between* and *bright*, and the accent state entity.
- **Brightness limits:** *dark* is at or below the lower limit, *bright* at or above the upper limit. In between, the last known state is kept. Without a sensor value, without limits, or in between without an earlier state (for example after a restart), the brightness is *unknown*, and unknown is never treated as dark or bright. Stored limits also apply while the brightness limits are switched off.
- **Light groups (ceiling, accent, task, sleep):** each group is collapsible and shows its name, the number of lights, whether it is configured and its brightness mode. Inside, the order is: assigned lights, brightness dependency, activating area states, blocking area states and a summary of the resulting behaviour.
- **Summary:** a description of the form values only. It runs no decision logic and sends no request; the runtime behaviour is the one described below.
- **Total lighting (ALL):** has no settings. It switches the lights off together when the Area is vacated and never switches on automatically.

## ⚙️ Configuration Options

| Option                              | Type             | Default      | Description                                                                                      |
|------------------------------------|-----------------|-------------|--------------------------------------------------------------------------------------------------|
| Overhead lights                     | entity list      | blank       | Lights assigned to this group.                                                                  |
| States which this group should be on (Overhead lights) | list | `occupied` | Area states that trigger this group.                                                           |
| When should we control this light? (Overhead lights) | multi-choice  | occupancy + state | `occupancy` triggers on clear → occupied; `state` triggers on secondary state changes.         |
| Sleep lights                        | entity list      | blank       | Lights assigned to this group.                                                                  |
| States which this group should be on (Sleep lights) | list | `occupied` | Area states that trigger this group.                                                           |
| When should we control this light? (Sleep lights) | multi-choice  | occupancy + state | Same behavior explanation as above.                                                            |
| Accent lights                       | entity list      | blank       | Lights assigned to this group.                                                                  |
| States which this group should be on (Accent lights) | list | `occupied` | Area states that trigger this group.                                                           |
| When should we control this light? (Accent lights) | multi-choice  | occupancy + state | Same behavior explanation as above.                                                            |
| Task lights                          | entity list      | blank       | Lights assigned to this group.                                                                  |
| States which this group should be on (Task lights) | list | `occupied` | Area states that trigger this group.                                                           |
| When should we control this light? (Task lights) | multi-choice  | occupancy + state | Same behavior explanation as above.                                                            |

!!! warning "💡 **Control Timing Notes:** "
    - **Occupancy only:** Light group reacts when entering the room (clear → occupied) but not if the area enters a secondary state while already occupied.
    - **State only:** Light group reacts when a secondary state changes but **not** when first entering the room.
    - **Both selected (default):** Reacts on room entry **and** secondary state changes.

## 🕹️ Switching light groups in the dashboard

Administrators find the light groups of an Area under **Room details → Control → Light groups**. Each configured group that exists shows its name, the state reported by Home Assistant (on, off, unavailable or unknown), its automation mode, an active manual override and a lamp that a Meta Area currently holds. The buttons **On** and **Off** call `light.turn_on` or `light.turn_off` for that group only; there is no dimming, colour or group management.

- The state shown is the real one. A sent command is reported as sent until the group reports the new state; a failed command keeps the old state and shows an error.
- Switching here counts like switching in Home Assistant itself: the same [manual override](#-manual-override-and-ungrouped-lamps) rules apply, so no override is recorded while the Area is clear, and switching to the state a group already has changes nothing.
- Manual control wins over a Meta Area that holds a lamp. The hint only tells you that such a claim exists.
- A [shared lamp](#-shared-lamps) is switched as part of the group, and the other Area may record a manual override for it. The row names each such lamp and the other Areas that use it.
- Unavailable groups cannot be switched.
- A group that contains a light group with unknown members is locked: the row says so, and the server refuses the command without calling any light action. An unavailable or missing single lamp does not lock a group.

What Adaptive Areas can see through, for manual switching and for the [automatic control](#groups-with-unknown-members) alike:

| Member of the group | How Home Assistant tells the lamps | Result |
| --- | --- | --- |
| Home Assistant light group (helper or YAML), Adaptive Areas group, Hue room or zone | `entity_id` | resolved, nested groups included |
| ZHA group, MQTT group with the `group` option | `group_entities` | resolved; incomplete when a declared member cannot be found |
| deCONZ group, Hue group of the older bridge API | only marked as a group | members unknown |
| Any other group, for example MQTT or Zigbee2MQTT without the `group` option | not at all | cannot be told apart from a lamp; switched as configured |

A group with unknown or incomplete members, including every deCONZ group and older Hue group, is locked for manual switching in the dashboard. Adaptive Areas cannot guarantee that every lamp a command reaches is known.
- Meta Areas offer no manual light control.

## 🔁 Automatic Control

Adaptive Areas can automatically turn lights on or off based on:

- **Primary presence state**: `occupied` or `clear`
- **Secondary states**: `dark`, `extended`, `sleep`, etc.

### 🌒 The `dark` State

If the area's brightness is `dark` (from the illuminance sensor and the Light Lux limits; `unknown` never counts as dark):

- Lights turn on only when the area is both **occupied** _and_ **dark**.
- Otherwise, lights turn on anytime the area becomes occupied.

!!! note
    ✅ If the area becomes dark while already occupied, lights will turn on immediately.

#### Brightness Mode Matrix

The brightness mode of each group decides what an occupied Area does. Brightness is `dark`, `bright` or `unknown` (see [Area states](../concepts/area-states.md#secondary-states)). `unknown` is never treated as dark or bright.

| Mode | Area `occupied`, brightness `dark` | Area `occupied`, `bright` | Area `occupied`, `unknown` |
|------|------------------------------------|---------------------------|----------------------------|
| `ignore` | Turn on | Turn on | Turn on |
| `require_dark` | Turn on | Do nothing | Do nothing |
| `turn_off` | Turn on | Turn off | Turn on |
| `dark_on_bright_off` | Turn on | Turn off | Do nothing |

The vacancy OFF is the same in every mode: when the Area becomes `clear`, the ALL group turns the lights off.

!!! note
    Decided behaviour for `unknown`: `ignore` and `turn_off` switch on when occupied; `require_dark` and `dark_on_bright_off` do not switch on automatically. A sensor outage alone never sends a command. `unknown` is never treated as dark or bright.

    `dark_on_bright_off` and `require_dark` turn on only with a known `dark` reading. `turn_off` turns on when occupied unless the Area is `bright`. A missing brightness source is an incomplete configuration, reported by a repair.

### 💡 Automatically Turning Off Lights

When an area becomes `clear` **and its absence is measured**, all lights are turned off, regardless of secondary state.
Disable **Light Control** to override.

!!! note "A lost sensor is not an empty room"
    If every measuring presence source of an Area (motion, occupancy, trackers, BLE sensors read by the monitor) is `unavailable` or `unknown`, the Area still turns `clear` when its clear timeout ends, but the presence sensor shows `unknown` and **no light is switched off and no manual override ends**. Presence Hold, Wasp in a Box and the BLE monitor do not count as measurement just because they exist; an **active** one is still a statement of presence. When a source measures absence again, the held-back off is carried out once, unless the Area was occupied meanwhile. A reload forgets a held-back off. An Area with no measuring source at all (for example only a Presence Hold) keeps its behaviour.

## 🚀 How it Works

Light groups are tied to area states:

- **States:** Each group activates only when the area is in selected states (primary or secondary).
- **Control timing:** Decide if groups react on **occupancy**, **secondary state changes**, or both (recommended).

**Example:**
- `Sleep Lights` set to **occupancy only**: will turn on when you enter a bedroom at night, but not if `sleep` state activates while already inside.
- `Accent Lights` set to **state only**: will turn on whenever the `extended` state is activated, even if already inside.

## 🔗 Shared Lamps

You decide which lamps a light group contains. The same physical lamp may be used in several light groups and in several Areas; saving never refuses that, and nothing is reassigned or removed automatically.

### Meta-Area hierarchy (optional)

If you enable **Hierarchical Meta-Area light control** in the global settings (off by default), Meta-Areas (Global, Floor, Interior/Exterior) can claim physical lamps for states you configure and win against normal Areas, for ON and for OFF. Manual ON/OFF still wins, and without the setting nothing below changes. See [Meta-Areas](../concepts/meta-areas.md).

### First come, first served

The Area whose automatic **on** is executed first has priority for that physical lamp. It keeps it while its own automation needs the lamp. Other Areas that also need it wait in the order of their requests.

| While another Area has priority | |
| --- | --- |
| Automatic on | The shared lamp is left alone; the group's other lamps are switched. |
| Automatic off | The shared lamp is left alone; the group's other lamps are switched off. |
| Your own switching | Always works. |

Automatic commands only switch on or off. Light groups send no brightness, colour or scene, so there are no settings to arbitrate or to apply when the priority changes.

### When an Area needs a lamp

There are three situations for an Area and a shared lamp:

- **Only configured:** a light group lists the lamp but never asked for it. This gives no claim and never keeps the lamp on, also when the Area's presence is unknown.
- **Priority:** the Area's automatic on was executed first.
- **Waiting:** another Area's automatic on was also decided while the first one has priority. It takes over when the priority ends.

A need starts only with an automatic on (also when the lamp is already on); a failed call gives none, and an on whose reason is gone by the time it would run is dropped. Presence alone is no need: an "only when dark" group in a room that is already bright never asked for light.

| The need ends | The need stays |
| --- | --- |
| The Area is clear | Presence is unknown |
| The activation no longer matches, or a blocking state is active | Brightness is unknown |
| An off because it is bright (modes that switch off when bright) | The room is merely not dark any more, also because of its own light |
| The light automation or the group's activation is switched off | You operated the group manually and the Area is still occupied |
| The Area or group is removed (a reload registers the need again without a call) | |

When the priority Area's need ends, the next waiting Area takes over. Nothing is sent at that moment and no earlier command is replayed; the lamp simply stays on. When no need is left, the off command of the last group switches it off. An off that runs while another group has just decided to switch on waits for that call; if it fails or is dropped, the off is made up if it is still wanted. If the last need ends without any off waiting for it, the lamp stays as it is.

### An off that has to wait

When an Area wants a shared lamp off but another need keeps it on, the Area remembers that lamp. It is switched off later, once, when the last need ends, also when it ends without an off command (light automation switched off, group disabled, Area removed or reloaded, lamp no longer listed). Right before the call the state is judged again. Nothing is switched when:

- the waiting Area is occupied again or its state no longer calls for off, its automation is off, or it has a manual override;
- another need exists or has just been decided;
- somebody else switched the lamp on or off in the meantime. Dimming, colour and colour temperature changes, and an on for a lamp that is already on, do not count;
- the waiting group was removed, disabled or unloaded. A configuration reload keeps the waiting off: it is judged again afterwards and no earlier call is repeated. It does not survive a Home Assistant restart.

While Adaptive Areas is being set up or reloaded, the check waits until that is finished, so a reloaded Area can ask for the lamp again first. While the waiting Area's presence is unknown, the off stays pending. A failed off is not retried.

An off that is decided while an on is still on its way (for example you leave before a slow lamp answered) is made up after that answer. If the on fails, nothing is left to do.

### When an on fails

A failed on gives no priority. A waiting Area then switches the lamp on itself, without new motion. Each Area tries once; a permanently broken lamp causes no repeated calls. An answer to an outdated command (for example you left and came back meanwhile) changes nothing for the newer one.

### Renaming a group

Changing the entity ID of a light group keeps its priority, its waiting place, its waiting off and its manual override. A disabled group entity loses them; another Area may then switch the lamp.

### Several groups of one Area

They share one place in the order: the Area keeps its priority while any of its groups needs the lamp, and a needed lamp is not switched off by another group of the same Area. As the controlling group the first needing one in the order overhead, sleep, accent, task is recorded.

### Manual operation

**Switching on or off by hand takes precedence. Dimming alone, and changes of colour or colour temperature, are not a manual intervention.**

Your own switching is never blocked. A manual override starts when your action switches a light group of an occupied Area between on and off (dashboard, button at the device, a service for the entity or the Area), and lasts until that Area is clear or a blocking state applies. While it lasts, no other group switches the lamps of that group on or off. A call that changes only brightness or colour of a lit lamp starts no override and ends no priority or waiting off; a call with a brightness for a lamp that is off switches it on and therefore counts. Switching one lamp of a group whose other lamps stay on does not reliably start an override: other Areas still respect the priority, but the priority Area's own next activity can switch the lamp again. Commands of Adaptive Areas from any Area are never treated as manual. Other automations and scripts that switch on or off are.

### Unknown presence

Unknown presence is not absence: it keeps a claim the Area already has, and it never creates one. An Area whose presence stays unknown keeps its claim until its presence returns, its light automation is switched off, or it is reloaded. Without a claim it does not stop another Area from switching the lamp off.

### Removing is not reloading

Removing something in the configuration ends the claim that belonged to it, although the integration reloads as a whole. This applies to a deleted Area (also a deleted Home Assistant area), a removed light group or lamp, a lamp added to the excluded entities, a group activation set to disabled and a switched-off light group feature.

When such a change removes the last claim on a lamp **that the automation switched on**, the lamp is switched off, once, after the remaining Areas have been set up again. It stays on when another Area or group needs it or has just decided to switch it on, when you hold a manual override on it, or when anybody switched or changed it since the automation switched it on. A lamp that was already on when the automation asked for it counts as yours.

The **Light Control** switch is not a removal: switching it off leaves lamps as they are (a waiting off is still made up as described above). Disabling the whole integration or restarting Home Assistant switches nothing off, and after a restart it is no longer known which lamps the automation had switched on.

### Start and reload

The priority is not stored. After a start or reload it begins again, and the former order cannot be known: needs are ordered by Area ID, later requests join at the end.

**A configuration reload switches nothing by itself** (saving an Area, registry changes, reloading the integration; see [Manual Override](#-manual-override-and-ungrouped-lamps)). Waiting offs are kept and judged again.

At a Home Assistant start there is nothing to carry over: a clear Area switches a lit shared lamp off unless another Area claims it in the same start. If an occupied Area can only decide later (its sensors are not available yet), the lamp goes off first and is switched on again by that Area's own decision, if its conditions then call for light.

### Groups with unknown members

Unavailable lamps and groups are saved like any other. Where the members of a group are known (`entity_id` or `group_entities`, a loaded Home Assistant light group or the stored members of a UI light group helper) they are used also while the group is unavailable. A single lamp that is unavailable or missing is no unknown group.

The automatic control, shared lamps, exclusions and the Meta-Area hierarchy use the same resolution as the dashboard (see the [table](#-switching-light-groups-in-the-dashboard)). Members that change while running are read at the next decision.

#### deCONZ groups and Hue groups of the older bridge API

These two never tell their lamps. So that existing setups keep working, they are **switched automatically as before**, unless their gateway gives a concrete occasion to leave them alone. The gateway is the config entry of the integration; two deCONZ entries are two gateways.

| Occasion on the same gateway | Effect on the group |
| --- | --- |
| The Area excludes a lamp of that gateway | not switched automatically |
| A lamp or group of the Area is held by a manual override | not switched while the override lasts |
| A Meta Area claims a lamp of that gateway for the opposite action | not switched while the claim lasts |

The number of light groups plays no role. A lamp whose config entry cannot be told (for example a YAML light) counts as one of the gateway. The same conditions apply to the claims of a Meta Area on such a group. An action that is left out is not repeated later; the next decision of the Area starts afresh, so a lamp can stay on after such an omission.

> **This is a compromise, not a guarantee.** Two such groups of one gateway may share lamps that Adaptive Areas cannot see: one Area can then switch off a lamp another Area still needs. An override or exclusion in one Area does not protect its lamps from a group of another Area. If that matters, list the single lamps instead of the group.

If the group has no config entry, the rule for other unknown groups below applies.

#### Other groups with unknown or incomplete members

Any other group that is recognised as one but does not tell all its members (for example a ZHA group with a missing member) is **not switched automatically** whenever that could get around a rule: the Area excludes a light, the Meta-Area hierarchy is enabled, or any Area has another light group entry. Its known members are switched one by one, and all other groups keep working. Where such a group is all that any light group contains and nothing is excluded, it is switched as before.

The decision trace tells these cases apart: switched with unknown lamps, left out because of an exclusion, a manual override, a Meta claim or a gateway that cannot be determined.

A group that nothing marks as one (for example MQTT or Zigbee2MQTT without the `group` option) cannot be told apart from a lamp: it is switched as configured, and sharing a lamp through it is not detected.

### What a save still refuses

- A newly added light entity that does not exist in Home Assistant (neither a state nor an entity registry entry). Stored entries are not checked again.
- A change that newly lets a group member switch a lamp listed in the Area's excluded entities (panel and Area creation). Stored cases do not block other changes.

### Excluded lamps

A group with a known excluded member is not controlled automatically as a whole; this includes members declared in `group_entities`, also when they were added while running. A group whose members are unknown is not treated as containing an excluded lamp when saving; for the automatic control see [groups with unknown members](#groups-with-unknown-members).

## ✋ Manual Override and Ungrouped Lamps

- **Only group lamps are controlled automatically.** A lamp that is in no light group is never switched by Adaptive Areas, even when brightness limits are set. To keep automatic control for such a lamp, add it to an individual light group of the Area.
- **A manual change overrides the automation.** An override is an external intervention in the automatic control. It is not proof of a human action: a physical switch or another automation can set it too.
- **Commands of Adaptive Areas never set an override**, including the group's own commands, their forwarding to members, the automatic all-off at clear, initialisation, a lamp that comes back after an outage, and a change that only reports the same state.
- **Only switching on or off counts.** A change from outside (switch, other automation, unknown origin) that switches the group between on and off sets the override while the Area is occupied. Dimming, colour and colour temperature changes do not. An external ON is not read as a wish to switch off.
- **CLEAR ends the override**, as before. Brightness and blocker rules are unchanged. Brightness changes, presence activity and the extended state keep it.
- **An override survives a configuration reload, not a Home Assistant restart.** While the integration is reloaded (for example after saving an Area or assigning a device), a valid override is handed to the new groups in memory. It is not restored when the Area is clear by then or a blocking state is active, and it ends as usual afterwards. If the group got further lamps, only the former lamps stay held; the new ones are controlled normally. After a Home Assistant restart, or when the integration is disabled and enabled later, there is no override.
- **A reload switches nothing by itself.** A reloaded group continues from its last decision: it acts only when the Area changed meanwhile (for example it was left) or when your configuration change alters its activation or blocking state. A changed brightness mode or a newly added lamp takes effect with the next presence activity or state change. A manually lit lamp therefore stays on, also in a clear Area.
- **The initial decision waits for its inputs.** After a setup or reload each group decides once, but only when its native group is available (after Home Assistant has started), the light control switch exists, presence is known and, if the decision needs it, the brightness is known. Until then nothing is switched and the trace shows `initial_pending` with the missing input. A failed call is not repeated.
- **The extended state continues across a reload.** An occupation that a reload only interrupts keeps its start, so a group activated by the extended state keeps its lamps. After an unload, a disabled integration or a Home Assistant restart nothing is known about the gap, and the occupation starts anew.
- **How own commands are recognised.** By their Home Assistant context, and for late device reports by expectation: Home Assistant keeps a call's context on an entity for 5 seconds, so a slow device reports with a new one. Such a report (without user and without parent context) is own when it is the first change of the lamp after the command, in the commanded direction, and nobody else called the lamp in between. There is no time limit. Limits: a button at the device pressed in the same direction before the device answered cannot be told apart and counts as the answer; a change at the device within those 5 seconds still carries the command's context and counts as own; a lamp whose report is derived from another entity (for example some template lights) may still be seen as a change from outside.
- **The decision trace shows where an override came from.** Its start is recorded with the change (`manual_on` or `manual_off`) and the origin class, which says only what Home Assistant's Context proves: a call under a user account (frontend, app, API or voice assistant), a derived context (for example an automation, script or scene), or not attributable (device report, physical switch, another integration, an automation with a time or sun trigger, or a device answer after the 5-second window). The panel's light diagnosis shows each group with its state, automatic control, manual override and last decision, so an override of the ALL group is not shown as one of the accent group. Its end is recorded with the cause (area clear or blocking state). Skipped light decisions show their reason, for example `manual_override`, `no_transition` or `already_on`.

## 🧠 Usage Examples

### 🛋️ TV ambiance with accent lights

- **Group:** Accent Lights
- **State:** `accented`
- **Trigger Mode:** `state` (media player, for exmaple)
- **Why:** Soft lighting during movie nights or relaxing evenings.

### 💤 Nighttime routine in bedrooms

- **Group:** Sleep Lights
- **State:** `sleep`
- **Trigger Mode:** `occupancy`
- **Why:** Turn on softer lights when entering the room at night.

## 🎚️ Brightness and Color Temperature

Adaptive Areas **does not control brightness or color temperature**.
Use integrations like:

- [Adaptive Lighting](https://github.com/basnijholt/adaptive-lighting/)
- [Circadian Lighting](https://github.com/claytonjn/hass-circadian_lighting)

These handle brightness/temperature better and are fully compatible with Adaptive Areas.
