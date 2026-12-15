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
- Use Home Assistant standards: the Config Flow creates the one GlobalEntry and the panel configures it (it has no Options Flow; earlier entry formats are not supported or migrated), `entity_id` instead of `device_id`, and native mechanisms (Repairs, Diagnostics, System Health).

## Home Assistant principles

Home Assistant First: native mechanisms win, the Integration Quality Scale has top priority, and
the official developer documentation wins over generic skills or patterns from other custom
integrations. Prefer reliability over feature count and the simplest compliant solution.

- **Native infrastructure only.** Use config entry lifecycle (`async_setup_entry`,
  `async_unload_entry`, `entry.async_on_unload`, `ConfigEntry.runtime_data`), `hass.states`,
  `async_track_state_change_event`, the registries, `hass.services.async_call` and
  `homeassistant.helpers.event`. Do not build parallel event systems, lifecycle managers,
  schedulers, retry or recovery frameworks, state databases or global watchers without a proven need.
- **Event-driven.** Observe only relevant entities with targeted listeners. No polling of states
  Home Assistant already holds, no repeated full evaluations without cause, no duplicate service
  calls. Listeners, timers and tasks are released on unload; a reload creates no duplicates.
- **Startup.** During setup and Home Assistant startup no control action changes a device state.
  Use the official startup helper (`async_at_started`), never own delays, polling or watchdogs, and
  handle both a start with Home Assistant and a load while it is running. After startup, evaluate
  the current states once; events from the startup phase are not replayed as commands. Missing
  information is re-evaluated at the next regular state change, not by a retry process.
  Unload and shutdown never reset foreign devices.
- **State handling.** Home Assistant is the source of truth. Foreign entities are controlled only
  through service actions, never by `hass.states.async_set`. A requested service call does not prove
  the target state. If required information is missing, the dependent automatic action is skipped.
- **Errors.** Use `ConfigEntryNotReady`, `ServiceValidationError`, `HomeAssistantError` and
  Repairs where they fit; no parallel setup retry. Catch only expected exceptions, avoid repeated
  warnings for an unchanged situation, create Repair issues only when the user must act.
- **Async.** No blocking I/O in the event loop (`hass.async_add_executor_job`), no unmanaged
  fire-and-forget tasks, and no locks, queues or debouncing without a demonstrated race.
- **Quality Scale.** Per relevant change check which rules apply, keep the met ones, mark a rule
  as exempt only with a reason from the official rule, and never add artificial code to satisfy an
  inapplicable one.
- **Reviews.** Report real problems only: a violated official rule, a realistic execution path and
  a concrete impact. Hypothetical findings do not lead to code changes, and a review without
  findings is a valid result.
- **CI reuse.** A local test result never replaces a required CI check or weakens a ruleset. Report
  skipped checks truthfully.

## Domain rules

Check which of these functional areas a change touches. Behaviour is documented in `docs/source/concepts/` and `docs/source/features/`.

- **Presence:** Per-area presence from several sources (motion, media players, device trackers, BLE beacons). Smart timeouts reset on new motion without abrupt switch-offs. Presence Hold forces presence manually. Wasp in a Box keeps lights on while someone is in the room, using door or garage sensors. BLE text sensors (ESPresense, Bermuda, Room Assistant) are converted into presence sensors.
- **Secondary states:** `dark`/`bright`, `sleep`, `extended`, `accented`.
- **Meta areas:** Areas are `interior` or `exterior` and belong to floors. Virtual meta areas (interior, exterior, global, floors) aggregate presence and states; logic and secondary states are inherited or calculated.
- **Smart control:** Light groups by purpose (overhead, task, accent, sleep); climate presets mapped from area states; automatically created fan groups driven by aggregates (temperature, humidity, CO₂); area-aware media player; sensor aggregates by `device_class` and unit; health sensors for gas, smoke, moisture, problem and safety.
- **Optional modules:** Area Climate is disabled by default. Missing dimensions stay `unknown` and are not estimated; outdoor areas provide only reduced reference values. The Cleaning Tracker reports only.
- **Diagnostics:** Native diagnostics, Repairs, System Health and the Decision Trace.
- **Unknown stays unknown:** Missing sensor data is never guessed or replaced with defaults. Unknown brightness is never read as dark or bright; per-mode behaviour is decided in `docs/DECISIONS.md`.

## Area membership (product rule, 2026-12-05)

- **Home Assistant area:** an entity has at most one effective area. Its own area wins over its
  device's area; without one it inherits the device's area; without both it has none. Automatic
  discovery counts an entity for its effective area only (`helpers/sources.py`: `entity_area_id`,
  `area_registry_entries`). Do not add a second lookup.
