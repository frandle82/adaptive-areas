# Testing

## Commands

| Purpose | Command |
| --- | --- |
| Stable Home Assistant suite | `scripts/test stable` |
| Beta Home Assistant suite | `scripts/test beta` |
| Stable and beta suites | `scripts/test both` |
| Lint and pre-commit checks | `scripts/lint` |
| Targeted stable test | `.tox/ha-stable/bin/pytest -q tests/test_<area>.py` |
| JSON validation | `python3 scripts/validate_json.py` |

Tox environments use Python 3.14. `scripts/lint` needs `tox` only. `scripts/test beta` needs `curl` and `jq` to look up the newest beta release on PyPI; stable runs do not need network access.

## Home Assistant compatibility

- The supported stable target is Home Assistant 2026.10.4. It is the default of `HA_STABLE_VERSION` in `tox.ini` (`ha-stable`) and is used by the stable CI job (`ci.yml`; no second pin). `pytest-homeassistant-custom-component` 0.13.375 pins that version exactly and resolves through it.
- Home Assistant 2026.12.0 is released and has no automated test coverage (as of 2026-12-04): the newest harness release 0.13.375 pins 2026.10.4. Do not pin a newer release until a harness supports it.
- Override the default only for experiments, for example `HA_STABLE_VERSION=2026.8.1 tox -e ha-stable`.
- Verified 2026-11-20 on the working tree (HEAD 3b1bd6a plus uncommitted Phase 5 changes): full suite with Home Assistant 2026.10.4 and harness 0.13.375 reports 594 passed. The 563 figure is the pre-change baseline; the new tests in `tests/test_dashboard_permissions.py`, `tests/test_frontend_fixtures.py` and `tests/test_dashboard_subscription.py` account for the difference. Earlier figures for 2026.8.1 (532 passed, 1 skipped) were not re-run.

## Beta test job status

- The beta check is the separate workflow `.github/workflows/beta.yml` (weekly and `workflow_dispatch`), not part of the pull request checks. It has no `continue-on-error`. Installation and test run are separate steps: when the dependencies cannot be resolved, the test step is skipped (never passed) and the summary says `NOT TESTED`; a real test failure says `TEST FAILURE`.
- **BLOCKED – TEST INFRASTRUCTURE INCOMPATIBILITY.** Not passed.
- Current (2026-12-04, releases 1.7.0-rc.14 to rc.17): the job fails at installation (`ResolutionImpossible`, beta `homeassistant` 2026.12 against harness 0.13.375), 0 tests run. Release exceptions are one-time (see `CONTRIBUTING.md`). Changing the test infrastructure or CI needs its own order.
- History, verified 2026-11-22 from the CI log of commit `15ec8f4`:
  - Python 3.14.10 on the GitHub runner.
  - `homeassistant==2026.11.0b6` (value of `HA_BETA_VERSION`, selected by the workflow).
  - `pytest-homeassistant-custom-component` is installed without a version. No harness release supports Home Assistant 2026.11.x beta; pip therefore resolves the 2020 release `0.2.1`, which pins `pytest==6.2.2` and `pluggy==1.0.0.dev0`. pytest 6.2.2 fails on Python 3.14 during assertion rewriting (`TypeError: required field "lineno" missing from alias`) while loading `conftest.py`.
  - The same versions fail with a different message on a later run (`AttributeError: module 'ast' has no attribute 'Str'`, run 45015644626 on `e981ad1`). Both messages come from pytest 6.2.2 running on Python 3.14; the failing module varies with the import order.
  - The current harness `0.13.375` pins `homeassistant==2026.10.4`. Installed manually against Home Assistant `2026.11.0b6` it fails in two places: `respx` imports `httpx` before Home Assistant aliases it to `httpx2`, and `pytest_homeassistant_custom_component` imports the private `_clear_logger_overwrites` from `homeassistant.components.logger`, which the beta no longer provides.
- The job was not green before. Run `1bad0d0` reported success only because `continue-on-error` hid the failure (`ha-beta: exit 1`, no tests collected).
- Not allowed: a stable Home Assistant version as beta, an old pytest pin, test shims, skipping the job, or marking it non-blocking.
- Exit condition: a `pytest-homeassistant-custom-component` release that supports the beta version. Then the job must run tests and pass.

## CI (path-aware validation)

### When the full suite runs

The full Home Assistant integration suite (stable, with coverage) runs on a pull request when

1. at least one file inside `custom_components/` changed (Python, manifest, translations, configuration, frontend), or
2. central test infrastructure changed, or
3. the test environment or coverage configuration changed.

Central test infrastructure is `tests/conftest.py`, `tests/__init__.py` and every non-test module in `tests/` that at least 10 test files import (today `helpers.py`, `const.py`, `mocks.py`, `runtime_helpers.py`). The list is derived from real imports by `scripts/ci_changes.py` (`central_test_files`), not guessed. A helper with fewer users (for example `service_faults.py`) runs only the tests that import it. Environment and coverage configuration is `tox.ini`, `setup.cfg`, `pyproject.toml`, `pytest.ini`, `requirements.txt` and `requirements-test.txt`: collecting the tests would not prove that the environment works, so the suite runs.

