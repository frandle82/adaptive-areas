# 🌡️ Climate Control

**Climate Control** applies a **climate profile** to one climate entity when the presence state of an Area changes. Adaptive Areas only decides which profile applies and sends it through Home Assistant's own climate actions. The temperature regulation stays entirely with the device and its integration.

The climate entity is required while Climate Control is enabled: a save without it is refused (Area editor). Disabling Climate Control keeps its settings; enabling it again shows and restores them.

## ⚙️ General settings

| Option | Type | Default | Description |
|---|---|---|---|
| **Climate entity** | `entity_id` | none | The thermostat, air conditioner or heat pump to control. |
| **Occupied delay** | minutes | `10` | Minimum continuous occupancy before the occupied profile applies. |

## 🧩 Climate profiles

Each of the four states **clear**, **occupied**, **extended** and **sleep** has its own profile with one control type:

| Control type | Behaviour |
|---|---|
| **Not configured** | The state has no profile. While someone is present, the next state applies. |
| **No change** | Deliberately sends nothing and ends the selection: no lower state applies. |
| **Device preset** | Sets one preset the device offers (`climate.set_preset_mode`). |
| **Individual settings** | Sends the values you set; every value left unchanged is not touched. |

Individual settings, each shown only when the device offers it:

| Setting | Home Assistant action |
|---|---|
| Operating mode (`off`, `heat`, `cool`, `heat_cool`, `auto`, `dry`, `fan_only`) | `climate.set_hvac_mode` (`climate.turn_off` for `off` on devices without an `off` mode) |
| Target temperature, or lower and upper limit | `climate.set_temperature` |
| Fan | `climate.set_fan_mode` |
| Target humidity | `climate.set_humidity` |
| Vertical and horizontal airflow | `climate.set_swing_mode`, `climate.set_swing_horizontal_mode` |

Notes:

- With `off`, no temperature, fan or airflow command is sent; the stored values are kept.
- `heat`, `cool`, `dry` and `fan_only` use the single target temperature, `heat_cool` the range if one is set. With `auto` or without a mode, set either one temperature or a range.
- Temperatures use Home Assistant's unit and are stored with it. After a change of the unit system they are converted once when applied.
- A save is refused if a new or changed profile does not fit the device (unsupported setting, outside the limits, wrong step, incomplete or reversed range). While the device is unavailable, only the values themselves can be checked.
- Stored values that the selected device does not offer stay visible and marked; nothing is replaced or removed automatically.

The panel edits all control types.

## 🚀 Which profile applies

1. A **clear** Area uses only the clear profile.
2. While someone is present, the first active state with a profile applies in the order **sleep**, **extended**, **occupied**. The delay applies to the occupied profile only.
3. While the Area has neither `occupied` nor `clear`, nothing is sent.

## 🔁 When commands are sent

- **While Home Assistant starts, no command is sent.** The Area and the thermostat are only observed; events of the start are not replayed. Once Home Assistant has started, the current state is evaluated once, and again after every reload, without waiting for a change (at once when the integration is loaded into a running Home Assistant). A thermostat that already reports the values gets no command.
- A profile is sent when it **starts to apply**. Further state changes that lead to the same action send nothing, also if two states have identical profiles.
- **Turning the automation switch on** evaluates the current state at once, also in a room that stays empty. A thermostat that already reports the values gets no command; unknown presence sends nothing. Turning it off sends nothing.
- A **manual override** (below) stops the automatic commands.
- A change made **at the thermostat itself** is not recognised as manual. It stays only until another action applies or the integration is reloaded and finds that the device differs.
- Settings the device already reports are not sent again. After an operating mode change, all further settings of the profile are sent, also values the device reported before the change.
- If the device is unavailable, nothing is sent and nothing is queued. When it becomes available, the state of the Area at that moment decides. There is no retry loop and no timer. A profile that was already sent is not sent again after a dropout.
- If any part of a profile is unsupported, nothing of it is sent. Once the device reports what was missing, without a state change of the Area (for example a preset list that is loaded after a restart), the profile that applies at that moment is sent. Reports that still lack it change nothing.
- If a command fails, the remaining ones are not sent and earlier ones are not reverted. The result is shown as partly applied; the next different action is a new attempt.
- A newer profile stops an older, unfinished sequence; only the newest one keeps sending. Because the device may not report the older commands yet, the overtaking profile then sends all of its settings without skipping any.

A successfully completed action does not confirm that the physical device has executed it.

**Devices that update their state with a delay:** Adaptive Areas compares with the attributes the entity reports at that moment and does not wait for the device.

