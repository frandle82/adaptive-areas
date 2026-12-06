# Quality Scale implementation plan

Each phase is independently reviewable and ships as its own pull request against `main`.
Before any functional change: Graphify freshness check, `affected`/`explain` on the touched
symbols, source verification and a named regression test (see `CLAUDE.md`). No release,
version change or stored-data migration without a proven need.

| Phase | Scope | Rules | State |
|---|---|---|---|
| A | Audit, rule matrix, baseline coverage | all | first pass done (this PR) |
| B1 | Register actions in `async_setup`, `CONFIG_SCHEMA`; adjust unload | `action-setup` | planned |
| B2 | `runtime_data` decision. Architecture review first (GlobalEntry lifecycle); implement only if safe | `runtime-data` | review done (#27); step 1 (typed accessors) in this PR; steps 2-4 open |
| B3 | Verify has-entity-name, unique IDs, event-subscription cleanup with guard tests | `has-entity-name`, `entity-unique-id`, `entity-event-setup` | planned |
| C1 | Config flow tests to 100 % | `config-flow-test-coverage` | planned |
| C2 | `PARALLEL_UPDATES` per platform | `parallel-updates` | planned |
| C3 | Coverage above 95 %: base/adaptive.py, binary_sensor, media_player_control, diagnostics, helpers/sources, switch | `test-coverage` | planned |
| C4 | Unload/reload/availability review and tests | `config-entry-unloading`, `entity-unavailable` | planned |
| C5 | Exception translations | `action-exceptions`, `exception-translations` | planned |
| D | Diagnostics, repairs, icon translations, entity metadata, user documentation | gold rules | planned |
| E | mypy without `ignore_errors`: measure first, then module by module | `strict-typing` | planned |

Out of scope: artificial devices, discovery, authentication, a web session, or a reconfigure flow
that duplicates the options flow and dashboard (decide in phase D).
