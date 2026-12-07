# 🌍 Meta-Areas

**Meta-Areas** are smart, virtual areas that group multiple regular areas together based on their type or location. You create and manage them in the Adaptive Areas panel; they are never created automatically.

They are perfect for creating higher-level automations that span entire sections of your home — like controlling all lights on a floor, or monitoring the overall air quality inside your house.

## 🏗️ Types of Meta-Areas

Adaptive Areas supports the following types of meta-areas:

| Meta-Area       | Description |
|-----------------|-------------|
| `Interior`      | Groups all interior areas in your home |
| `Exterior`      | Groups all exterior areas (e.g. garden, patio, garage) |
| `Global`        | A top-level meta-area that includes *all* other areas |
| `$FloorName`    | Groups all areas in a given floor |

## ➕ Adding, changing and removing

Open the panel menu **More actions** and choose **Add meta area**. Only types and floors with at least one configured Area are offered, together with their members. A new meta-area starts with every feature switched off, so adding it controls nothing. Then configure it like any Area in **Configuration**.

* **Members** cannot be chosen by hand. A floor meta-area takes the Areas assigned to that floor in Home Assistant, `Interior` and `Exterior` take the Areas of that type, `Global` takes all of them. Change the floor or the Area type to change the members.
* **Names** are fixed (`Global`, `Interior`, `Exterior`) or follow the floor's name.
* **No members left:** a meta-area needs at least one member when you add it, but it can lose all of them later. The meta-area and its settings are kept, and its presence is `unknown` at once, whatever it was before, also after a reload or restart. No clear timeout runs without members, and it switches no lights. When members return, presence is derived from their current state. Delete the meta-area if you no longer need it.
* **Deleting** removes the meta-area's entities; automations that use them stop working. Member Areas are unchanged. Adding it again creates the same entities, with default settings.
* A floor whose ID equals the ID of a Home Assistant Area (for example both named "Cellar") is not offered.

Adding, saving or deleting a meta-area sends no light command by itself. With **Light Groups** enabled, a meta-area gets one group of all member lamps; switching that group by hand acts like switching those lamps by hand.

## ⚙️ Features Compatible with Meta-Areas

Many Adaptive Areas features are fully compatible with meta-areas, allowing you to apply automations across broader zones of your home:

* **[Light Groups](../features/light-groups.md)**
  Control lighting for an entire floor or your whole house.

* **[Cover Groups](../features/cover-groups.md)**
  Manage all blinds or shades in grouped areas together.

* **[Climate Control](../features/climate-control.md)**
  Control your HVAC based on state of entire floor or house.

* **[Media Player Groups](../features/media-player-groups.md)**
  Control speakers or TVs across entire sections of your home.

* **[Aggregation](../features/aggregation.md)**
  Collect sensor data (temperature, humidity, CO₂, etc.) across multiple areas and view them in a single, useful aggregate.

* **[Health Sensors](../features/health-sensor.md)**
  Monitor gas, smoke, leak, and other safety-related issues across an entire floor, interior/exterior, or globally.

---

Meta-Areas are powerful when used as part of a layered automation approach — where individual areas handle local actions, and meta-areas coordinate behaviors across your entire smart home.

A Meta-Area's dark and bright state follows its child Areas. It is dark when any child Area is dark. It is bright only when every child Area is bright. A child with unknown brightness, or a child without a state, never makes the Meta-Area bright.

The existing Meta-Area presence entity also publishes child summaries. These include child, occupied, clear, dark, sleeping, extended, and accented Area counts. Cleaning-enabled children are summarized through due, soon-due, and overdue counts and Area lists plus a deterministic most-due result. Global, Interior, Exterior, and floor Meta-Areas all use their existing child hierarchy; no summary entity is added.

When the integration is unloaded or reloaded, every Meta-Area presence entity stops its clear and extended timers and any pending evaluation, including one started by the removal of its children. Nothing of an unloaded Area runs later or affects the next setup.
