"""Structure and trigger logic of the GitHub workflows (syntax and safety rules)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))


def load(name: str) -> dict:
    """Load one workflow; PyYAML reads the key `on` as True."""
    data = yaml.safe_load(
        (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
    )
    data["triggers"] = data.pop(True, data.get("on"))
    return data


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_every_workflow_parses_and_declares_permissions(path: Path) -> None:
    """Valid YAML with jobs and explicit minimal permissions."""
    data = load(path.name)
    assert data["jobs"]
    assert "permissions" in data, "workflow-level permissions must be explicit"


def test_only_the_label_workflow_uses_pull_request_target() -> None:
    """pull_request_target runs with a write token: only the autolabeler, which checks out nothing."""
    for path in WORKFLOWS:
        text = path.read_text(encoding="utf-8")
        if "pull_request_target" in text:
            assert path.name == "draft-release.yaml"
            assert "actions/checkout" not in text


def test_ci_triggers_and_final_gate() -> None:
    """CI runs on every pull request (no path filter) and ends in one always-reported job."""
    data = load("ci.yml")
    triggers = data["triggers"]
    assert {
        "pull_request",
        "push",
        "schedule",
        "workflow_dispatch",
        "workflow_call",
    } <= set(triggers)
    assert (
        "paths" not in triggers["pull_request"]
        and "paths-ignore" not in triggers["pull_request"]
    )
    assert "paths" not in triggers["push"]
    result = data["jobs"]["result"]
    assert result["name"] == "CI result" and result["if"].strip() == "${{ always() }}"
    assert set(result["needs"]) == set(data["jobs"]) - {"result"}


def test_integration_suite_runs_only_for_integration_changes() -> None:
    """The full suite depends on the integration flag, never on the event alone."""
    jobs = load("ci.yml")["jobs"]
    condition = jobs["integration-tests"]["if"]
    assert "outputs.suite == 'true'" in condition
    assert "outputs.suite != 'true'" in jobs["targeted-tests"]["if"]
    assert (
        "environment-check" not in jobs
    ), "dependency changes run the suite, not only a collection"
    for name in ("docs", "graphify", "frontend-tests", "hassfest", "hacs"):
        assert "needs.changes.outputs" in jobs[name]["if"]


def test_tested_tree_status_needs_the_write_permission_only_on_the_gate() -> None:
    """Only the gate job may write commit statuses."""
    jobs = load("ci.yml")["jobs"]
    writers = [
        name
        for name, job in jobs.items()
        if job.get("permissions", {}).get("statuses") == "write"
    ]
    assert writers == ["result"]


def test_push_path_trusts_only_verified_evidence() -> None:
    """The push job verifies the evidence with the script and reads, never writes."""
    job = load("ci.yml")["jobs"]["tested-state"]
    assert "push" in job["if"] and "outputs.suite" in job["if"]
    assert (
        job["permissions"].get("statuses") == "read"
        and "write" not in job["permissions"].values()
    )
    assert "scripts/ci_tested_tree.py" in str(job["steps"])


def test_the_recorded_status_links_to_its_run() -> None:
    """The status carries the run URL that the verification follows."""
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "target_url" in text and "ci/tested-tree" in text


def test_graphify_failure_explains_the_repair_and_ci_does_not_repair() -> None:
    """A stale snapshot fails with instructions; nothing is regenerated or committed in CI."""
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "graphify_snapshot.py --check" in text and "CI never repairs it" in text
    assert "git push" not in text and "git commit" not in text


def test_beta_is_separate_and_never_hides_failures() -> None:
    """Beta compatibility runs on a schedule or by hand, not on pull requests, without continue-on-error."""
    path = ROOT / ".github" / "workflows" / "beta.yml"
    text = path.read_text(encoding="utf-8")
    triggers = load("beta.yml")["triggers"]
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert "continue-on-error" not in text
    assert "NOT TESTED" in text and "TEST FAILURE" in text and "PASSED" in text
    # The annotation goes to the log (stdout), not into the summary file.
    assert 'echo "::error title=Beta NOT TESTED' in text and "NOT TESTED::" in text
    assert "beta" not in (ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    ).lower().replace("beta.yml", "")


def test_release_is_gated_by_the_full_validation_and_never_automatic() -> None:
    """Publishing is manual, checks the commit, verifies it fresh and never commits."""
    data = load("release.yml")
    assert set(data["triggers"]) == {"workflow_dispatch"}
    inputs = data["triggers"]["workflow_dispatch"]["inputs"]
    assert {"version", "release_type", "expected_sha", "verify_only"} <= set(inputs)
    assert data["jobs"]["verify"]["uses"] == "./.github/workflows/ci.yml"
    assert data["jobs"]["verify"]["needs"] == "guard"
    assert data["jobs"]["release"]["needs"] == ["guard", "verify"]
    assert "inputs.verify_only" in data["jobs"]["release"]["if"]
    assert data["jobs"]["release"]["permissions"] == {"contents": "write"}
    assert data["permissions"] == {"contents": "read"}
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert (
        "ref: ${{ github.sha }}" in text
    ), "release the verified commit, not a moving main"
    assert "ref: main" not in text
    assert "release_guard.py check" in text and "--require-expected" in text
    assert (
        "release_guard.py tag-check" in text
    ), "the tag must point to the released commit"
    for forbidden in (
        "git commit",
        "git push origin HEAD",
        "set_version",
        "--force",
        "-f origin",
    ):
        assert forbidden not in text, f"the release workflow must not use {forbidden}"


def test_prepare_workflow_only_creates_the_release_branch() -> None:
    """Preparing never publishes: no tag, no release, no push to main."""
    data = load("release-prepare.yml")
    assert set(data["triggers"]) == {"workflow_dispatch"}
    inputs = data["triggers"]["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"version", "release_type", "dry_run"}
    assert (
        inputs["dry_run"]["type"] == "boolean" and inputs["dry_run"]["default"] is False
    )
    assert data["permissions"] == {"contents": "read"}
    text = (ROOT / ".github" / "workflows" / "release-prepare.yml").read_text(
        encoding="utf-8"
    )
    assert "release_guard.py prepare" in text and "--push" in text
    for forbidden in (
        "release-drafter",
        "gh release",
        "git tag",
        "HEAD:main",
        "--force",
        "pull_request",
    ):
        assert forbidden not in text, f"the prepare workflow must not use {forbidden}"


def test_dry_run_job_cannot_write_and_uses_the_same_script() -> None:
    """The dry run reads only, is exclusive with the real job and calls the shared guard."""
    jobs = load("release-prepare.yml")["jobs"]
    assert jobs["dry-run"]["permissions"] == {"contents": "read"}
    assert jobs["prepare"]["permissions"] == {"contents": "write"}
    assert (
        "inputs.dry_run" in jobs["dry-run"]["if"]
        and "!inputs.dry_run" in jobs["prepare"]["if"]
    )
    dry = "\n".join(step.get("run", "") for step in jobs["dry-run"]["steps"])
    real = "\n".join(step.get("run", "") for step in jobs["prepare"]["steps"])
    assert (
        "release_guard.py prepare" in dry and "--dry-run" in dry and "--push" not in dry
    )
    assert (
        "release_guard.py prepare" in real
        and "--push" in real
        and "--dry-run" not in real
    )
    assert "git push" not in dry and "git commit" not in dry


def test_pipes_into_the_output_file_keep_the_exit_code() -> None:
    """A failing guard must fail its step, also when its output is piped to tee."""
    for name in ("release.yml", "release-prepare.yml"):
        for line_number, line in enumerate(
            (ROOT / ".github" / "workflows" / name)
            .read_text(encoding="utf-8")
            .splitlines()
        ):
            if "| tee" in line:
                text = (ROOT / ".github" / "workflows" / name).read_text(
                    encoding="utf-8"
                )
                assert (
                    "set -o pipefail" in text
                ), f"{name}:{line_number + 1} pipes without pipefail"


def test_old_duplicate_workflows_are_gone() -> None:
    """The former per-concern workflows no longer run on every pull request and push."""
    names = {path.name for path in WORKFLOWS}
    assert "pytest.yml" not in names and "lint.yml" not in names
    triggers = load("validation.yaml")["triggers"]
    assert set(triggers) == {"workflow_dispatch", "schedule"}


def test_release_gate_grants_every_permission_the_called_workflow_uses() -> None:
    """A reusable workflow cannot exceed its caller: otherwise the run fails at startup."""
    ranks = {"none": 0, "read": 1, "write": 2}
    granted = load("release.yml")["jobs"]["verify"]["permissions"]
    called = load("ci.yml")
    needed = {}
    for job in called["jobs"].values():
        for scope, level in (job.get("permissions") or called["permissions"]).items():
            needed[scope] = max(needed.get(scope, "none"), level, key=ranks.get)
    for scope, level in needed.items():
        assert (
            ranks[granted.get(scope, "none")] >= ranks[level]
        ), f"verify must grant {scope}: {level}"


def test_minimum_release_job_follows_its_own_flag_and_is_judged() -> None:
    """The job runs on the min_version flag (hacs.json or any suite run) and CI result requires it."""
    data = load("ci.yml")
    job = data["jobs"]["min-version-tests"]
    assert "outputs.min_version == 'true'" in job["if"]
    assert "min-version-tests" in data["jobs"]["result"]["needs"]
    text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert (
        'judge "Integration tests (minimum Home Assistant)" "$(yes_if "$MIN_VERSION")"'
        in text
    )
    assert "MIN_VERSION: ${{ needs.changes.outputs.min_version }}" in text


def test_minimum_environment_checks_the_installed_release_against_hacs_json() -> None:
    """Tox -e ha-min fails when the installed release is not the declared minimum."""
    tox = (ROOT / "tox.ini").read_text(encoding="utf-8")
    assert "scripts/check_ha_imports.py --expect-minimum" in tox


def _judge(tmp_path: Path, **env: str) -> tuple[int, str]:
    """Run the real 'Judge the results' script of the CI result job."""
    import os
    import subprocess

    steps = load("ci.yml")["jobs"]["result"]["steps"]
    script = next(
        step["run"] for step in steps if step.get("name") == "Judge the results"
    )
    summary = tmp_path / "summary.md"
    base = {
        "CHANGES": "success",
        "TESTED_BY_PR": "",
        "SUITE": "false",
        "MIN_VERSION": "false",
        "INTEGRATION": "false",
        "FRONTEND": "false",
        "HASSFEST": "false",
        "HACS": "false",
        "DOCS": "false",
        "GRAPHIFY": "false",
        "TESTS_HA": "",
        "TOOLS": "false",
        "TESTS_STANDALONE": "",
        "WORKFLOWS": "false",
        "TYPING": "false",
        "R_LINT": "success",
        "R_TYPING": "skipped",
        "R_INTEGRATION": "skipped",
        "R_MIN_VERSION": "skipped",
        "R_TARGETED": "skipped",
        "R_FRONTEND": "skipped",
        "R_HASSFEST": "skipped",
        "R_HACS": "skipped",
        "R_DOCS": "skipped",
        "R_GRAPHIFY": "skipped",
        "R_TOOLS": "skipped",
    }
    base.update(env)
    done = subprocess.run(
        ["bash", "-c", script],
        env={**os.environ, **base, "GITHUB_STEP_SUMMARY": str(summary)},
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode, summary.read_text(encoding="utf-8")


def test_gate_passes_when_the_required_minimum_job_succeeded(tmp_path: Path) -> None:
    """hacs.json only: the minimum job and the HACS check ran and passed."""
    code, _ = _judge(
        tmp_path,
        MIN_VERSION="true",
        R_MIN_VERSION="success",
        HACS="true",
        R_HACS="success",
    )
    assert code == 0


def test_gate_fails_when_the_required_minimum_job_was_skipped(tmp_path: Path) -> None:
    """A required but skipped job is never a green result."""
    code, text = _judge(
        tmp_path,
        MIN_VERSION="true",
        R_MIN_VERSION="skipped",
        HACS="true",
        R_HACS="success",
    )
    assert code == 1 and "required but not run" in text


@pytest.mark.parametrize("result", ["failure", "cancelled"])
def test_gate_fails_when_the_minimum_job_failed(tmp_path: Path, result: str) -> None:
    """A failing minimum-release run fails the whole result."""
    code, _ = _judge(tmp_path, MIN_VERSION="true", R_MIN_VERSION=result)
    assert code == 1


def test_gate_fails_when_a_required_scanner_test_run_is_missing(tmp_path: Path) -> None:
    """Scanner change: the targeted test run is required."""
    ok, _ = _judge(
        tmp_path, TESTS_HA="tests/test_ha_compatibility.py", R_TARGETED="success"
    )
    missing, _ = _judge(
        tmp_path, TESTS_HA="tests/test_ha_compatibility.py", R_TARGETED="skipped"
    )
    assert (ok, missing) == (0, 1)


def test_gate_fails_when_change_detection_failed(tmp_path: Path) -> None:
    """No detection, no green result."""
    code, _ = _judge(tmp_path, CHANGES="failure")
    assert code == 1
