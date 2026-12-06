# Quality Scale implementation plan

Each phase is independently reviewable and ships as its own pull request against `main`.
Before any functional change: Graphify freshness check, `affected`/`explain` on the touched
symbols, source verification and a named regression test (see `CLAUDE.md`). No release,
version change or stored-data migration without a proven need.

| Phase | Scope | Rules | State |
|---|---|---|---|
| A | Audit, rule matrix, baseline coverage | all | first pass done (this PR) |
| B1 | Register actions in `async_setup`, `CONFIG_SCHEMA`; adjust unload | `action-setup` | done (#26) |
| B2 | `runtime_data` decision. Architecture review first (GlobalEntry lifecycle); implement only if safe | `runtime-data` | review done (#27); step 1 (typed accessors) done (#31); step 2 (test helpers) done (#32); step 3 (backend switch, rollback, order, options flow) merged (#43); step 4 (typing of the platform and entry-point signatures with `AdaptiveAreasConfigEntry`) in its own PR, no behaviour change |
| B3 | Verify has-entity-name, unique IDs, event-subscription cleanup with guard tests | `has-entity-name`, `entity-unique-id`, `entity-event-setup` | planned |
| C1 | Config flow tests to 100 % | `config-flow-test-coverage` | done (#28) |
| C2 | `PARALLEL_UPDATES` per platform | `parallel-updates` | done (#29) |
| C3 | Coverage above 95 %: base/adaptive.py, binary_sensor, media_player_control, diagnostics, helpers/sources, switch | `test-coverage` | done (combined 96.09 %, this PR) |
| C4 | Unload/reload/availability review and tests | `config-entry-unloading`, `entity-unavailable` | planned |
| C5 | Exception translations | `action-exceptions`, `exception-translations` | planned |
| D | Diagnostics, repairs, icon translations, entity metadata, user documentation | gold rules | planned |
| E | mypy without `ignore_errors`: measure first, then module by module | `strict-typing` | started: the package entry points, `runtime_data` and the eight platforms are enforced (`tox -e typing`, CI job `Type checks (mypy)`); 113 errors remain in 21 other modules |

Open follow-ups from the Bronze verification (F4 to F10) are listed in VERIFICATION.md. None is started.

Out of scope: artificial devices, discovery, authentication, a web session, or a reconfigure flow
that duplicates the options flow and dashboard (decide in phase D).
