"""Path-aware CI: which checks a change needs (scripts/ci_changes.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "ci_changes", ROOT / "scripts" / "ci_changes.py"
)
ci = importlib.util.module_from_spec(SPEC)
sys.modules["ci_changes"] = ci
SPEC.loader.exec_module(ci)

# The directory name is spelled in pieces: this file must stay free of Home Assistant markers.
CC = "custom" + "_components/adaptive_areas/"


def decide(*files: str, **kwargs):
    """Classify files; test files are read from the real repository."""
    return ci.classify(list(files), **kwargs)


def required(result: dict) -> set[str]:
    """Return the names of the checks that are required."""
    return {name for name in ci.FLAGS if result[name] not in (False, [])}


def suite(*files: str, **kwargs) -> bool:
    """Return whether the full stable suite is required."""
    return decide(*files, **kwargs)["suite"] is True


# The ten representative changes of the order.
def test_only_readme_runs_only_the_docs_check() -> None:
    """Only README changed."""
    assert required(decide("README.md")) == {"docs"}


def test_only_graphify_artifacts_run_only_the_graphify_checks() -> None:
    """Only graphify-out/ changed."""
    assert required(decide("graphify-out/graph.html", "graphify-out/graph.json")) == {
        "graphify"
    }


def test_graphify_script_runs_graphify_checks_without_integration() -> None:
    """Graphify script changed."""
    result = decide("scripts/graphify_snapshot.py")
    assert required(result) == {"graphify"}
    assert result["integration"] is False


def test_only_workflows_run_workflow_checks() -> None:
    """Only .github/workflows changed."""
    assert required(decide(".github/workflows/ci.yml")) == {"workflows"}


def test_standalone_test_file_runs_no_integration() -> None:
    """A Python test file that needs no Home Assistant."""
    result = decide("tests/test_ci_changes.py")
    assert required(result) == {"tests_standalone"}
    assert result["tests_standalone"] == ["tests/test_ci_changes.py"]


def test_test_file_with_home_assistant_runs_only_that_file() -> None:
    """A test file that needs the harness is run alone, not with the whole suite."""
    result = decide("tests/test_light_priority.py")
    assert result["integration"] is False
    assert result["tests_ha"] == ["tests/test_light_priority.py"]
    assert "hassfest" not in required(result)


@pytest.mark.parametrize(
    "path",
    [
        CC + "light.py",
        CC + "translations/de.json",
        CC + "manifest.json",
        CC + "frontend/adaptive-areas-panel.js",
        CC + "strings.json",
        CC + "helpers/new_module.py",
    ],
)
def test_any_integration_file_requires_the_full_suite(path: str) -> None:
    """Python, translation, manifest and frontend files inside the integration directory."""
    result = decide(path)
    assert result["integration"] is True
    assert {"hacs", "hassfest"} <= required(result)


def test_integration_frontend_also_requires_the_browser_harness() -> None:
    """Frontend files inside the integration need the matching frontend tests."""
    assert decide(CC + "frontend/aa-entity-picker.js")["frontend"] is True
    assert decide(CC + "light.py")["frontend"] is False


def test_mixed_pull_request_requires_the_full_suite() -> None:
    """One integration file is enough, whatever else changed."""
    result = decide(
        "README.md",
        "graphify-out/graph.json",
        CC + "const.py",
        "tests/test_light_priority.py",
    )
    assert result["integration"] is True
    assert {"docs", "graphify", "integration"} <= required(result)


@pytest.mark.parametrize(
    "path",
    [
        "tox.ini",
        "requirements-test.txt",
        "requirements.txt",
        "setup.cfg",
        "pyproject.toml",
    ],
)
def test_environment_and_coverage_configuration_requires_the_full_suite(
    path: str,
) -> None:
    """A collected test list does not prove a working environment: run the suite."""
    result = decide(path)
    assert result["suite"] is True and result["integration"] is False
    assert result["hassfest"] is False and "suite" in required(result)


@pytest.mark.parametrize(
    "path",
    ["tests/conftest.py", "tests/helpers.py", "tests/const.py", "tests/mocks.py"],
)
def test_central_test_infrastructure_requires_the_full_suite(path: str) -> None:
    """Conftest and the helpers that many tests import decide what every test means."""
    result = decide(path)
    assert result["suite"] is True and result["integration"] is False


def test_central_files_follow_real_usage() -> None:
    """The list is derived from imports, so a rarely used helper is not central."""
    central = ci.central_test_files(ROOT / "tests")
    assert {"tests/conftest.py", "tests/helpers.py", "tests/const.py"} <= central
    assert (
        "tests/service_faults.py" not in central
        and "tests/aggregate_rules.py" not in central
    )


def test_rarely_used_helper_runs_only_the_tests_that_import_it() -> None:
    """A helper with few users is not a reason for the full suite."""
    result = decide("tests/service_faults.py")
    assert result["suite"] is False
    assert result["tests_ha"] and all(
        path.startswith("tests/test_") for path in result["tests_ha"]
    )


def test_integration_change_requires_the_graphify_snapshot_check() -> None:
    """Product code changes must come with a fresh snapshot."""
    assert decide(CC + "light.py")["graphify"] is True
    assert decide(CC + "translations/en.json")["graphify"] is True


def test_manifest_only_change_has_no_exemption() -> None:
    """A version bump is product code: it needs the suite like any other change."""
    assert decide(CC + "manifest.json")["suite"] is True


def test_full_request_requires_everything_but_the_bookkeeping_flags() -> None:
    """Weekly, manual and release runs run all checks."""
    result = decide(full=True)
    assert (
        result["integration"] is True
        and result["docs"] is True
        and result["graphify"] is True
    )


def test_empty_change_requires_no_extra_check() -> None:
    """Nothing changed: only the always-on lint remains."""
    assert required(decide()) == set()


def test_other_repository_files_need_no_check_of_their_own() -> None:
    """Assets do not start a validation."""
    assert required(decide("assets/logo.png")) == set()


def test_root_license_runs_the_standalone_tests() -> None:
    """The packaged copy must be compared whenever the root licence changes."""
    assert required(decide("LICENSE")) == {"tools"}


# Git scenarios: the pull request is judged against its base, not against its last commit.
def git(cwd: Path, *args: str) -> str:
    """Run git in a test repository."""
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.org",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.org",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=env
    ).stdout


def commit(repo: Path, name: str, text: str = "x") -> None:
    """Write one file and commit it."""
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + name, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"chore: {name}")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a repository with a main branch and one commit."""
    git(tmp_path, "init", "-q", "-b", "main")
    commit(tmp_path, "README.md")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def merge_commit(repo: Path, branch: str) -> None:
    """Check out the merge of the branch into main, as the pull_request event does."""
    git(repo, "checkout", "-q", "main")
    git(repo, "checkout", "-q", "--detach")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge pull request", branch)


