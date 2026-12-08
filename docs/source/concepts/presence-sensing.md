# 📍 Presence Sensing

Adaptive Areas works by detecting presence within an area and triggering state changes or automations accordingly. It does this by monitoring presence-related events from specific Home Assistant entity types and interpreting their states to determine whether an area is occupied or clear.

## 🛰️ Supported Presence Sources

Adaptive Areas currently supports presence sensing from the following Home Assistant platforms:

- `binary_sensor` with a suitable device class (`motion`, `occupancy`, `presence`)
- `device_tracker` assigned to or explicitly included in the Area
- `media_player` while it is **playing** (an activity indicator, not proof of presence)
- `remote` only when it is explicitly included in the Area

Automatic discovery does not depend on "Include entities for analysis". That setting is an optional extension only.

This may seem like a limited list, but it's intentional. Adaptive Areas relies on clear and predictable `states` and `device_class` values to automatically detect which entities can be used for presence sensing — with no manual configuration required in most cases.

### Presence logic examples:

- If a `media_player` is **playing** in an area → the area is considered **occupied**.
- If a `binary_sensor` for motion or presence is **on** → the area is **occupied**.
- If a discovered `device_tracker` is **home** → the area is **occupied**.

## 🧠 Default Presence States

The following entity states are used by default to infer presence:

- `on`
- `playing`
- `home` for discovered `device_tracker` sources

States are interpreted per entity domain: binary sensors react to `on` (and
configured open device classes), media players react to `playing` only, and
remotes react to `on` only when explicitly included. A media player that is
`on` but idle is **not** presence (behaviour change, see below). Device trackers use `home` after source discovery and also
support the optional Area-specific states described below.

## 📡 Default `binary_sensor` Device Classes

Adaptive Areas automatically uses the following `device_class` values for `binary_sensor` entities:

- `motion`
- `occupancy`
- `presence`

These cover most sensors used for room occupancy detection.

You can also **extend this list** in the UI if you use other sensors that make sense for your setup — for example, using a `door` sensor on a frequently used door like your garage entry.

## ✅ Presence Control vs. Room Presence

Presence control entities are a separate confirmation gate. When configured,
at least one control entity must be active before normal room sources such as a
motion sensor can mark the area occupied. A control entity never marks the room
occupied on its own.

A `device_tracker` that has already been discovered as a presence source for an
Area is active when its state is `home`. The entity's Area assignment, its
device's Area assignment, or an explicit include establishes the room context;
the state does not have to identify the Area a second time.

Room-specific tracker states remain supported as an extension: an exact Area
ID or an Area name resolved through Home Assistant's Area Registry is also
active. `not_home`, `work`, and `school` are inactive. No friendly name, device
name, Bluetooth name, or person name is used for matching.

Presence control entities remain a separate confirmation mechanism. A tracker
used only as a presence control opens the gate while `home`, but does not create
presence by itself.

### Gate semantics and status (dashboard)

- A **closed gate does not confirm occupancy**. Raw sources may be active while the Area stays not occupied.
- The dashboard shows `occupied` only when the Area is confirmed occupied. It shows `clear` (frei) when at least one source is evaluable and nothing confirms occupancy, which is also true for a closed gate. It shows `unknown` (unbekannt) only when no source is evaluable (`unknown` or `unavailable`).
- The native diagnostics (`presence.evaluation`) list the raw signal, the gate state, the confirmed state, the dashboard state and a reason code (`confirmed_occupied`, `raw_signal_not_confirmed`, `evaluable_source_inactive`, `no_evaluable_source`) without entity IDs.

---

## State of the presence sensor

| State | Meaning |
| --- | --- |
| `on` | Presence is detected, including a running clear timeout and Presence Hold. |
| `off` | Absence is detected: at least one presence source has a usable state and none keeps the Area occupied. |
| `unknown` | Nothing can tell: no presence source, every source `unavailable` or `unknown`, or a Meta Area without members. |

Presence Hold, Wasp in a Box and the BLE monitor can make an Area `on`, but being off they do not prove absence: they report off also while nothing is measured. For the BLE monitor, the sensors it reads count.

A Meta Area is `on` while it is occupied, `off` only when every loaded member is `off`, and `unknown` otherwise.

Automations that trigger or check for `off` do not act on `unknown`. If an Area should also count as vacant while its sensors are unreachable, add `unknown` to the trigger or condition. The built-in light, fan and climate control is not affected by this distinction.

## ⚠️ Known Limitations

Some Home Assistant entities — such as `switch` or general-purpose `sensor` — don’t reliably convey presence information by default. However, you can easily work around this using Home Assistant’s flexible templating tools.

### 💡 Tips for Custom Presence Detection

You can create custom presence logic using these tools:

- **[Template Binary Sensors](https://www.home-assistant.io/integrations/template/)**
  Use them to turn power or status sensors into binary `on`/`off` presence indicators.

- **[Switch as X](https://www.home-assistant.io/integrations/switch_as_x/)**
  Useful for converting smart plugs into presence sensors by modeling them as something else.

### ✅ Example Use Cases:

- Detect TV usage by monitoring power draw with a smart plug, then create a template binary sensor to represent presence.
- Use a door contact sensor (`device_class: door`) to indicate occupancy when a specific door opens.
- Combine with external solutions like [Bermuda](https://github.com/agittins/bermuda), [ESPresence](https://espresense.com/) and [Room Assistant](https://github.com/mKeRix/room-assistant) to use Bluetooth-based room tracking.

---

With the right combination of sensors and logic, Adaptive Areas can reliably detect presence in every corner of your home — even in edge cases!
