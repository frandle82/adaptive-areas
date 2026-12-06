# Actions

Adaptive Areas registers three actions for the [Cleaning Tracker](../features/environment-monitoring.md). They are available as soon as the integration is loaded and appear in **Developer tools > Actions** under `adaptive_areas`.

Each action takes a list of Area IDs. An Area ID is the ID of the Home Assistant area, for example `kitchen`. A single ID may be given as text instead of a list.

All requested Areas are checked before anything is changed. If one Area is unknown, has no Cleaning Tracker, or its Adaptive Areas entry is not loaded, the action fails with an error that names the Areas and **none** of the Areas is changed.

## `adaptive_areas.mark_cleaned`

Marks Areas as cleaned. The Cleaning Score of each Area becomes 0 % and the current time is stored as `last_cleaned`.

| Field | Required | Description |
|---|---|---|
| `area_id` | Yes | One or more Area IDs. |

```yaml
action: adaptive_areas.mark_cleaned
data:
  area_id:
    - kitchen
    - bathroom
```

## `adaptive_areas.reset`

Completely resets the Cleaning Tracker of the Areas. The accumulated presence is cleared, `last_cleaned` is cleared and the stored tracker state of the Area is removed. Use it when you want a tracker to start from nothing, not after a normal cleaning (use `mark_cleaned` for that).

| Field | Required | Description |
|---|---|---|
| `area_id` | Yes | One or more Area IDs. |

```yaml
action: adaptive_areas.reset
data:
  area_id: living_room
```

## `adaptive_areas.set_score`

Sets the Cleaning Score of the Areas to a value and recalculates the accumulated presence behind it, so normal accumulation continues from that value. `last_cleaned` is not changed.

| Field | Required | Description |
|---|---|---|
| `area_id` | Yes | One or more Area IDs. |
| `score` | Yes | Cleaning Score in percent, from 0 to 100 (decimals allowed). Values outside this range are rejected. |

```yaml
action: adaptive_areas.set_score
data:
  area_id:
    - kitchen
  score: 25
```

## Using the actions in an automation

```yaml
automation:
  - alias: "Kitchen cleaned by the cleaning button"
    triggers:
      - trigger: state
        entity_id: input_button.kitchen_cleaned
    actions:
      - action: adaptive_areas.mark_cleaned
        data:
          area_id: kitchen
```
