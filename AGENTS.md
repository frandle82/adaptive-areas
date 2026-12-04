# Adaptive Areas agent instructions

This is the shared baseline for Codex, Claude Code, Gemini, and human contributors.

## Safety and collaboration

- Before changing files, run `git status --short --branch` and inspect relevant diffs.
- Before an implementation, verify worktree, branch and `HEAD` against the active development branch (`git worktree list`). On any deviation, stop and ask.
- Preserve work created by other people or agents. Never reset, clean, rebase, force-push, overwrite, or delete it without explicit approval.
- Restrict a change to its assigned task. Do not add unrelated refactors, dependencies, options, or application features.
- Do not commit, push, tag, release, open a pull request, create a branch, or modify `AGENTS.override.md` without explicit approval.
- Never put credentials, tokens, headers, personal data, or Home Assistant configuration in tracked files, logs, diagnostics, or documentation.
- Before inspecting GitHub Actions runs or commits with `gh`, verify the repository with `gh repo view --json nameWithOwner`. It must print `frandle82/adaptive-areas`.
- Concurrent work uses separate Git branches and worktrees. One agent owns a file at a time; coordinate before editing a shared file.

## Project rules

- `custom_components/adaptive_areas/` and `tests/` are the source of truth. The stable integration domain is `adaptive_areas`.
- Follow Home Assistant conventions: asynchronous I/O, cleanup of listeners and timers, translations for user-facing text, and safe handling of `unknown` and `unavailable` states.
- Entities use `_attr_has_entity_name = True` and `translation_key`. Do not hard-code user-facing strings in English or German.
- Preserve config entries, entity/unique IDs, and stored schemas. A storage change needs an explicit migration and regression tests.
- Keep Magic Areas attribution and the MIT licence intact.
- Use English for code and repository documentation unless the existing target uses another language; communicate with Andreas in German.
- Keep each change to one topic per commit. Do not mix unrelated refactors with functional changes.
- Informational modules (for example the Cleaning Tracker) must never control devices.
- The Decision Trace is privacy-preserving: it must not contain personal or sensitive data.
- Use Home Assistant standards: Config Flow and Options Flow for settings, `entity_id` instead of `device_id`, and native mechanisms (Repairs, Diagnostics, System Health).

## Domain rules

Check which of these functional areas a change touches. Behaviour is documented in `docs/source/concepts/` and `docs/source/features/`.

- **Presence:** Per-area presence from several sources (motion, media players, device trackers, BLE beacons). Smart timeouts reset on new motion without abrupt switch-offs. Presence Hold forces presence manually. Wasp in a Box keeps lights on while someone is in the room, using door or garage sensors. BLE text sensors (ESPresense, Bermuda, Room Assistant) are converted into presence sensors.
- **Secondary states:** `dark`/`bright`, `sleep`, `extended`, `accented`.
- **Meta areas:** Areas are `interior` or `exterior` and belong to floors. Virtual meta areas (interior, exterior, global, floors) aggregate presence and states; logic and secondary states are inherited or calculated.
- **Smart control:** Light groups by purpose (overhead, task, accent, sleep); climate presets mapped from area states; automatically created fan groups driven by aggregates (temperature, humidity, CO₂); area-aware media player; sensor aggregates by `device_class` and unit; health sensors for gas, smoke, moisture, problem and safety.
- **Optional modules:** Area Climate is disabled by default. Missing dimensions stay `unknown` and are not estimated; outdoor areas provide only reduced reference values. The Cleaning Tracker reports only.
- **Diagnostics:** Native diagnostics, Repairs, System Health and the Decision Trace.
- **Unknown stays unknown:** Missing sensor data is never guessed or replaced with defaults. Unknown brightness is never read as dark or bright; per-mode behaviour is decided in `docs/DECISIONS.md`.

## Light ownership (product rule)

- Every device and entity belongs to exactly one Area. A physical light may be a controllable
  group member of one Area only. Cross-Area control of a shared light is not a supported case.
- Three layers stay apart and must never be treated as identical:
  1. Home Assistant area: the registry area of an entity or device (informational).
  2. `include_entities`: scope of an Area. Being in scope is not group membership.
  3. Automatic light group membership: `overhead_lights`, `sleep_lights`, `accent_lights`,
     `task_lights`. A `light.group` entity is resolved to its physical members.
- Ownership is checked on physical light entity ids, never on group entity ids. Implemented
  as a pure check in `helpers/light_ownership.py` (`find_ownership_conflicts`).
- An invalid multi-ownership must not produce competing automatic control and must give a
  diagnosis. Configuration is never changed silently and never reassigned automatically.
- Configuration errors are rejected when saved; later registry or membership changes are
  runtime deviations and are reported, not repaired automatically.
- Tests with a shared light are negative or safety tests and must be marked as such.

## Commits, tests and documentation

- Commits follow Conventional Commits (`type(scope): description`) and are validated by `scripts/validate_commit.py` in CI. Write commit messages in English. Stage the files first and commit with `scripts/commit "type(scope): description"`. Do not use raw `git commit` for this repository. Details: `CONTRIBUTING.md`.
- A pre-release or release requires a changelog entry in `CHANGELOG.md` and follows `CONTRIBUTING.md` ("Releases"). Without an explicit order, nothing is released.
- New or changed domain logic (presence, states, meta areas, control) needs tests, especially for edge cases: timeouts, several sensor sources, doors and Wasp in a Box, missing data.
- Run `pre-commit` (see `.pre-commit-config.yaml`) and the tox environments before a commit. Tests live in `tests/`.
- Document new or changed features in `docs/source/` (concepts, features, how-to). Keep `CHANGELOG.md` and the README feature list consistent.
- Translations: new user-facing text is a translation key in `custom_components/adaptive_areas/translations/en.json`. Keep the other language files in sync where practical.

## Workflow

1. Read the affected code, tests, and the project documents in `docs/` before implementation. Repository documents are the project context; optional local tooling outside the repository is not required.
2. For new features, architectural changes, or ambiguous work, clarify scope, non-goals, edge cases, migration impact, and verification before editing.
3. Reuse established project patterns and make the smallest complete change. Add or update tests for behavior changes.
4. Run the relevant checks from `docs/TESTING.md`; report executed and skipped checks truthfully.
5. Review the final diff for accidental changes, security/privacy exposure, backward compatibility, and documentation accuracy.
6. After substantial changes, update `docs/CURRENT_STATE.md` and `docs/HANDOVER.md`. Record accepted architectural decisions in `docs/DECISIONS.md`.

## Graphify workflow

- When the general Graphify tool is available, use it before functional code changes: verify the
  graph against `HEAD` and the working tree, update stale code incrementally, and inspect affected
  dependencies and tests before editing.
- After each logical code patch, update the graph incrementally and compare its affected paths with
  the diff before selecting tests. Verify every conclusion in source; stale analysis is never
  reported as current.
- A fresh clone and contributors without Graphify remain supported. In that case, perform the same
  dependency and test analysis directly from the source and state that Graphify was unavailable.

## Shared documentation

- `docs/PROJECT_CONTEXT.md` — scope, stack, and repository map.
- `docs/ARCHITECTURE.md` — verified data flow and boundaries.
- `docs/CURRENT_STATE.md` — verified current implementation state and known gaps.
- `docs/ROADMAP.md` — only approved/planned work; do not invent roadmap items.
- `docs/DECISIONS.md` — decision index and source links.
- `docs/HANDOVER.md` — concise next-agent handover.
- `docs/TESTING.md` — commands and test-selection guidance.
- `docs/specifications/dashboard.md` — binding dashboard navigation, design standard and behaviour.
