# 🌬️ Fan Groups

Fan Groups work similarly to a simplified version of the [Generic Thermostat](https://www.home-assistant.io/integrations/generic_thermostat/). This feature groups all fans within an area—whether you have one or many—and allows you to monitor an [aggregate sensor](aggregation.md) of a selected `device_class` such as `temperature` 🌡️, `humidity` 💧, or `co2` 🫁.

The fans will automatically turn `on` 🔛 when the tracked sensor’s value rises above a configured `setpoint`, and turn `off` 🔘 when it falls below.

## ⚙️ Configuration Options

| Option                 | Type    | Default   | Description                                                                 |
|------------------------|--------|-----------|-----------------------------------------------------------------------------|
| Required state         | string | `extended` | Area must be in this state for fans to activate.                            |
| Tracked device class   | string | `temperature` | Aggregate device class to monitor (e.g., `temperature`, `humidity`, `co2`). Its aggregate is created automatically while Fan groups and Aggregation are enabled, also when the type is not selected. |
| Setpoint               | number | `0`       | Value threshold at which fans turn on/off.                                   |

When the area becomes clear, Fan Control turns the group off regardless of the tracked value.

!!! note "A lost sensor is not an empty room"
    The fans are only turned off at clear when the absence was measured. If every presence sensor of the Area is `unavailable` or `unknown`, the clear timeout alone does not switch the fans off. They keep running, also for a long time if the sensors stay lost; there is no time limit. When a sensor reports absence again and the Area was not occupied in between, the held-back switch-off is carried out once. Nothing is remembered over a reload. An Area without any presence sensor (only Presence Hold, or none) behaves as before. The decision trace shows `presence_unknown` while it waits and `absence_confirmed` when it is made up.

!!! note "Nothing is switched while Home Assistant starts"
    Until Home Assistant has started, Fan Control sends no command. Changes during the start are not replayed; the next change of the Area or of the tracked value decides.

## 🌿 Indoor Areas with Area Climate

In an indoor Area with [environment monitoring](environment-monitoring.md) enabled, Required state, Tracked device class and Setpoint are not used. Fan Control turns the group on while the assessment requests ventilation or circulation and turns it off when no request is left. Fan Control itself does not look at presence there.

## 🛠️ Example Use Cases

* Turning fans on when it’s too hot 🔥
* Activating bathroom exhaust fans when humidity is too high 💦
* Turning on ventilation fans if CO2 levels become elevated 🏭