- A value that is still reported from before may be skipped, or a value that is already on its way may be sent again.
- If an earlier sequence has already *finished* but the device does not report its mode yet, the next profile can skip that mode.
- On devices with temperature features per operating mode, the check after the mode change may still see the old features and stop the profile as partly applied.
- If a device changes values on its own *after* it has received them (for example a late reset to the defaults of the new mode), they are not sent again.

There is no waiting time and no retry for these cases; the next different action sends again.

The number of commands per application is at most one for a preset, six for individual settings and none for "Not configured" and "No change".

## ✋ Manual control and override

Administrators find **Climate control** under **Room details → Control** of the Control Center (tap a room tile). It shows the reported thermostat values, the automation switch, the planned profile, the override and the last decision. **Apply profile** sends one of the profiles configured for the Area; states with "Not configured" or "No change" are not offered, and a profile the thermostat cannot take is disabled. It works while the automation is off. There is no full thermostat remote control.

A **manual override** starts when

- a profile is applied there, or
- any Home Assistant climate action reaches the thermostat that Adaptive Areas did not send itself: from the dashboard, an automation, a script or a scene, all treated alike.

While it is active no automatic climate command is sent: not for sleep or extended changes, not when the thermostat returns, not after a reload and not when the automation is turned on.

It ends

- when the Area changes between **occupied** and **clear** (a measured absence; `unknown` or `unavailable` never counts, and repeated reports of the same presence do not either), or
- with **End override**.

The automation then judges the current state. Reload and restart keep the override; it is stored with the Climate control switch (attribute `manual_override`). After a restart it applies only if the measured presence is still the one it was made in. A change that happened and was reversed **while Home Assistant was not running** cannot be seen, so the override then stays.

**Failures of a manual command:** refused before sending, or failed without anything carried out, leaves no new override (an earlier one stays). If only a part was sent, or the call timed out, the override stays and no counter command is sent. A successful command is not a confirmation by the device.

**What is not recognised:**

- A change made at the device, in its app or by its own schedule. Home Assistant reports it like any other state report, so it cannot be told apart reliably.
- An action sent while the integration is being reloaded or is not running.
- An automation that reacts to a command of Adaptive Areas with its own climate action counts as manual, too.
- The other way round: an automation or a second thermostat controller that writes to the same entity regularly keeps it in manual override. Select the entity that controller offers, or let only one of the two write.

**Shared thermostat:** a manual command or action holds every Area that uses the thermostat. Each Area ends its own override with its own presence; its automation can then send although another Area is still held. Assign each thermostat to one Area.

## 🔎 Diagnostics

The climate control block in the room details shows the effective profile, its action, the reason (for example "unchanged", "waiting for the occupancy delay", "setting not supported") and the result of the last execution. Failures are written once per cause to the logbook; technical details are in the system log.

## ⚠️ Limits

- One climate entity per Area. Adaptive Areas does **not** prevent the same climate entity from being selected in several Areas or Meta Areas; they would then send competing commands. The Area editor and the runtime status name the other Areas as a hint; nothing is changed or blocked. Assign each climate entity to one Area only.
- Devices that offer different temperature features per operating mode are checked again after the mode change.
- Selecting a temperature does not leave an active device preset; how the two interact depends on the integration.
- The **clear profile** is applied only when the absence is measured, the same rule by which the presence sensor shows `off` and not `unknown`. If all measuring sources of an Area are unavailable, nothing is sent until one returns; a Meta Area needs every member to report absence.
- After a Home Assistant restart an occupancy of the previous run continues for the rest of its clear timeout. If a source was still active at shutdown, no deadline was stored: the full clear timeout starts again when the source is found inactive. A deadline that passed meanwhile ends the occupancy at once. How long a room was already empty before the restart is not known.
- A thermostat that is available but has not yet loaded its preset or mode lists counts as not supporting the profile until it reports them; the refusal is shown and logged once.

## 🔄 Updating and going back

Earlier installation formats are not migrated, and an older release does not load the current entry. See [supported installation](../how-to/supported-installation.md), and create a Home Assistant backup before updating.

!!! tip
    🧠 Climate control works well in **meta-areas** such as *Interior* or *Floor*, whose secondary states (such as `sleep` 🛌) are calculated from child areas. Do not also control the same device from a child Area.

## 🧠 Usage examples

- **Setback while away:** clear → individual settings with a lower target temperature, or an energy-saving preset.
- **Comfort only for longer visits:** leave occupied not configured and set extended.
- **Quiet nights:** sleep → individual settings with a quiet fan mode.
- **Leave the device alone at night:** sleep → "No change".