def test_pull_request_is_judged_over_all_commits_not_the_last(repo: Path) -> None:
    """An integration change in the first commit still counts after a docs-only commit."""
    git(repo, "checkout", "-q", "-b", "feature")
    commit(repo, CC + "light.py")
    commit(repo, "README.md", "second")
    merge_commit(repo, "feature")
    files, _ = ci.changed_files("pull_request")
    assert ci.classify(files)["integration"] is True


def test_docs_only_pull_request_stays_light_after_a_new_commit(repo: Path) -> None:
    """A new commit on an open docs pull request does not start the suite."""
    git(repo, "checkout", "-q", "-b", "feature")
    commit(repo, "docs/a.md")
    commit(repo, "docs/b.md")
    merge_commit(repo, "feature")
    files, _ = ci.changed_files("pull_request")
    assert required(ci.classify(files)) == {"docs"}


def test_base_changes_on_main_do_not_count_as_pull_request_changes(repo: Path) -> None:
    """Integration commits that reached main after the branch point are not part of the PR."""
    git(repo, "checkout", "-q", "-b", "feature")
    commit(repo, "docs/a.md")
    git(repo, "checkout", "-q", "main")
    commit(
        repo, CC + "light.py"
    )  # lands on the base after the branch point (or a new base)
    merge_commit(repo, "feature")
    files, _ = ci.changed_files("pull_request")
    assert files == ["docs/a.md"]


