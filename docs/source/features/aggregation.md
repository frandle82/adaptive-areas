# 🧮 Aggregation

The **Aggregation** feature combines the sensors of an Area into one entity per sensor type: one temperature, one CO₂ value, one "any window open" state, and so on.

Entities are created with the template:

```
(binary_)sensor.adaptive_areas_aggregates_{area}_aggregate_{device_class}
```

An aggregate is created only when the Area has enough matching source sensors: the configured minimum for selected types, one for types another feature needs (see below). Without a matching source nothing is created.

## 🗂️ Offered sensor types

The selection is limited to a fixed catalog, grouped by function. It is configured in the Adaptive Areas panel (Area editor → section **Room sensors**, called "Aggregated sensors" before 1.7.0-rc.14); legacy single-Area entries use the options flow, which offers the same types.

| Category | Type (device class) | Combined as | Selected by default |
|---|---|---|---|
| Room climate | Temperature (`temperature`) | average | yes |
| | Humidity (`humidity`) | average | yes |
| | Brightness (`illuminance`) | average | yes |
| Air quality | Carbon dioxide (`carbon_dioxide`) | highest value | yes |
| | Carbon monoxide (`carbon_monoxide`) | highest value | yes |
| | Fine particles PM2.5 (`pm25`) | highest value | yes |
| | Coarse particles PM10 (`pm10`) | highest value | yes |
| | VOC concentration (`volatile_organic_compounds`) | highest value | yes |
| | VOC share (`volatile_organic_compounds_parts`) | highest value | yes |
| Presence and room state | Motion, Occupancy, Presence, Windows, Doors | on when any source is on | yes |
| | Other openings (`opening`) | on when any source is on | no |
| Safety | Smoke, Gas, Water leak (`moisture`), Carbon monoxide alarm (`carbon_monoxide`) | on when any source is on | yes |
| | Safety (`safety`) | on when any source is on | no |
| Energy | Power (`power`) | sum | no |
| | Energy consumption (`energy`) | sum (keeps counting across meter resets) | no |

Power and energy are off by default: a device measured by two meters (for example a main meter and its sub meters, or a smart plug behind a sub meter) would be counted twice, and Adaptive Areas cannot detect that. The panel repeats this warning in the energy group. Select power or energy only when every device in the Area is measured by exactly one meter.

