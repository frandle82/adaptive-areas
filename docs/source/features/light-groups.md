# 💡 Light Groups

The **Light Groups** feature in Adaptive Areas helps you organize and automate your lights intelligently and contextually—starting with automatic [light group](https://www.home-assistant.io/integrations/light.group/) creation and adding state-aware behavior for smarter automation.

## ✅ Basic Functionality

At its simplest, this feature automatically creates a Home Assistant light group for each area using all `light` entities assigned to it.

!!! warning
    No group will be created if there are no `light` entities in the area.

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

When an area becomes `clear`, **all lights are turned off**, regardless of secondary state.
Disable **Light Control** to override.

## 🚀 How it Works

Light groups are tied to area states:

- **States:** Each group activates only when the area is in selected states (primary or secondary).
- **Control timing:** Decide if groups react on **occupancy**, **secondary state changes**, or both (recommended).

**Example:**
- `Sleep Lights` set to **occupancy only**: will turn on when you enter a bedroom at night, but not if `sleep` state activates while already inside.
- `Accent Lights` set to **state only**: will turn on whenever the `extended` state is activated, even if already inside.

## 🔒 One Lamp, One Group

A physical lamp may belong to one individual light group (overhead, sleep, accent, task) of one Area, so two Areas never control it automatically. Home Assistant light groups are resolved to their lamps, nested groups included.

### What can be saved

The check compares the state before and after the save, in the panel, the options flow and when an Area is created.

| Change | Result |
| --- | --- |
| Settings that add no lamp (presence, climate, names, other features) | saved, also in an Area with an old conflict |
| Removing lamps or groups | saved |
| Moving a lamp to another group of the same Area in one save | saved, also for a lamp with an old conflict |
| A further group or a further Area for a lamp that is already used | refused |
| A lamp Home Assistant does not know | refused |
| A registered lamp without any state (for example disabled) | refused until it has a state |
| A group that would switch an excluded lamp | refused in the panel and when an Area is created; the options flow does not check this, but the group is not controlled |

A refused save shows the error on the changed field and names the lamp, the group and the Area that already hold it.

**Moving a lamp to another Area** takes two saves: remove it from the first Area, then add it to the second. A save changes one Area only.

### Existing conflicts

A conflict stored earlier, or created outside Adaptive Areas, is never changed automatically. The affected groups are not switched automatically as long as it exists. Repair it by removing the shared lamp from all but one Area, one save at a time.

### Unavailable groups

An unavailable group does not list its lamps in its state. Adaptive Areas then uses what the group still declares:

- **Known members:** Home Assistant light groups (UI and YAML) while loaded, UI light group helpers also when unloaded, Adaptive Areas groups and loaded Hue rooms or zones. Saves are judged as if the group were available.
- **Unknown members:** for example a YAML group or Hue room that is not loaded. Other settings can still be saved and lamps removed, but no lamp can be added that the group could contain. A Hue room can only contain lamps of its own bridge, so other lamps stay addable; any other such group could contain every lamp. The log names the group.

### Limits

ZHA, Zigbee2MQTT, other MQTT and deCONZ groups never report their lamps. Adaptive Areas treats each of them as a single lamp and cannot detect an overlap. Do not configure such a group in one Area and one of its lamps in another.

## ✋ Manual Override and Ungrouped Lamps

- **Only group lamps are controlled automatically.** A lamp that is in no light group is never switched by Adaptive Areas, even when brightness limits are set. To keep automatic control for such a lamp, add it to an individual light group of the Area.
- **A manual change overrides the automation.** An override is an external intervention in the automatic control. It is not proof of a human action: a physical switch or another automation can set it too.
- **Commands of Adaptive Areas never set an override**, including the group's own commands, their forwarding to members, the automatic all-off at clear, initialisation, a lamp that comes back after an outage, and a change that only reports the same state.
- **A change from outside** (switch, other automation, unknown origin) sets the override while the Area is occupied. An external ON is not read as a wish to switch off.
- **CLEAR ends the override**, as before. Brightness and blocker rules are unchanged. Brightness changes, presence activity and the extended state keep it.
- **An override lasts for the current setup only.** It is never restored: a Home Assistant restart and every reload of the integration (for example after saving an Area or assigning a device) start without it. After a reload the regular initial decision applies to the current state, so a lamp that was switched off by hand in a dark, occupied room can be switched on again. This is intended.
- **The initial decision waits for its inputs.** After a setup or reload each group decides once from the current state, but only when its native group is available (after Home Assistant has started), the light control switch exists, presence is known and, if the decision needs it, the brightness is known. Until then nothing is switched and the trace shows `initial_pending` with the missing input. Nothing decided earlier is replayed, and a failed call is not repeated.
- **Own commands are recognised by their Home Assistant context only.** Home Assistant keeps a call's context on an entity for 5 seconds. A device that reports its new state later (slow cloud or polled integrations, long transitions) reports it with a new context. Neither Home Assistant nor Adaptive Areas can then attribute it, so it counts as a change from outside and sets the override.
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