def test_conflict_resolution_is_part_of_the_merge_diff(repo: Path) -> None:
    """A file touched on both sides is judged as changed by the pull request."""
    commit(repo, CC + "light.py", "base")
    git(repo, "checkout", "-q", "-b", "feature")
    commit(repo, CC + "light.py", "feature")
    git(repo, "checkout", "-q", "main")
    commit(repo, CC + "light.py", "main")
    git(repo, "checkout", "-q", "--detach")
    result = subprocess.run(
        ["git", "merge", "-q", "--no-commit", "feature"],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0  # a real conflict
    (repo / (CC + "light.py")).write_text("resolved", encoding="utf-8")
    git(repo, "add", "-A")
    git(
        repo,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.org",
        "commit",
        "-q",
        "-m",
        "Merge resolved",
    )
    files, _ = ci.changed_files("pull_request")
    assert CC + "light.py" in files


def test_squash_merge_push_is_judged_by_its_commit(repo: Path) -> None:
    """The squash commit on main carries the integration change that the pull request tested."""
    before = git(repo, "rev-parse", "HEAD").strip()
    commit(repo, CC + "light.py")
    files, _ = ci.changed_files("push", before)
    assert ci.classify(files)["integration"] is True
    commit(repo, "docs/x.md")
    files, _ = ci.changed_files("push", git(repo, "rev-parse", "HEAD~1").strip())
    assert required(ci.classify(files)) == {"docs"}


def test_unknown_range_is_unknown_and_fails_safe(
    repo: Path, capsys: pytest.CaptureFixture
) -> None:
    """If the changed files cannot be determined, every check is required."""
    assert ci.changed_files("push", "1" * 40) is None
    assert ci.main(["--event", "push", "--before", "1" * 40]) == 0
    assert "integration=true" in capsys.readouterr().out


def test_cli_prints_github_output_lines(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """The output is name=value lines and a full run requires the suite."""
    listing = tmp_path / "files.txt"
    listing.write_text("README.md\n", encoding="utf-8")
    ci.main(["--files", str(listing)])
    out = capsys.readouterr().out
    assert "docs=true" in out and "integration=false" in out
    ci.main(["--event", "schedule"])
    assert "integration=true" in capsys.readouterr().out


def test_merge_queue_is_judged_like_a_pull_request(repo: Path) -> None:
    """The merge group commit is a merge onto the base: its first parent is the base tip."""
    git(repo, "checkout", "-q", "-b", "queued")
    commit(repo, CC + "light.py")
    merge_commit(repo, "queued")
    files, _ = ci.changed_files("merge_group")
    assert ci.classify(files)["suite"] is True


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch", "workflow_call"])
def test_scheduled_manual_and_release_runs_are_full(
    event: str, capsys: pytest.CaptureFixture
) -> None:
    """Weekly, manual and release runs need no change detection."""
    ci.main(["--event", event])
    out = capsys.readouterr().out
    assert "suite=true" in out and "graphify=true" in out and "hassfest=true" in out


@pytest.mark.parametrize(
    "path", [CC + "light.py", CC + "runtime_data.py", "pyproject.toml", "tox.ini"]
)
def test_integration_code_and_type_configuration_require_the_type_check(
    path: str,
) -> None:
    """Mypy runs for product code and for the files that configure or install it."""
    assert decide(path)["typing"] is True


@pytest.mark.parametrize(
    "path",
    ["README.md", "docs/TESTING.md", "tests/test_light_priority.py", "scripts/commit"],
)
def test_documentation_tests_and_tools_need_no_type_check(path: str) -> None:
    """Changes outside the product code and its configuration do not run mypy."""
    assert decide(path)["typing"] is False


def test_a_full_run_includes_the_type_check() -> None:
    """An explicit full run enables every check."""
    assert decide(full=True)["typing"] is True


# Matrix of the compatibility gates: which checks a change needs.
SCANNER = "scripts/check_ha_imports.py"
SCANNER_TESTS = "tests/test_ha_compatibility.py"


def test_hacs_json_alone_runs_the_minimum_release_check_not_the_stable_suite() -> None:
    """The declared minimum release is verified; nothing else heavy runs."""
    result = decide("hacs.json")
    assert result["min_version"] is True and result["hacs"] is True
    assert result["suite"] is False and result["integration"] is False
    assert required(result) == {"hacs", "min_version"}


def test_scanner_alone_runs_its_regression_tests_not_the_suite() -> None:
    """A scanner change runs the scanner tests (targeted) and the developer tools."""
    result = decide(SCANNER)
    assert result["tests_ha"] == [SCANNER_TESTS]
    assert result["suite"] is False and result["min_version"] is False
    assert result["tools"] is True


def test_scanner_tests_alone_run_themselves() -> None:
    """A change to the scanner tests runs that file only."""
    result = decide(SCANNER_TESTS)
    assert result["tests_ha"] == [SCANNER_TESTS]
    assert result["suite"] is False


@pytest.mark.parametrize(
    "path",
    [CC + "light.py", "tox.ini", "requirements-test.txt", "pyproject.toml"],
)
def test_suite_changes_also_run_the_minimum_release(path: str) -> None:
    """Whatever runs the full suite runs it on the minimum release too."""
    result = decide(path)
    assert result["suite"] is True and result["min_version"] is True


def test_requirements_and_pyproject_run_the_typing_check() -> None:
    """Configuration files run mypy besides the suite."""
    assert decide("requirements-test.txt")["typing"] is True
    assert decide("pyproject.toml")["typing"] is True


@pytest.mark.parametrize(
    "path",
    ["README.md", "docs/TESTING.md", "CHANGELOG.md"],
)
def test_documentation_runs_no_suite_and_no_minimum_release(path: str) -> None:
    """Pure documentation needs only the documentation check."""
    result = decide(path)
    assert result["suite"] is False and result["min_version"] is False
    assert required(result) == {"docs"}


def test_graphify_snapshot_runs_only_the_graphify_check() -> None:
    """A snapshot refresh runs the consistency check, not the suite."""
    result = decide("graphify-out/graph.json")
    assert required(result) == {"graphify"}


def test_a_full_run_includes_the_minimum_release() -> None:
    """Weekly, manual and release runs cover the minimum release."""
    assert decide(full=True)["min_version"] is True
