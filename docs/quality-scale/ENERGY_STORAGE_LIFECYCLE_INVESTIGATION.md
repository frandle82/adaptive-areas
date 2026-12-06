# Energy storage lifecycle investigation

Status: investigation only. No product code changed. Characterization tests:
`tests/test_energy_storage_lifecycle.py`.

## Facts

| Question | Finding |
| --- | --- |
| Who creates the data? | `AreaEnergyAggregateSensor` (`sensor/base.py`) writes `energy_aggregate.<area_id>`; the Cleaning Tracker (`helpers/room_usage.py`) writes `adaptive_areas.cleaning_tracker.<area_id>`. |
| Store key | Keyed by Area id only. The energy key has no domain prefix. No config entry id is part of either key. |
| Data | Energy: `{"total": float, "sources": {entity_id: {"last_value_kwh": float}}}`. It is the only persistence of the monotonic `TOTAL` kWh sensor. |
| Load | Energy: `async_added_to_hass`. |
| Save | Energy: `async_delay_save(..., 1)` on add and on changes. |
| Cleanup hooks | `async_will_remove_from_hass` only releases listeners. `async_remove_entry` only removes Repair issues. Only the `reset` action deletes a store, and only the Cleaning Tracker one. |
| Reload | Both stores stay and are read again (test `test_reload_keeps_both_stores`). |
| Final removal | Both stores stay behind as orphans (test `test_entry_removal_currently_leaves_both_stores`). |
| Meta Areas / GlobalEntry | Meta areas sum the member aggregates and have no own store. A GlobalEntry holds the same Area ids as the legacy entries it replaces. |
| Historical data | Long-term statistics live in the recorder and are not touched by the stores. |

## Risks of a naive deletion in `async_remove_entry`

1. **Migration.** `migration.py` removes legacy source entries with
   `hass.config_entries.async_remove` while the new GlobalEntry already uses the same Area
   ids. Deleting by Area id would destroy data that is still needed. Existing test
   `tests/test_migration_store_e2e.py` guards the preserved state.
2. **Statistics jump.** Without the store the total restarts as the sum of the current
   source values. If the entity is re-added, the energy dashboard can see a negative jump.
3. **Foreign data.** The energy key has no domain prefix. A file `energy_aggregate.<id>`
   cannot be attributed to this integration with certainty.
4. **Other removal paths.** Deleting an Area in the panel changes the entry options and does
   not call `async_remove_entry`, so a hook there would not cover it either.

## Decision

No fix PR. The cause is clear (no cleanup hook), but a safe fix needs a product decision on
data retention, so it is not low-risk.

## Recommendation if cleanup is wanted

- Delete only on final removal, never on reload and never during the migration.
- Take the Area ids from the removed entry. Inside `async_remove_entry` the entry is already
  gone from `async_entries(DOMAIN)` (Home Assistant deletes it first), so skip every Area id
  that another remaining entry still configures.
- Delete only keys of this integration's own shape and only if the stored data has the
  expected structure. Leave unattributable files alone.
- Tell the user in the removal documentation (done in `how-to/installation.md`) and decide
  separately whether the panel's Area deletion should clean up.
- Replace the characterization tests with tests for the chosen behaviour, including the
  migration case.
