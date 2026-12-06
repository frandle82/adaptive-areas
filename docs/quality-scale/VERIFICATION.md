# Quality Scale verification log

Evidence for claims in ASSESSMENT.md. Update after each phase.

## Baseline (phase A)

- Git commit: `ba3a355` (1.7.0-rc.19), worktree `adaptive-areas-quality`.
- Home Assistant: 2026.10.4 (stable test harness `pytest-homeassistant-custom-component` 0.13.375), Python 3.14.4.
- Command: `coverage run --branch --source=custom_components/adaptive_areas -m pytest -q tests`, then `coverage report`.
- Result: 1583 passed, 1 warning (SyntaxWarning in tests/test_light_coordination_regression.py:223), 80 s.
- Coverage (statements plus branches): 92 % total (10009 statements, 610 missed, 3474 branches, 336 partial).
- Lowest modules: `switch/media_player_control.py` 57 %, `binary_sensor/__init__.py` 80 %, `threshold.py` 81 %, `config_flow.py` 82 %, `helpers/sources.py` 82 %, `switch/base.py` 83 %, `media_player/area_aware_media_player.py` 83 %, `diagnostics.py` 85 %, `helpers/room_usage.py` 86 %, `base/adaptive.py` 88 %.
- CI on main (rc.19 push): Validate and Lint pass. In the test workflow only the beta job (`ha-beta`) fails, at dependency resolution (`ResolutionImpossible`, homeassistant 2026.12.0b7 against harness 0.13.375; known, see docs/TESTING.md). No beta compatibility is claimed. The stable job result was not inspected separately in this phase.
- Graphify snapshot: `scripts/graphify_snapshot.py --check` reports a match with 208 source files.

## Verified rules

PASS: `appropriate-polling`, `unique-config-entry`, `integration-owner`. Not applicable rules and their reasons are in ASSESSMENT.md.

## Open risks

See ASSESSMENT.md, "Main technical risks".