Other device classes (for example `current`, `pressure`, `ozone`, `connectivity`, `tamper`) are no longer offered. See [Upgrade](#upgrade-from-170-rc11-and-earlier).

## 🔗 Types other features need

Some features read aggregates. While such a feature and the Aggregation feature are enabled, the aggregates it needs are created even when they are not selected. The panel shows them as checked and locked, with the feature that needs them:

- **Wasp in a Box:** its wasp types (default motion and occupancy) and the box types `door` and `garage_door`.
- **Fan groups:** the tracked device class (default `temperature`).
- **Illuminance threshold:** `illuminance`.

A needed type outside the catalog (for example `garage_door`) is created as well; the panel lists it under the groups ("Also created because other features need them").

Such an aggregate needs only **one** suitable source, also when it is selected as well; the configured minimum applies to types that are only selected. The stored selection is not changed by this. The panel applies these rules to the settings being edited: enabling or disabling Wasp in a Box or fan control, changing the wasp types, the tracked fan class, the illuminance threshold or the minimum updates the section before you save. The rules themselves are sent by the backend, so the panel and the created aggregates follow the same rules. Switching the feature off removes the requirement: if the aggregate does not reach the configured minimum on its own, it is not created at the next setup and Home Assistant removes its entity (automations using it lose it).

The panel shows the result per type, for example "Suitable sources: 1 · minimum 2 – not created yet." for a selected type, "Needed by Wasp in a box. Suitable sources: 1 · minimum 1." for a required one, and "No suitable source – nothing is created." when the Area has none.

## ⚙️ Configuration options

| Option | Type | Default | Description |
|---|---|---|---|
| **Aggregating sensors** | Selection | see table above | Types to aggregate, in five collapsible groups with the number of selected types per group. The panel shows per type the aggregation method, how many suitable sources the Area has and the effective minimum. The counts come from the same source discovery the aggregates use, for the saved Area scope (included and excluded entities), and the section says so; after included or excluded entities are changed it notes that the counts follow after saving. A Meta Area counts the aggregates of its member Areas. An Area that is not loaded shows the count as unknown, a new Area after it is saved. **Restore default selection** selects the defaults again; types that are no longer offered are kept. |
| **Minimum number of entities** | Integer | `2` | Minimum number of matching sources for a selected aggregate. Set to `1` to aggregate a single sensor. Aggregates another feature needs always use one. |
| **Illuminance threshold** | Integer | `0` (disabled) | Creates an informational [threshold](https://www.home-assistant.io/integrations/threshold/) sensor of device class `light` on the illuminance aggregate. Area brightness (`dark`/`bright`) and light control do not read it; they use the numeric Area illuminance sensor and the Light Lux limits (see [Area states](../concepts/area-states.md#secondary-states)). |
| **Threshold sensor hysteresis** | Integer | `0` | [Hysteresis](https://www.home-assistant.io/integrations/threshold/#hysteresis) of the threshold sensor, in percent of the threshold. |

## 📊 How values are combined

- **Average** (room climate) and **highest value** (air pollutants) use Home Assistant's sensor group. A single poor air reading is never averaged away.
- **Sum** for power; energy uses its own monotonic total in **kWh** (sources in Wh, MWh, J and other energy units are converted). Home Assistant shows it in another energy unit if one is chosen for the entity.
- **Binary sensors** are `on` when any source is `on` (logical OR).
- **Units:** convertible units (for example °C and °F) are converted to the aggregate's unit. A source with an incompatible unit is left out of the calculation and Home Assistant logs a warning. Sources without a unit are not aggregated.
- **Unknown and unavailable** sources are skipped. If no source has a valid value, the aggregate has no value; nothing is estimated.
- **Sources** are the entities whose effective Home Assistant Area (own area before device area) is this area, plus explicitly included entities, minus excluded ones. New, removed or renamed sensors are picked up at runtime.
- An Area never aggregates its own aggregates or its own presence results (Area state, BLE tracker monitor, Wasp in a Box sensor). The generated illuminance threshold can be a source of a `light` aggregate.

Every aggregate exposes `source_count`, `available_count` and `unavailable_count`. Numeric aggregates also expose `minimum`, `maximum`, `spread` (`maximum - minimum`), `source_units` and `source_device_class`; minimum, maximum and spread use the same converted, valid values as the aggregate. NaN and infinite readings are left out. Sources are not discarded as outliers. An aggregate without any source is unavailable.

Aggregates that another feature needs and that get their first source at runtime are created and used by Wasp in a Box and fan control without a reload.

## 🧭 Meta Areas

A Meta Area (interior, exterior, global, floors) aggregates the aggregates of its regular member Areas, never their raw sensors, with the same method. Every regular Area is counted once per Meta Area, so values are not counted twice. Example: the CO₂ aggregate of a floor is the highest CO₂ aggregate of its rooms.

## ⬆️ Upgrade from 1.7.0-rc.11 and earlier

- Areas keep every aggregate they had. The update writes the former default selection into each Area that relied on it (config entry version 2.12). Unique IDs and entity IDs are unchanged.
- Types that are no longer offered stay active and appear in the panel under **No longer offered**. You can remove them; once removed and saved they cannot be added again. Home Assistant then removes the aggregate entity, and automations or dashboards that use it stop working.
- **Behaviour change:** the air pollutant aggregates (CO₂, CO, PM2.5, PM10, VOC) now report the highest source value instead of the average. Automations with fixed limits react earlier, and fan control that tracks one of these classes switches on the highest room value; long-term statistics show a step at the update.
- Aggregates another feature needs (Wasp in a Box, fan control, illuminance threshold) are now created from one suitable source, also when the minimum is higher. Such an Area can get an aggregate entity it did not have before.
- New Areas use the reduced default selection; power and energy are off unless selected.

### Energy aggregates with Wh sources

From 1.6.9 to 1.7.0-rc.11 an energy aggregate whose sources report Wh showed its kWh total labelled as Wh (1000 times too small). After the update the value is correct. Home Assistant keeps the former unit (Wh) as display unit, so dashboards and statistics keep their unit. The long-term statistics and the Energy dashboard show one consumption step at the update, of the size of the former error; earlier values stay too small and are not corrected automatically. If the step matters, correct it under Developer tools → Statistics (adjust sum) for the hour of the update. Energy aggregates with kWh sources are not affected.

### Downgrade

Make a full Home Assistant backup before the update; restoring it is the only complete way back.

- A downgrade to 1.7.0-rc.11 keeps working with the stored selections: Home Assistant runs the older migration, which only sets the entry back to version 2.11. The air pollutant aggregates return to the average, and aggregates that exist only because of the one-source rule disappear (their entities are removed by Home Assistant).
- After an update again, an Area that was created or saved without touching the aggregate selection receives the former default selection (up to 22 sensor and 20 binary sensor types), because the migration treats it like an Area from before the update.
- 1.6.18 cannot read the GlobalEntry of 1.7.0; downgrading below 1.7.0 needs the backup.

## 🔌 Energy sources that start late or change

The energy total keeps the last reading of every source it counted, together with the entity registry ID of that source (an optional key; older files simply lack it).

- **A source that is not readable at start** (its integration loads later, or it is `unavailable`) keeps its stored reading, however long it stays away. When it reports again, the difference is counted once. Nothing expires.
- **A new source** only sets its current reading as baseline; earlier consumption is never added.
- **A renamed entity** keeps its reading: the registry ID stays the same when the entity ID changes. This also works if the rename happened while Adaptive Areas was not running.
- **An entity ID that another entity now uses** (different registry ID) does not inherit the old reading: the new source starts from its current reading, the counted total stays, and the aggregate's `source_identity_changes` attribute counts it.
- **A removed source** (registry entry deleted, moved to another Area, disabled or excluded) is forgotten; the counted total stays. If it is added again it starts as a new source.
- **Limits:** the registry ID does not change when the physical meter behind an entity is swapped; a meter reset is the only protection then. Readings stored before this version have no registry ID and stay with their entity ID; an entity ID that was already reused before the update cannot be told apart. Entities without a registry entry (some template sensors) are identified by their entity ID only.

## 💡 Example use cases

- **Climate:** use `sensor.adaptive_areas_aggregates_{area}_aggregate_temperature` for heating automations or to compare rooms.
- **Ventilation:** trigger a fan when `sensor.adaptive_areas_aggregates_{area}_aggregate_carbon_dioxide` exceeds a limit; the highest room value counts.
- **Safety:** notify when `binary_sensor.adaptive_areas_aggregates_{area}_aggregate_smoke` turns on.
- **Energy (opt-in):** track `sensor.adaptive_areas_aggregates_{area}_aggregate_power` when each device is measured by exactly one meter.
