# ⚙️ Configuration

Adaptive Areas configuration is divided into four main sections, plus additional configuration options for enabled features.

Each section allows you to fine-tune how areas behave, how presence is detected, and how states are managed.

## 🧭 Using the panel

The panel has three main views.

- **Overview:** one tile of equal size per Area, grouped by floor, with occupancy, one secondary state, brightness, the state of the active functions (lights, climate, switch groups) and up to three measurements (more are announced as "+n readings"). Readings other than brightness are shown to administrators only. Tapping a tile opens the room details; a Meta Area opens through its name.
- **Room details** (no settings; reached from the overview): three sub tabs. **Information** shows states, all measurements and sensor groups and one card per function; **Show details** opens triggers, conditions, the configured reaction and the link to the configuration. **Control** offers the automation switches, [light groups](../features/light-groups.md), [switch groups](../features/switch-groups.md) and [manual climate control](../features/climate-control.md#-manual-control-and-override) that exist and that you may switch. **Decisions** is a compact log of the recent decision trace, newest first.
- **Configuration** (administrators): the editors, grouped into General, Presence & states, Devices & automations and Sensors & evaluation. Nothing is saved until you press Save; a hint shows unsaved changes.

A function row keeps these things apart, because they are not the same:

| Term | Meaning |
|------|---------|
| Configured | The function is switched on in the configuration. |
| Runtime status | Whether its automation is switched on now. Shown only for light and climate; other functions show "Unknown". |
| Trigger | What starts the function (for example presence or a brightness change). |
| Condition | What must hold for the action. A condition the panel cannot evaluate shows "Unknown". |
| Decision | The last traced decision (from the Decision Trace, newest 20 per Area, kept in memory only). |
| Action executed | A service call was sent. It does not prove that the device reacted. |
| Action suppressed | The decision chose not to act; the reason is shown. |
| Unknown / unavailable | Data is missing. It is never replaced by a default. |

The browser's back and forward buttons do not switch views.

## 🏠 Basic Area Options

These options control the general behavior of the area.

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| **Area type** | `string` | `interior` | Defines the area type. Options: `interior`, `exterior`. Used for meta-area calculations. |
| **Include entities** | `list<entity>` | `[]` | Force-add entities to the area, even if Home Assistant places them elsewhere. Entities without a registry entry (for example template sensors without `unique_id`) are accepted when they exist in Home Assistant. An explicitly included `binary_sensor` counts as a presence source regardless of its device class. Exclude entities still take precedence. |
| **Exclude entities** | `list<entity>` | `[]` | Force-remove entities from the area. Useful if you want them in Home Assistant but excluded from Adaptive Areas calculations. |
| **Presence control entities** | `list<entity>` | `[]` | Optional confirmation gate. Room sources are evaluated only while a control is `home` or `on`; controls never occupy a room by themselves. Smartphone trackers belong here. |
| **Automatic reload on registry updates** | `bool` | `true` | Automatically reloads the area if a new device or entity is added/removed. |
| **Ignore diagnostic/config entities** | `bool` | `true` | Prevents Adaptive Areas from using diagnostic/config sensors (e.g., CPU temperature) that could skew aggregates. |

**Which entities belong to an area?** An entity's own Home Assistant area wins over its device's
area; without one it inherits the device's area; without both it belongs to no area. So an entity
is never counted in two areas. Explicit selections (include entities, light and switch groups,
notification devices, selected sensors) may use entities of other areas and do not change their
Home Assistant area. Changes in Home Assistant are applied by an automatic reload; with
**Automatic reload on registry updates** switched off, groups keep their members until the next
reload.

## 🚶 Presence Tracking Options

These options define how presence is detected and maintained within an area.

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| **Platforms** | `list<string>` | `media_player`, `binary_sensor` | Platforms used for room presence sensing. Options: `media_player`, `binary_sensor`, `device_tracker`, `remote`. A tracker already discovered for an Area is active at `home`; Area-ID and Area-name states are also supported. |
| **Presence sensor device classes** | `list<string>` | `motion`, `occupancy`, `presence` | Device classes of binary sensors considered as presence sensors. Supports all binary sensor classes. |
| **Keep-only entities** | `list<entity>` | `[]` | Entities that will only be considered if the area is already occupied (triggered by another sensor). |
| **Clear timeout** | `int (minutes)` | `1` | Time to wait before clearing the area after no presence is detected. |

## 🧠 Advanced Area State Tracking

Area states go beyond basic presence (`occupied`/`clear`) and allow secondary states such as `dark`, `sleep`, or `extended`.

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| **Area illuminance sensor** | `entity` | – | Numeric illuminance sensor (lux). Used with the Light Lux limits to determine whether the area is `dark` or `bright`. Binary sensors are not accepted. Without it, the global lux sensor is used. |
| **Accented state entity** | `entity` | – | Sets the area to `accented` when this entity is `on`. |
| **Sleep state entity** | `entity` | – | Sets the area to `sleep` when this entity is `on`. |
| **Extended state time required** | `int (minutes)` | `5` | Time after which the area enters the `extended` state if still occupied. |
| **Clear timeout (sleep)** | `int (minutes)` | `1` | Timeout before clearing the area when in `sleep` state. |
| **Clear timeout (extended)** | `int (minutes)` | `1` | Timeout before clearing the area when in `extended` state. |

## ✨ Feature Selection

This section provides checkboxes in the UI for enabling or disabling specific Adaptive Areas features.

!!! info
    📖 See the [Features](../features/index.md) page for the full list of available features.

## 🔧 Feature-Specific Configuration

Once features are enabled, each comes with its own configuration options.

In the Adaptive Areas panel (**Configuration**, choose the Area in the fields grouped by floor), the features are selected under **General**. All sections are on one page, one below the other: **General**, **Presence** and one collapsible section per enabled function (**Light control** covers brightness limits and light groups). Every newly enabled feature appears at once. On wide screens the side menu jumps to a section; **Save** and **Cancel** apply to the whole Area. A newly enabled feature shows its default values. Disabling a feature keeps its settings, and enabling it again restores them. Meta Areas offer only the features that Meta Areas support. [Switch groups](../features/switch-groups.md) are edited here as well, in their own section; Meta Areas do not offer them. The panel is the only place for these settings: the Adaptive Areas entry has no **Configure** dialog.

!!! info
    📘 Refer to the corresponding feature documentation under [Features](../features/index.md) for detailed setup instructions.

✅ That’s it! You now have a flexible configuration system where you can start simple and layer in advanced states and features as needed.