- **Adaptive Areas configuration:** a user may deliberately use an entity in light groups or
  other supported features of another area (`include_entities`, notification devices, switch
  groups, selected sensors). That never changes the Home Assistant area, and automatic discovery
  never removes or overwrites a stored selection.
- Regular light groups are built from the user's configuration only. The automatically determined
  area serves pre-filtering of other selections and functions that find their entities themselves.
- Floors and meta areas are not Home Assistant areas. They aggregate their member areas.

## Shared lamps (product rule, 2026-12-05)

- The user's configuration is authoritative: a physical light may belong to several Areas and
  light groups. Never refuse, remove or reassign such an assignment.
- Unavailable groups and unknown members never refuse a save and are not an exclusion hit.
- Three layers stay apart and must never be treated as identical:
  1. Home Assistant area: the effective registry area of an entity (see above). It drives
     automatic discovery, not manual group membership.
  2. `include_entities`: scope of an Area. Being in scope is not group membership.
  3. Automatic light group membership: `overhead_lights`, `sleep_lights`, `accent_lights`,
     `task_lights`. A `light.group` entity is resolved to its physical members.
- Sharing is detected on physical light entity ids (`helpers/light_ownership.py`).
- First come, first served per physical lamp: the Area whose automatic ON was executed first
  has priority until its own automation no longer needs the lamp (`docs/DECISIONS.md`,
  `helpers/light_priority.py`). Never infer a need from presence alone.
- Only switching a light on or off by hand is a manual intervention that starts an override.
  Dimming, colour and colour temperature changes alone do not.
- Tests with a shared light check the executed service calls: what is switched and what is
  left alone.

## Branches and CI

- A pull request belongs to a temporary development branch. After the squash merge, remove the remote branch (automatic), the local branch and its worktree; check the merge status first (a squash merge needs a diff comparison with `main`). Never remove backup branches, Dependabot branches, branches with unmerged work or worktrees that are in use without approval.
- The full Home Assistant integration suite runs on a pull request when a file inside `custom_components/` changed, when central test infrastructure (`tests/conftest.py`, helpers that many tests import) changed, or when the test environment or coverage configuration changed. Other changes run the checks that fit them (`docs/TESTING.md`, "CI"). A change inside `custom_components/` also needs a fresh Graphify snapshot. `main` is protected (ruleset "Protect main"); never bypass it. Beta compatibility is a separate scheduled check (`beta.yml`) and is never claimed without a test run.

## Commits, tests and documentation

- Commits follow Conventional Commits (`type(scope): description`) and are validated by `scripts/validate_commit.py` in CI. Write commit messages in English. Stage the files first and commit with `scripts/commit "type(scope): description"`. Do not use raw `git commit` for this repository. Details: `CONTRIBUTING.md`.
- Releases are stable versions `MAJOR.MINOR.PATCH` only, never pre-releases, and follow `docs/RELEASING.md`; each needs a changelog entry in `CHANGELOG.md`. Without an explicit order nothing is released. A dry run only reports; a preparation or draft order never authorises publication; publishing needs an explicit order for that version. An agent never approves the `release` environment, never creates a tag or publishes a release by hand, never bypasses the branch protection, never overwrites a tag and never publishes a commit that is not the verified tip of `main`.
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
- `graphify-out/` holds a versioned, code-only snapshot (`graphify-out/README.md`). Commit it
  only as a deliberate refresh built with `scripts/graphify_snapshot.py` (it also writes `GRAPH_TREE.html` and `graph.html` with Graphify's own `graphify tree` and `graphify export html`); never commit the local
  working graph, its caches or machine paths. After local updates restore it before committing
  other work.
- Graphify is operated through the official skill of Graphify-Labs. The HTML visualisation is created natively by
  Graphify (`graphify export html`), not by a project specific generator or viewer.
- A fresh clone and contributors without Graphify remain supported. In that case, perform the same
  dependency and test analysis directly from the source and state that Graphify was unavailable.

## Shared documentation

- `docs/PROJECT_CONTEXT.md` — scope, stack, and repository map.
- `docs/ARCHITECTURE.md` — verified data flow and boundaries.
- `docs/CURRENT_STATE.md` — verified current implementation state and known gaps.
- `docs/ROADMAP.md` — only approved/planned work; do not invent roadmap items.
- `docs/DECISIONS.md` — decision index and source links.
- `docs/HANDOVER.md` — concise next-agent handover.
- `docs/history/` — former state and handover logs; historical, never current instructions.
- `docs/TESTING.md` — commands and test-selection guidance.
- `docs/specifications/dashboard.md` — binding dashboard navigation, design standard and behaviour.
