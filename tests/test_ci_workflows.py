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
    """The release job needs the verification and stays a manual workflow."""
    data = load("release.yml")
    assert set(data["triggers"]) == {"workflow_dispatch"}
    assert data["jobs"]["verify"]["uses"] == "./.github/workflows/ci.yml"
    assert data["jobs"]["release"]["needs"] == "verify"
    assert "verify_only" in data["triggers"]["workflow_dispatch"]["inputs"]
    assert "inputs.verify_only" in data["jobs"]["release"]["if"]
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert (
        "ref: ${{ github.sha }}" in text
    ), "release the commit that was verified, not a moving main"
    assert "ref: main" not in text
    assert (
        "HEAD:refs/heads/release/" in text and "HEAD:main" not in text
    ), "main is protected"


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
