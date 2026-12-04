# Lifecycle and test traps

Source of truth: `docs/ARCHITECTURE.md` ("Area identity and lifecycle") and `docs/TESTING.md`.

- GlobalEntry setup order: validate stored configuration, build Areas, assign slugs, set up
  platforms, assign registry areas, remove orphaned Area devices last (only after success).
- A failed platform unload is reported as failed and keeps the runtime.
- Meta Area sources are refreshed when entities register (`refresh_meta_area_sources`, called from
  `AdaptiveEntity.async_internal_added_to_hass`). Do not rely on the `AREA_LOADED` event for
  correctness, and keep the `super()` call in that hook.
- Do not coalesce work with `loop.call_soon` where tests must wait for it;
  `async_block_till_done` does not see it.
- A presence entity owns its pending evaluation and clear timer and cancels both on removal.
- Platform setups are shielded by Home Assistant. A test must not gate one on an event that may
  never be set (this has hung CI).
- Meta Area reloads are debounced; tests use `async_settle_meta_area_reloads` (`tests/helpers.py`).
- Own light commands are recognised by Context. `tests/mocks.py::MockLight` writes its state inside
  the call and cannot show Context loss; use a push-style light for origin tests.