The changed files are those of the whole pull request against its base (the merge commit's first parent), never only the last commit. Unknown changes fail safe: every check is required. `python3 scripts/ci_changes.py --files <list>` shows the decision for any file list.

| Change | Checks (besides Lint, always) |
| --- | --- |
| file in `custom_components/` | full stable suite with coverage (total 95 % or more), Hassfest, HACS, **Graphify snapshot check**; frontend harness if a `frontend/` file changed |
| central test infrastructure, test environment, coverage configuration | full stable suite with coverage |
| Markdown, `docs/` | Markdown and link check (`scripts/check_docs.py`) |
| `graphify-out/`, Graphify script and tests | Graphify snapshot check and Graphify tests |
| `.github/` | workflow tests (`tests/test_ci_workflows.py`) and all standalone tests |
| `scripts/`, tool tests | all tests that need no Home Assistant (`--noconftest`) |
| a single test file needing Home Assistant | only the changed test files |
| a single test file needing nothing | all standalone tests |
| a rarely used test helper | the tests that import it |
| browser harness `tests/frontend/` | frontend harness |

### Meta-Area light hierarchy

`tests/test_light_hierarchy_core.py` tests the pure arbitration (order independence, levels, ties, manual hold, call plan). `tests/test_meta_light_hierarchy.py` builds a real GlobalEntry (floor, two Areas, Floor/Global/Interior Meta) and asserts the executed `light.*` service calls for the matrix cases, reload, Meta removal, membership change, excluded and unavailable lamps, a failed call and unload. `tests/test_global_options.py` covers the option's validation. `tests/test_meta_light_race.py` gates the real `light.*` services (a slow Area call, a failing device) and checks sent versus withheld calls for blocked calls, claim hand-overs (Floor/Global ON/OFF), failures and reload. Panel: group `metaHierarchyRegression` in `tests/frontend/run.mjs`.

## Graphify snapshot

The snapshot hashes the source files it describes, so a change inside `custom_components/` makes it stale. The check (`python3 scripts/graphify_snapshot.py --check`, standard library only) is therefore required for product code changes and for Graphify changes. A stale snapshot fails with the repair instruction: commit the changed sources first, then rebuild with the official Graphify 0.9.115 (`"$(uv tool dir)/graphifyy/bin/python" scripts/graphify_snapshot.py`) and commit `graphify-out/` separately. CI never repairs or commits it, and the HTML page is only regenerated by that script (Graphify's own `export html`). Changes to scripts and tests outside `custom_components/` are not checked on pull requests; the weekly full run catches a stale snapshot there.

### Events

- `pull_request`: the table above. `CI result` always reports. A required check that did not run counts as **failed**; a not-required check is shown as "not required, not run" and never as passed.
- `merge_group`: judged like a pull request (the merge group commit is a merge onto the base).
- `push` to `main`: light checks. The full suite runs again unless the evidence below proves that this exact tree was tested.
- `schedule` (weekly, Monday), `workflow_dispatch` and the release workflow: every check, no change detection.
- Beta: `beta.yml`, see "Beta test job status".

### Evidence for a push to main (`ci/tested-tree`)

After a pull request passed the full suite, the gate job records the commit status `ci/tested-tree` on the pull request head: `description` is `tree:<git tree of the tested merge commit>`, `target_url` is the run. On the push to `main`, `scripts/ci_tested_tree.py` accepts the evidence only if all of this holds, otherwise the full suite runs:

1. the pushed commit is the squash merge of exactly one merged pull request into `main` (a direct push has no evidence);
2. the newest `ci/tested-tree` status of the head commit is a success created by `github-actions[bot]` and names exactly the tree of the pushed commit;
3. its link leads to a completed, successful `ci.yml` run of this repository for the event `pull_request` on exactly that head commit;
4. in that run the integration job and `CI result` succeeded;
5. the check runs of GitHub Actions on the head commit confirm `CI result` and `Validate commits and PR title`.

A status alone is never trusted, because anybody with write access can create one. The tree comparison covers every later change: a base that moved, a resolved conflict, a commit added after the test, a rebased or retargeted pull request all produce a different tree. Branch protection additionally requires the branch to be up to date with `main` before merging, so a squash merge normally has the tested tree. A merge queue is not used; after a queued merge no status exists and the suite runs once more on `main`.

### Required checks and branch protection

`main` is protected by the ruleset "Protect main" (see `CONTRIBUTING.md`, "Branch protection"): changes only through pull requests with squash merge, no force push, no deletion, no administrator bypass, required checks `CI result` and `Validate commits and PR title` (both from the GitHub Actions app, so a status of another source does not count), and an up-to-date branch. Both checks run on every pull request regardless of the changed paths, so a skipped job never waits forever.

### Releases

Preparation and publication are separate workflows (`CONTRIBUTING.md`, "Releases"). `scripts/release_guard.py` holds their checks; `tests/test_release_guard.py` tests them offline against temporary repositories and a bare remote, so no real tag or release is needed. A new workflow file can only be started after it exists on `main`; the first real runs of `release-prepare.yml` and of the guard step of `release.yml` therefore follow the merge, and `verify_only` is the safe first run.

The dry run (`release_guard.py prepare --dry-run`) and the real preparation share `preflight`; `tests/test_release_guard.py` proves that they report the same problems and that a dry run leaves refs, remote, tags, commits, working tree and manifest unchanged. The input `dry_run` of `release-prepare.yml` can only be started on GitHub after it exists on `main`, so before the merge it is covered by the workflow tests and these temporary-repository tests.

`release.yml` first runs the guard (tip of `main`, version, release commit, changelog, no tag) and then the complete `ci.yml` on the commit it was started on (`verify`): full stable suite, coverage, Lint (Ruff and Black), HACS, Hassfest, frontend harness, Graphify snapshot and docs check. Nothing from an earlier run is reused, and the release checks out that same commit, so a moved `main` cannot be released with the result of another state. With `verify_only` the workflow stops after the verification and creates nothing.

### Known limits

A retargeted pull request is re-evaluated on its next push or when it is closed and reopened. A pull request that weakens tests outside `custom_components/` and `tests/` infrastructure does not run the full suite; coverage is guarded by the weekly full run and the release gate. Coverage is enforced as a total of at least 95 %; some modules are individually below 95 %, so the per-module wording of the Home Assistant rule is not enforced by CI. A failing `Draft Release` run of the label workflow (`startup_failure`, existing before this change) is not a required check.

### Home Assistant Quality Scale

The rule `test-coverage` (Silver) asks for more than 95 % coverage and names CI with coverage on pull requests as the check; the scale sets no run frequency. The 95 % threshold stays in force for every change to the integration, and no test was removed or deselected.

## Minimum Home Assistant release

`hacs.json` declares Home Assistant 2026.8.0 as the minimum. `tox -e ha-min` installs exactly that release
(with `pytest-homeassistant-custom-component` 0.13.354, the release that pins it; Python 3.14), prints the
version, runs `scripts/check_ha_imports.py --expect-minimum` (the installed release must be the one `hacs.json`
declares, and every `homeassistant` import of the integration must resolve;
imports under `TYPE_CHECKING` are annotations and skipped) and then the whole suite without coverage. The
CI job `Integration tests (minimum Home Assistant)` runs it whenever the full suite runs and whenever
`hacs.json` changes (output `min_version`), and is part of `CI result`; a skipped required run fails the
result. A change to `scripts/check_ha_imports.py` alone runs `tests/test_ha_compatibility.py` as a targeted
test, not the full suite. `tests/test_ha_compatibility.py` runs the import check on every release under test and keeps
`tox.ini` and `hacs.json` in step. `mypy` runs on the stable release only; where a name is exported by
2026.8 and not re-exported by 2026.10 (`DOMAIN` and device classes of `binary_sensor`, `fan`, `remote`,
`switch`), the code imports from the package and `[tool.mypy]` allows implicit re-export for those four
modules. Raising the minimum means changing `hacs.json`, the `ha-min` defaults and the plugin release
together. The beta environment is a separate matter (see above) and no beta compatibility is claimed.

## Type checks

`tox -e typing` runs mypy (2.4.1, Python 3.14, Home Assistant types of the stable release) with
`strict = true` on all of `custom_components/adaptive_areas` (61 files), the equivalent of
`mypy --strict`. `[tool.mypy]` in `pyproject.toml` has no `ignore_errors` and no wildcard; the only
exception is `follow_imports = "skip"` for `voluptuous` (Home Assistant installs `probatio` under that
name, whose markers its typed API expects), plus one `# type: ignore[assignment]` in `switch/base.py`
and one `# type: ignore[override]` in `media_player/area_aware_media_player.py`, both explained at the
line. A new error anywhere in the integration fails the job `Type checks (mypy)` of CI, which runs when
a file inside `custom_components/`, `pyproject.toml`, `tox.ini` or `requirements-test.txt` changed
(`scripts/ci_changes.py`, flag `typing`) and is part of `CI result`. A documentation-only change does
not start it. Check the guard locally by adding an unannotated function to a module: `tox -e typing`
must fail.

## Meta Area reloads in tests (2026-11-30)

Areas of the one GlobalEntry are set up together; a child Area can finish after its Meta Areas, for example because the logbook texts are read in the executor during setup. Production handles that with a debounced Meta Area reload (`AdaptiveMetaArea.schedule_reload`), which `async_block_till_done` does not wait for. `tests/helpers.py` (`init_integration`) therefore calls `async_settle_meta_area_reloads`: while a Meta Area has a reload pending, it advances the clock past the debounce and waits, and it fails the setup if the reloads do not settle within a few rounds. Tests that set up an entry later (for example `tests/test_meta_area_late_child.py`) call it themselves. Reloads that settle in the last allowed round count as settled (`tests/test_settle_meta_area_reloads.py`). Late floor children, other floors, Areas without a floor, several late children, a child set up while the reload runs and the GlobalEntry (no Meta Area reload) are covered in `tests/test_meta_area_late_child.py`.

Stability evidence at `9e7af8b` (2026-11-30): the formerly unstable test groups (`test_meta_aggregates`, `test_media_player`, `test_presence_control_activity`, `test_migration_dashboard_e2e`, `test_dashboard_presence_state`) together with the late-child, brightness-lifecycle, Wasp and settle tests passed 30 consecutive serial runs (74 tests each); five consecutive full serial runs passed with 1180 tests each; the browser harness passed 445/445 (one earlier harness run hung without output and was stopped; the rerun passed). The assertions of the five formerly unstable tests are unchanged since `031b9b0`.

Known limit (not investigated): under parallel execution (`pytest -n auto`) a light lifecycle test in `tests/test_global_entry_lifecycle.py` (for example `test_dark_bright_dark_sequence_before_and_after_reload`) fails occasionally and passes when re-run alone. The serial suite is the reference; it was stable on 2026-11-30 (five consecutive full runs, 1170 passed, at `5da37cf`).

## Selection rules

- Behavior changes require affected tests and, for broad changes, `scripts/test stable`.
- Config Flow, persisted options, or changes of the stored format require regression coverage (`tests/test_legacy_entry_rejection.py` pins which entries are accepted and that refused ones stay unchanged).
- Panel, frontend, or flow changes require interactive UI verification when a Home Assistant test instance is available.
- Documentation-only changes need link/path and diff review; they do not require Home Assistant integration tests.
- Report commands actually run and any checks skipped, including the reason.

## Entity Area resolution

`tests/test_entity_area_resolution.py` covers the effective Area rule, every discovered domain, Meta Areas, explicit selections, registry changes at runtime and reload, with a real GlobalEntry and real service calls.

## Graphify snapshot

`python3 scripts/graphify_snapshot.py --check` compares the versioned snapshot with the source files and verifies `graph.html` (no Graphify needed). `graph.html` is the native output of `graphify export html`; its tests are `tests/test_graphify_html.py` (checksum, native markers, pinned CDN script, statistics against graph.json, reproduction when Graphify is importable) and the browser checks `node tests/frontend/graph-html.mjs` (headless Chrome; exit code 3 = skipped without access to the CDN, never counted as passed). See `graphify-out/README.md`.

## Frontend browser harness

Test-only harness for the shipped panel (`tests/frontend/`). See `tests/frontend/README.md`.

- Regression checks: `node tests/frontend/run.mjs` (exit code 1 on failure; 213 checks on 2026-11-20). `--panel=<path>` runs the checks against another panel file, for example a saved pre-fix copy in an isolated directory. The runner sets the harness markup directly (no `file://` navigation), so sandboxed Chromium builds work; set `CHROME_BIN` for Chromium.
- Baseline measurements: `node tests/frontend/run.mjs --measure`.
- Cold start regression checks: `node tests/frontend/cold-start.mjs` (exit code 1 on failure). They load the real loader as a module script and create the panel element before its definition, as Home Assistant does on the first opening in a new browser document; `run.mjs` does not cover this path. `--frontend=<dir>` runs them against another copy of the frontend folder. Results: see "Panel cold start (2026-12-01)".
- Fixtures are generated from the real backend: `ADAPTIVE_AREAS_WRITE_FIXTURES=1 .tox/ha-stable/bin/pytest tests/test_frontend_fixtures.py`.
- Panel payload contract (RC.6, N-series): `tests/frontend/fixtures/panel_payload.retained_*.json` are what the shipped panel sends in the retained-feature scenario; `run.mjs` fails when the panel sends anything else, and `tests/test_retained_feature_reactivation.py` applies the same payloads to the real `update_area` handler. After an intended panel change: `node tests/frontend/run.mjs --write-payload-fixtures`, then review the fixture diff and run the backend tests. 430 checks on 2026-11-28, including the explicitly empty Light threshold payload.
- Not covered: the real Home Assistant frontend, theme engine and translation loader; a live instance.

### Browser harness diagnostics (2026-12-01)

- Output: a start line (Chromium process ID, DevTools port, CDP time limit, panel file), one progress line per check group (`[n/10] group: checks, failed, duration`), every failed check immediately with its details, and the final `passed/total` line. `--verbose` (or `AA_HARNESS_VERBOSE=1`) also prints every passing check.
- Time limits: every Chrome DevTools Protocol command has a limit of 30 s (`--cdp-timeout=<ms>` or `AA_CDP_TIMEOUT_MS`). The longest regular command is a `Runtime.evaluate` that awaits a short panel action (well below 2 s); `waitFor` polls with its own 6 to 8 s limits. A command without an answer, including an evaluation of a promise that never settles, fails with `HARNESS ERROR: CDP <method> got no answer within <ms> ms (group: <group>, last check: <check>)`. There are no automatic repetitions.
- A closed CDP connection or an unexpected Chromium exit rejects every pending command. An unexpected JavaScript dialog (alert, confirm, prompt) stops the run with its type, text and the current check; tests that expect a confirmation replace `window.confirm` and are not affected.
- Chromium gets a free DevTools port from the operating system (`--remote-debugging-port=0`, read from `DevToolsActivePort`) and a temporary profile. Both the process and the profile are removed at every end: success, failure, harness error, SIGINT and SIGTERM.
- Exit codes: `0` all checks passed; `1` checks failed or a test step aborted (for example a `waitFor` timeout); `2` harness infrastructure error (CDP timeout, lost connection, Chromium exit, unexpected dialog, start failure); `130` SIGINT; `143` SIGTERM.
- Runner self-tests: `node tests/frontend/runner-selftest.mjs` covers a successful command, a command without an answer, a lost connection, a Chromium exit, a promise that never settles, an unexpected dialog, the regular end, SIGINT and SIGTERM, an infrastructure error and the CLI options `--measure`, `--label`, `--panel` (11 scenarios; 11/11 on 2026-12-01, three runs).
- macOS: start longer local runs with `caffeinate -i node tests/frontend/run.mjs`. Incident of 2026-11-30: a run started at 20:02:37 printed nothing for two hours; the macOS power log shows `Idle Sleep` at 20:03:10 and the next full wake at 22:03:38. The run was stopped by hand; three instrumented repetitions and later runs passed 445/445 without a hang or dialog. No fault of the panel was found. The old runner had no progress output and no CDP time limits, so the sleep looked like a silent hang.
- Verified 2026-12-01 at the hardened runner: five consecutive full runs passed 445/445 (exit code 0), the fifth with `--verbose` (445 PASS lines); no Chromium process or temporary profile remained.

### Panel cold start (2026-12-01)

- Finding of the 1.7.0-rc.11 HAOS acceptance: the first opening of the panel in a new browser document stayed on the loading indicator. Cause, reproduced in headless Chrome: the module script's load event does not wait for the loader's top-level awaits, so Home Assistant creates the element and assigns `hass` before the element is defined; the own property hides the `hass` setter and the panel sends no WebSocket request.
- `node tests/frontend/cold-start.mjs`: 41 checks in five scenario groups (new document with a new profile, new document with the browser cache, delayed `aa-entity-picker.js`, delayed `adaptive-areas-panel.js`, delayed `get_overview`; delays 1500 ms).
- Counter-check against the unchanged 1.7.0-rc.11 frontend folder (`--frontend=<extracted 21f9522>`): 17/41, exit code 1. No dashboard in any new document; only opening the panel again in the same document worked. With the fix: 41/41.
- Five consecutive runs with the fix (each with a new profile and five new documents): 41/41, exit code 0. Harness timings from the module load to the visible overview, simulated backend without latency: new profile 13 to 24 ms, browser cache 2 to 3 ms. These are harness values, not Home Assistant measurements.
- Same state: `run.mjs` 445/445, `runner-selftest.mjs` 11/11, full serial Python suite 1180 passed (Home Assistant 2026.10.4).

### Aggregating sensors (2026-12-01)

- Backend: `tests/test_aggregate_catalog.py` (catalog, defaults, methods, legacy and save rule, migration function, DTO, texts in both languages), `tests/test_aggregate_selection.py` (migration on a real instance, including a second run and a 2.12 entry; reduced defaults; pollutant maximum; units; requirements; legacy options flow), `tests/test_aggregate_minimum.py` (one-source requirements, lifecycle, Wasp in a Box with one door and one motion sensor, runtime sources, Meta Area), `tests/test_aggregate_sources.py` (counts equal the discovery before the minimum, own aggregates excluded, counted without the feature, legacy types counted).
- Backend and panel use one rule set: `tests/test_aggregate_requirement_cases.py` records the backend requirements and minimums for edited configurations in `tests/frontend/fixtures/aggregate_requirement_cases.json` (the test fails when the fixture differs from the backend; rewrite with `ADAPTIVE_AREAS_WRITE_FIXTURES=1`); `tests/aggregate_rules.py` is the Python reference of the panel evaluation; check AS11 in `run.mjs` requires the panel to give the same results.
- Browser checks AS1–AS25 (`aggregateSelectionRegression` in `tests/frontend/run.mjs`): structure, defaults, texts, source counts and minimum, draft changes (minimum, Wasp in a Box and its classes, fan control and its class, illuminance threshold), save without and with changes, focus and open groups, cancel, reset with legacy types, legacy removal, conflict, Meta Area, unknown counts, phone width, German.
- Results on the branch: full serial suite 1219 passed; `run.mjs` 471/471 in three consecutive runs; `cold-start.mjs` 41/41; `runner-selftest.mjs` 11/11. After the UX corrections (aca0abe, AS23–AS25): full serial suite 1219 passed; `run.mjs` 474/474 in three consecutive runs (each about 75 s, started directly with `caffeinate -i`, progress visible); `cold-start.mjs` 41/41; `runner-selftest.mjs` 11/11. One earlier `run.mjs` run during development did not finish within 7 minutes and was stopped; no output was captured (the output went through a buffering pipe), the cause is unknown and stays an open finding. Later runs are started with visible progress and `caffeinate -i`; if a run hangs again, record the last group and check, the last CDP command, the process state and the error output before stopping it. No automatic repetitions.
- Aggregation fixes (2026-12-01): `tests/test_energy_aggregate_unit.py` (9), `tests/test_aggregate_statistics_attributes.py` (5), `tests/test_dynamic_required_aggregates.py` (2); each commit was checked with its regression tests against the code before the fix (7, 4 and 3 failures) and after it (all passed). The store of the energy aggregate is flushed in tests with `EVENT_HOMEASSISTANT_FINAL_WRITE`: its delayed write is scheduled on the real loop time, which `async_fire_time_changed` does not advance.
- Final QA at 7c924b8: full serial suite 1235 passed; pre-commit, Ruff, Black, JSON validation passed. Browser series 1 (one `caffeinate -i` per run): runs 1 and 2 passed 474/474, run 3 stopped after 6 s with `HARNESS ERROR: CDP connection error` (group `regression`, last check "R6 rejected save keeps the draft value", 10 checks passed, exit code 2; no Chromium process or new temporary profile left, no crash report). Cause from the macOS power log: the `caffeinate` of run 2 ended at 19:35:41 with no other assertion held, the display had been off since 19:34:47, and the system entered "Idle Sleep" at 19:35:47, before the assertion of run 3 took effect. Not a fault of the panel or the harness. New series with one `caffeinate -i -s` around all runs: 474/474 three times in a row, `cold-start.mjs` 41/41, `runner-selftest.mjs` 11/11, no sleep entry.
- macOS: start a series of harness runs under one `caffeinate` (for example `caffeinate -i -s bash -c '...'`), not one `caffeinate` per run; the gap between two runs is enough for an idle sleep when the display is off.

## Light regression mapping (RC.3)

Where each light requirement is checked. "Gap" names what is not covered by an automated test.

| Requirement | Test file | Test functions (examples) | Gap |
|---|---|---|---|
| Ownership: exclusive physical group assignment | `tests/test_light_ownership.py`, `tests/test_light_ownership_runtime.py` | `test_same_light_in_two_areas_is_a_conflict`, `test_no_area_switches_the_shared_lamp_automatically` | – |
| Cross-area group assignment | `tests/test_light_cross_area_policy.py`, `tests/test_light_multi_area_distinct.py` | `test_all_group_of_the_other_area_never_switches_the_owned_lamp`, `test_each_area_switches_only_its_own_lamp` | – |
| Nested groups | `tests/test_light_nested_groups.py`, `tests/test_light_ownership.py` | `test_nested_group_that_switches_an_excluded_lamp_is_not_controlled`, `test_cyclic_group_references_terminate` | – |
| Dynamic group membership at runtime (native group membership changed after setup, no configuration change) | `tests/test_light_dynamic_membership.py` | `test_membership_change_creates_a_conflict_and_is_blocked_at_runtime`, `test_removing_the_conflict_restores_regular_control`, `test_dashboard_marks_only_the_conflicted_group_as_ownership_blocked` | – |
| Invalid stored configuration | `tests/test_light_ownership_runtime.py`, `tests/test_light_ownership_options.py` | `test_stored_shared_lamp_is_detected_by_the_runtime_check`, `test_stored_shared_lamp_is_diagnosed_by_the_ownership_check` | – |
| ALL group is OFF only | `tests/test_light_unified_all.py`, `tests/test_light_clear_cutover.py` | `test_occupation_never_switches_the_all_group_on`, `test_occupied_to_clear_sends_exactly_one_automatic_off` | – |
| Override by external state change | `tests/test_light_manual_override_origin.py`, `tests/test_light_unified_secondary.py` | `test_user_action_is_manual`, `test_manual_full_off_holds_against_presence_activity` | – |
| Automatic calls are not overrides (own, forwarded, ALL-OFF, initial, reload) | `tests/test_light_manual_override_origin.py` | `test_automatic_group_on_and_off_are_not_manual`, `test_initial_occupied_evaluation_is_not_manual`, `test_reload_then_automatic_cycle_is_not_manual` | – |
| Foreign ON without user context: override, no OFF | `tests/test_light_coordination_regression.py` | `test_foreign_on_without_user_context_sets_the_override_but_no_off`, `test_unchanged_state_report_sets_no_override` | – |
| Native context propagation (registry of 256 IDs) | `tests/test_light_origin_registry.py` | `test_newest_group_contexts_stay_recognised_and_older_ones_are_dropped` | – |
| Direct native service calls, correct target | `tests/service_faults.py` users: `tests/test_light_clear_cutover.py`, `tests/test_light_presence_activity.py` | `test_group_forward_is_not_a_second_automatic_decision` | – |
| No redundant commands | `tests/test_light_pending_commands.py`, `tests/test_light_unified_secondary.py` | `test_identical_pending_commands_are_sent_once`, `test_repeated_identical_occupation_sends_no_second_on` | – |
| No stale commands after new occupation | `tests/test_light_pending_commands.py` | `test_superseded_pending_command_is_dropped` | – |
| No automatic retry of a failed command | `tests/test_light_clear_cutover.py`, `tests/test_light_unified_all.py` | `test_failed_automatic_off_is_not_retried`, `test_failed_all_off_is_not_retried_by_an_identical_event` | – |
| New relevant input allows a new decision | `tests/test_light_unified_secondary.py` | `test_failed_call_allows_new_action_after_relevant_input_change` | – |
| Setup, partial failure, rollback | `tests/test_setup_rollback.py` | `test_failed_platform_setup_releases_listeners_and_areas_then_retry_works` | – |
| Reload and unload | `tests/test_light_lifecycle_brightness.py`, `tests/test_light_multi_area_distinct.py`, `tests/test_meta_area_hierarchy_regression.py` | `test_reload_after_on_sends_no_second_on`, `test_unload_releases_integration_event_listeners`, `test_reload_does_not_duplicate_meta_entities_or_events` | – |
| Four brightness modes against the transition table | `tests/test_light_mode_matrix.py`, `tests/test_light_transition.py` | `test_mode_matches_transition_table`, `test_mode_transition_table` | – |
| UNKNOWN never switches a light by itself | `tests/test_light_sensor_recovery.py`, `tests/test_light_unified_secondary.py` | `test_unknown_band_without_previous_state_is_not_dark`, `test_unknown_brightness_blocks_on_for_require_dark` | – |
| Exact limits, zero lux, band initialisation | `tests/test_light_sensor_recovery.py`, `tests/test_brightness_threshold_comparison.py` | `test_exact_turn_on_boundary_is_dark`, `test_initial_band_reading_is_off_native_and_unknown_central` | – |
| Configured area sensor outage: no global fallback | `tests/test_light_sensor_recovery.py` | `test_configured_area_sensor_outage_does_not_fall_back_to_global` | – |
| Repairs for incomplete brightness configuration | `tests/test_repairs_brightness.py`, `tests/test_repairs_brightness_flow.py`, `tests/test_light_lifecycle_brightness.py` | `test_repair_is_created_at_setup_and_resolved_after_correction` | – |
| Meta-Area aggregation and events | `tests/test_meta_area_brightness.py`, `tests/test_meta_area_brightness_lifecycle.py`, `tests/test_meta_area_hierarchy_regression.py` | `test_meta_brightness_matrix`, `test_exactly_one_relevant_bright_child_is_bright`, `test_dark_child_propagates_to_every_meta_area_that_contains_it` | – |

## GlobalEntry lifecycle (after RC.3, Phase F)

`tests/test_global_entry_lifecycle.py` (57 tests) runs a real GlobalEntry with the real entity, device, area, floor and issue registries, the test light and binary sensor platforms and native `light`/`switch` service calls. Light assertions use the recorded `call_service` events: the call on the group entity and its native forwarding to the lamp. No internal decision function is called directly.

Results: RC.3 = `2298f59`, Phase E = `8009f9d`, now = branch head. F = fails, P = passes.

| Req. | Test (file `test_global_entry_lifecycle.py` unless named) | Asserts | RC.3 | E | Now | Coverage |
|---|---|---|---|---|---|---|
| R01 | `test_r01_cold_start_controls_lights_without_registry_change` | setup before HA runs, START/STARTED, no entry reload, exactly one ON and one OFF on the group plus forwarding | F | P | P | full |
| R02 | `test_r02_configured_members_outside_the_ha_area_create_groups` | groups live, one ON, forwarding to the lamp | F | P | P | full |
| R03 | `test_r03_renamed_control_switch_is_the_switch_that_counts` | renamed switch enables/disables, survives reload, `control_switch` DTO | F | P | P | full |
| R04 | `test_r04_suffixed_control_switch_never_reads_a_foreign_entity` | foreign ON entity at default ID ignored; real `_2` switch counts | F | P | P | full |
| R05 | `test_r05_switch_registered_after_the_groups_enables_control` | restored-ON switch registers after the groups (event gate), one ON | P | P | P | full |
| R06/R07 | R01, `test_dark_bright_dark_sequence_before_and_after_reload` | ON, OFF, ON with forwarding, twice around a reload | P | P | P | full |
| R08 | `test_r08_device_assignment_after_setup_needs_no_initialisation` | control before assignment; registry IDs unchanged after the reload | P | P | P | full |
| R09/R10/R24 | `test_r09_r10_r24_deleting_an_area_removes_only_its_generated_entities` | entities and device removed; lamps and other Area unchanged and working | F | P | P | full |
| R11/R12 | `test_r11_r12_delete_last_area_and_create_it_again` | migrated entry stays LOADED; re-created IDs identical, no suffix | F | P | P | full |
| R13 | `test_r13_bad_bad_og_and_floor_og_keep_their_entities` | three reload cycles, distinct ownership, control of "Bad OG" | F | P | P | full |
| R14 | `test_r14_renaming_areas_and_floors_keeps_every_identity` | Area and floor rename, reload, restart (unload/setup), delete: entity ID, unique ID, registry ID, device ID, entry ID unchanged | F | F | P | full |
| R15 | `test_r15_migration_of_bad_and_bad_og_keeps_identities`; `test_migration*.py` | migration COMPLETE, identical entity/unique IDs | P | P | P | full |
| R16/R17 | `test_r16_r17_orphaned_area_devices_are_removed_ambiguous_entities_stay` | orphan device and entity removed, device-less entity kept | F | P | P | full |
| R18 | `test_r18_repeated_reloads_send_one_command_per_event` | three reloads, one call per event, stable listener counts | P | P | P | full |
| R19 | `tests/test_setup_rollback.py` | rollback of a failed platform setup | P | P | P | existing test |
| R20 | `test_r20_failed_platform_unload_is_not_a_successful_unload` | FAILED_UNLOAD, runtime kept, deletion error, registry untouched | F | P | P | full |
| R21 | `test_r21_deleting_a_meta_child_updates_meta_sources` | child list, presence sources, floor state | P | P | P | full |
| R22 | `test_r22_reload_on_registry_change_is_a_local_area_option`, `test_registry_event_for_two_areas_reloads_once`, `test_global_light_sensor_comes_from_global_options` | local reload flag, one debounced reload, global light sensor from `global_options` | F | P | P | full |
| R23 | `test_r23_own_registry_changes_cause_no_reload_loop` | no reload from own writes; own rename reloads once | F | P | P | full |
| R24 | R09, `test_r24_orphaned_device_with_a_foreign_entity_is_left_alone` | foreign entity on an orphan device protects it | P | P | P | full |
| R25 | `tests/test_area_retained_features.py` | parked feature settings | P | P | P | existing test |
| R26 | `test_r26_native_group_membership_change_in_a_global_entry`; `tests/test_light_dynamic_membership.py` (legacy, state-attribute model) | real native group helper, membership changed through its options flow, no Adaptive Areas write or device assignment: affected groups blocked incl. ALL-OFF, unaffected Area works, manual call works, dashboard marks exactly the affected groups, control returns after removal | P | P | P | full |
| R27 | `test_r27_unavailable_configured_lamp_keeps_its_group` | same registry entry after reload | P | P | P | full |
| R28 | `test_r28_deleted_ha_area_keeps_other_areas_working` | entry LOADED, Area skipped with config and entities, Repair raised, other Area controls | F | P | P | full |
| Phase F | `test_area_and_floor_with_the_same_slug_exist_independently`, `test_existing_area_keeps_its_ids_and_only_the_newcomer_changes` | no duplicate unique IDs, existing IDs unchanged, newcomer controls | F | F | P | full |
| Phase F | `test_climate_*` (4) and `tests/test_environment.py::test_health_warning_has_highest_context_priority` | Health read, alert, rename, foreign default ID ignored, missing Health | F | F | P | full |
| Phase F | `test_no_cleanup_during_an_unfinished_migration`, `test_no_cleanup_with_an_inconsistent_area_configuration`, `test_disabled_generated_entity_survives_reload_and_cleanup` | cleanup guards, disabled entity kept | P/P/P | F/P/P | P | full |
| Phase F | `test_global_entry_offers_no_per_area_options_flow` | `supports_options` is False | F | F | P | full |
| Phase G | `test_meta_all_group_exists_on_the_first_setup`, `test_meta_without_lit_children_has_no_all_group` | first setup without registry entries: Meta ALL live with the children's groups as native members, never switched automatically, child ALL-OFF once, manual operation, reload without duplicates; no group without lit children | F | F | P (failed on `3acee62`) | full |
| Phase G | `test_disabled_presence_entity_keeps_identity_on_rename`, `test_removed_presence_entity_does_not_change_the_identity`, `test_fallback_id_part_that_is_taken_gets_a_unique_one` | identity edge cases | – | – | P (the removed-entity case failed on `3acee62`) | full |
| Phase G | `test_no_cleanup_without_global_options`, `test_no_cleanup_of_a_device_with_two_area_identifiers`, `test_area_with_the_id_of_a_configured_floor_is_refused` | cleanup guards, RC.4 key-space decision | – | – | P (all three failed on `3acee62`) | full |
| Section 10 | `test_outage_recovery_override_and_clear_in_a_global_entry`, `test_shared_lamp_in_a_global_entry_is_never_switched` (negative safety test) | outage and recovery send nothing, CLEAR one ALL-OFF, manual override holds, shared lamp never switched | P | P | P | full |

Not covered automatically: a real Home Assistant restart with persisted storage (simulated by cold start and unload/setup), Hassfest and HACS validation.

All tests build a current GlobalEntry (`tests/helpers.py`: `global_config_entry`, `area_config`, `update_area_config`, `sole_area_id`); there are no tests with single-Area entries except the rejection tests.

Verified 2026-11-26 on the branch head: see the Phase F report in [HANDOVER.md](HANDOVER.md).

Parallel runs: `-n 4` with and without `--cov` pass in the repository and in a separate worktree (Phase G, 1039 tests, 92 % coverage). Two earlier hangs followed aborted runs with leftover worker processes and were not reproducible; no lifecycle leak was found (listener counts are asserted in R18).
On `3acee62` (end of Phase F) 7 of the 44 tests fail: the Meta ALL, removed-entity, two cleanup-guard and floor-ID tests, plus R14 and the slug-collision test, which compare identities from the first setup and therefore depend on the Meta ALL fix.

Stable CI stall (Phase H, 2026-11-27): the stable job stopped after `tests/test_frontend_translations.py` in 4 of 8 runs while every local run passed. Cause, reproduced locally with a live process and the stack of `asyncio.Runner.close()`: the former R05 gated the switch platform setup on an `asyncio.Event` set by a light group state change. Home Assistant runs platform setups shielded, so depending on timing that setup task outlived the test and the pytest-asyncio runner waited for it forever. Outside every per-test timeout, and the progress dots of the file were still buffered, so the log showed the stall before the file. R05 now removes and re-adds the switch through its real entity platform, without cross-task waiting. Production code was not involved. The temporary diagnostics (file-wide thread timeout, faulthandler watchdog, conftest task report) were removed again.

Practical acceptance of RC.5 on Home Assistant OS: [RC5_PRACTICAL_TEST_PLAN.md](RC5_PRACTICAL_TEST_PLAN.md). RC.6: [RC6_PRACTICAL_TEST_PLAN.md](RC6_PRACTICAL_TEST_PLAN.md).

Phase J.3 (2026-11-28): `tests/test_light_lifecycle.py` covers L01–L36 with the template setup of Phase J.2: no restored override in both forced platform orders (the order is forced by waiting in `async_added_to_hass`, never by timing), reloads, the initial decision before and after Home Assistant has started, unknown presence and brightness, a failed call without retry, a reload before start, and Meta presence unload (Global and a floor), reloads while extended and the setup rollback. Time is moved with `freezer` and `async_fire_time_changed`; lingering timers and tasks fail the test through the harness. On Phase J.2 (`8c605f3`) 19 of the new and changed tests fail, on RC.4 29.

Phase J.2 (2026-11-27): `tests/test_light_template_helper.py` runs the exact HAOS test light: a template light helper created through the real template config flow (and the YAML equivalent) on a storage `input_boolean`, with a cold-started GlobalEntry ("Arbeitszimmer", Meta "global"). No mock or push light. By default the `binary_sensor` component is set up first, as on a real instance. On RC.4 (`7f9593f`) every switching test passes; 6 tests fail there only on diagnostics (origin classes, `group_unavailable`, per-group DTO) and on the event-loop check of the listeners.

Phase J (2026-11-27): `tests/test_light_manual_override_lifecycle.py` runs the real integration with `PushLight`, a push device that reports its state after the call (the Context is assigned by Home Assistant, never by the test). It covers J01–J28 where a deterministic test is possible, including a cold-started GlobalEntry with a Meta Area and a real nested native light group. On unchanged RC.4 code 3 of its 18 tests fail (panel trace reasons and the two override origin traces); every light switching test passes on RC.4. The restart cases "occupied before the restart" are not in the suite: their outcome depends on a thread race (about 1 in 5 runs keeps the stored override), see [DECISIONS.md](DECISIONS.md). Do not run that file with `-p no:logging`; other files then fail on `caplog`.

## Runtime state in tests

Tests read and prepare the per-entry runtime through `tests/runtime_helpers.py` (`runtime_area`,
`runtime_areas`, `areas_by_id`, `runtime_area_by_id`, `has_runtime`, `install_runtime`,
`clear_runtimes`, `mark_failed_unload`) and do not touch `entry.runtime_data` themselves.
The runtime lives on the config entry, so `install_runtime` needs an entry that Home Assistant
knows (a string creates and adds a `MockConfigEntry`): the production iterator walks
`hass.config_entries`, not a map. `clear_runtimes` removes the runtime of every entry.

Direct access stays on purpose in `tests/test_runtime_accessors.py`, `tests/test_runtime_helpers.py`
and `tests/test_runtime_data_lifecycle.py`, because they verify the accessors, the helpers and the
setup, rollback and unload lifecycle. The lifecycle file injects failures at the points P1 to P7 of
the design (listener registration, platform discovery, initialisation, forward, final steps),
cancellation, failed cleanup steps and `FAILED_UNLOAD`, and asserts the results that can be seen:
the runtime, the Areas the iterators list, bus listeners, entities, stores and the change signal.
`tests/test_runtime_registry_during_setup.py` changes the entity, device and Area registry at three points of a running setup (before the first Area initialises, before and after the platform forward), once with a successful and once with a failing setup, and covers a partial platform forward. `tests/test_light_all_group_fcfs.py` pins the first-come-first-served behaviour of two Areas that share a lamp, including the ALL group.

## Supported installation base in tests (Phase 16)

- Tests never create entries of earlier formats, except `tests/test_legacy_entry_rejection.py`, which checks the refusal: single-Area entries (1.1, 2.8, 2.12) and an older GlobalEntry end in a migration error, stay unchanged and leave the registries untouched; the user flow never replaces an existing entry; a fresh install creates the 3.12 structure and offers no options flow.
- `tests/helpers.py` builds one GlobalEntry for several Areas (`global_config_entry(*area_configs, global_options=...)`; a `global_options` key inside an Area configuration moves to the entry). Operations on "one Area" act on the entry: a reload rebuilds all Areas, `async_delete_area` removes one. Light priority tests merge their per-Area entries through `merged_entry` in `tests/test_light_ownership_runtime.py`.
- Access to the configuration of several Areas (right Area, isolation, missing ids, invalid values, reload, stable registry identity, lifecycle adoption, no cross-Area effect): `tests/test_global_entry_configuration_access.py`; runtime accessors: `tests/test_runtime_accessors.py`.
- Removed with the code they tested: `test_migration*.py`, `test_area_options_migration.py`, `test_config_flow_paths.py`, `test_light_ownership_options.py`, `test_presence_evaluation_diagnostics.py`, `test_config_entry_version_boundary.py`, and the options flow, migration and legacy-entry tests inside other files.
- Home Assistant 2026.8.0 (`ha-min`) and 2026.10.4 (`ha-stable`) run the same suite.
