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

## Hierarchical light control (optional)

By default Meta-Areas only aggregate; they make no automatic light decisions. The global setting **Hierarchical Meta-Area light control** is **off by default** and independent of "Global entities". When you switch it on, Meta-Areas can coordinate the automatic light commands of their child Areas:

* Priority: **Global**, then **Floor**, then **Interior/Exterior**, then the normal **Area**. The higher level wins, for ON and for OFF. A higher OFF can therefore switch off a lamp in an occupied Area, and a higher ON can keep a lamp on in a vacant one.
* A Meta-Area claims a lamp only for the states you configure in its light group settings ("Switch on in these states" / "Switch off in these states": extended, sleep, accented, dark, bright). Presence alone never creates a claim, and a Meta-Area never switches lamps off because nobody is present. A Meta-Area without configured states does nothing.
* Conflicts are decided **per physical lamp**, not per group. Nested groups, including ZHA and MQTT groups that declare `group_entities`, are resolved to their lamps. A group with unknown members is not claimed or switched by a Meta-Area, and normal Areas leave it alone too where it could bypass a rule; deCONZ and older Hue groups are the exception and follow a conditional rule (see [groups with unknown members](../features/light-groups.md#groups-with-unknown-members)).
* **Manual ON/OFF stays first**: a lamp you switched by hand is not touched by a Meta claim and is not switched straight back. Dimming and colour changes do not count as manual.
* Equal Meta levels are decided deterministically by the Area id; equal normal Areas keep "first come, first served".
* When a claim ends (state gone, reload, Meta-Area removed or the switch turned off) the lower Areas decide again from their **current** state; nothing stored is replayed.

The decision trace of the Meta-Area (group "hierarchy") shows claims, suppressed wishes, released claims and whether a call was sent. A sent call is not a confirmed physical change.

## Presence and clear times

A Meta-Area's presence follows its member Areas: it is `on` as soon as one member is `on`. Each member keeps its own clear timeout. The Meta-Area adds its own clear time on top, which starts when the last occupied member becomes clear.

| Setting | Unit | Default | Meaning |
| --- | --- | --- | --- |
| `clear_timeout` | minutes | **0** for a Meta-Area (1 for a regular Area) | How long the Meta-Area stays `on` after its members are clear. |
| `extended_time` | minutes | 5 | The Meta-Area counts as `extended` once it has been occupied this long. |
| `extended_timeout` | minutes | 10 | While `extended`, this time applies **instead of** `clear_timeout`. |

* **Short use:** the Meta-Area becomes `off` after the member's own clear timeout plus the Meta-Area's `clear_timeout`. With the default of 0 it follows the member at once. Example: a member waits 1 minute and the Meta-Area has `clear_timeout` 0, so the Meta-Area turns `off` about one minute after the last motion.
* **Long use:** after `extended_time` the Meta-Area is `extended`. When it then frees up, `extended_timeout` (10 minutes by default) replaces `clear_timeout`, in addition to the member's own timeout. This is why a Meta-Area that was occupied for a long time stays `on` longer than one that was used briefly, even with `clear_timeout` 0.
* **Running deadline:** a reload carries the remaining time over; it does not start again. A member that becomes active again makes the Meta-Area `on` at once and the time starts anew when it clears. A source that turns `unavailable`, repeated `off` reports and a changed membership do not move a running deadline.

### `on`, `off` and `unknown`

* `on`: at least one member is `on`, or the Meta-Area is still inside its clear time.
* `off`: every loaded member is `off` and the clear time is over.
* `unknown`: a member has no presence source that can tell (no source configured, or every source `unavailable` or `unknown`), and no member is `on`. The Meta-Area never guesses `off` for such a member. It also is `unknown` while it has no members.

A Meta-Area with one occupied member is `on` whatever the other members report.

When the integration is unloaded or reloaded, every Meta-Area presence entity stops its clear and extended timers and any pending evaluation, including one started by the removal of its children. Nothing of an unloaded Area runs later or affects the next setup.


## Lost members

A Meta Area takes the published presence of its member Areas. It is occupied while a member is occupied, also if another member is lost. It counts as free only when no member is present and none is lost: a member that reports `off` does not outvote a member that is `unknown` or `unavailable`. While a member is lost, light and switch groups do not read the clear timeout of the Meta Area as a departure. A member Area that never had a presence sensor (only Presence Hold, or none) is not lost and counts as before.
