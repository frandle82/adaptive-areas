# Presence, light control and secondary states

User-facing behaviour: `docs/source/concepts/` and `docs/source/features/`. Binding decisions:
`docs/DECISIONS.md`. Check both before changing behaviour; this file only points to the code.

## Presence

- Entity and state: `binary_sensor/presence.py`; Wasp in a Box: `binary_sensor/wasp_in_a_box.py`;
  BLE monitors: `binary_sensor/ble_tracker.py`; Presence Hold: `switch/presence_hold.py`.
- Selectable presence domains: `binary_sensor`, `device_tracker`, `media_player`, `remote`.
- `binary_sensor` sources are discovered automatically only for motion, occupancy and presence;
  `media_player` counts only while `playing`; `remote` is never discovered automatically.

## Secondary states

`AreaStates` in `const.py`: occupied/clear, extended, dark/bright, sleep, accented. Meta Areas
derive them from their children.

## Brightness

- One source and one classification: `helpers/brightness.py` (DARK, BRIGHT, UNKNOWN).
- Source priority: Area illuminance sensor, then the global sensor, else UNKNOWN. A failed
  configured sensor does not fall back. No default Lux limits exist.
- UNKNOWN is never read as DARK or BRIGHT. Per-mode behaviour and the Meta Area rule:
  `docs/DECISIONS.md` ("Phase 7").
- The public `light` threshold entity (`threshold.py`) is informational and not an input.

## Light control

- Decision: `helpers/light_transition.py`; execution: `light.py`; own-command recognition:
  `helpers/light_origin.py`; ownership: `helpers/light_ownership.py` and
  `helpers/light_ownership_runtime.py`.
- Ownership rules: `AGENTS.md` ("Light ownership").
- The ALL group switches off only. Ungrouped lamps are not switched automatically.
- A manual override means an external change. It is never restored after a restart or reload.
- A device report later than Home Assistant's context window counts as external (known limit).

## Climate

`switch/climate_control.py` with `helpers/climate_profile.py`; decisions in `docs/DECISIONS.md`
("Climate profiles").
