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
    assert "needs.changes.outputs.integration == 'true'" in condition
    for name in ("targeted-tests", "environment-check"):
        assert "integration != 'true'" in jobs[name]["if"]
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


def test_beta_is_separate_and_never_hides_failures() -> None:
    """Beta compatibility runs on a schedule or by hand, not on pull requests, without continue-on-error."""
    path = ROOT / ".github" / "workflows" / "beta.yml"
    text = path.read_text(encoding="utf-8")
    triggers = load("beta.yml")["triggers"]
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert "continue-on-error" not in text
    assert "NOT TESTED" in text and "TEST FAILURE" in text
    assert "beta" not in (ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    ).lower().replace("beta.yml", "")


def test_release_is_gated_by_the_full_validation_and_never_automatic() -> None:
    """The release job needs the verification and stays a manual workflow."""
    data = load("release.yml")
    assert set(data["triggers"]) == {"workflow_dispatch"}
    assert data["jobs"]["verify"]["uses"] == "./.github/workflows/ci.yml"
    assert data["jobs"]["release"]["needs"] == "verify"


def test_old_duplicate_workflows_are_gone() -> None:
    """The former per-concern workflows no longer run on every pull request and push."""
    names = {path.name for path in WORKFLOWS}
    assert "pytest.yml" not in names and "lint.yml" not in names
    triggers = load("validation.yaml")["triggers"]
    assert set(triggers) == {"workflow_dispatch", "schedule"}
