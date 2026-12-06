"""The evidence that lets a push to main skip the full suite (scripts/ci_tested_tree.py)."""

from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "ci_tested_tree", ROOT / "scripts" / "ci_tested_tree.py"
)
evidence = importlib.util.module_from_spec(SPEC)
sys.modules["ci_tested_tree"] = evidence
SPEC.loader.exec_module(evidence)

REPO = "owner/repo"
SHA = "a" * 40  # the squash commit on main
HEAD = "b" * 40  # head of the pull request
TREE = "c" * 40
RUN = 4711


def world() -> dict:
    """Return the API answers for a correctly tested and squash merged pull request."""
    return {
        f"repos/{REPO}/commits/{SHA}/pulls": [
            {
                "merged_at": "2026-12-06T10:00:00Z",
                "merge_commit_sha": SHA,
                "base": {"ref": "main"},
                "head": {"sha": HEAD, "repo": {"full_name": REPO}},
            }
        ],
        f"repos/{REPO}/commits/{HEAD}/statuses?per_page=100": [
            {
                "context": "ci/tested-tree",
                "state": "success",
                "description": f"tree:{TREE}",
                "target_url": f"https://github.com/{REPO}/actions/runs/{RUN}",
                "creator": {"login": "github-actions[bot]"},
            }
        ],
        f"repos/{REPO}/actions/runs/{RUN}": {
            "id": RUN,
            "path": ".github/workflows/ci.yml",
            "event": "pull_request",
            "head_sha": HEAD,
            "status": "completed",
            "conclusion": "success",
            "repository": {"full_name": REPO},
            "head_repository": {"full_name": REPO},
        },
        f"repos/{REPO}/actions/runs/{RUN}/jobs?per_page=100": {
            "jobs": [
                {
                    "name": "Integration tests (stable) with coverage",
                    "conclusion": "success",
                },
                {"name": "CI result", "conclusion": "success"},
            ]
        },
        f"repos/{REPO}/commits/{HEAD}/check-runs?per_page=100": {
            "check_runs": [
                {"name": "CI result", "app": {"id": 15368}, "conclusion": "success"},
                {
                    "name": "Validate commits and PR title",
                    "app": {"id": 15368},
                    "conclusion": "success",
                },
            ]
        },
    }


def check(data: dict, tree: str = TREE) -> tuple[bool, str]:
    """Evaluate the evidence against a fake API."""

    def api(path: str):
        if path not in data:
            raise KeyError(path)
        return data[path]

    return evidence.evaluate(REPO, SHA, tree, api)


def test_complete_evidence_is_accepted() -> None:
    """Merged PR, matching tree, successful run and jobs, matching check runs."""
    tested, reason = check(world())
    assert tested, reason


def mutate(change) -> dict:
    """Return the valid world after one change."""
    data = copy.deepcopy(world())
    change(data)
    return data


PULLS = f"repos/{REPO}/commits/{SHA}/pulls"
STATUSES = f"repos/{REPO}/commits/{HEAD}/statuses?per_page=100"
RUN_PATH = f"repos/{REPO}/actions/runs/{RUN}"
JOBS = f"repos/{REPO}/actions/runs/{RUN}/jobs?per_page=100"
CHECKS = f"repos/{REPO}/commits/{HEAD}/check-runs?per_page=100"

REJECTED = {
    "direct push without a pull request": lambda d: d.update({PULLS: []}),
    "pull request not merged": lambda d: d[PULLS][0].update(merged_at=None),
    "merge commit is another commit": lambda d: d[PULLS][0].update(
        merge_commit_sha="d" * 40
    ),
    "pull request targets another branch": lambda d: d[PULLS][0]["base"].update(
        ref="release"
    ),
    "pull request from a fork": lambda d: d[PULLS][0]["head"]["repo"].update(
        full_name="other/repo"
    ),
    "no tested-tree status": lambda d: d.update({STATUSES: []}),
    "status not successful": lambda d: d[STATUSES][0].update(state="failure"),
    "status by a person": lambda d: d[STATUSES][0]["creator"].update(login="somebody"),
    "status names another tree": lambda d: d[STATUSES][0].update(
        description="tree:" + "e" * 40
    ),
    "status without a run link": lambda d: d[STATUSES][0].update(target_url=""),
    "status links to another repository": lambda d: d[STATUSES][0].update(
        target_url=f"https://github.com/other/repo/actions/runs/{RUN}"
    ),
    "run of another workflow": lambda d: d[RUN_PATH].update(
        path=".github/workflows/beta.yml"
    ),
    "run of another event": lambda d: d[RUN_PATH].update(event="workflow_dispatch"),
    "run tested another head": lambda d: d[RUN_PATH].update(head_sha="f" * 40),
    "run not finished": lambda d: d[RUN_PATH].update(
        status="in_progress", conclusion=None
    ),
    "run failed": lambda d: d[RUN_PATH].update(conclusion="failure"),
    "run from a fork": lambda d: d[RUN_PATH]["head_repository"].update(
        full_name="other/repo"
    ),
    "integration job failed": lambda d: d[JOBS]["jobs"][0].update(conclusion="failure"),
    "integration job skipped": lambda d: d[JOBS]["jobs"][0].update(
        conclusion="skipped"
    ),
    "integration job missing": lambda d: d[JOBS]["jobs"].pop(0),
    "final job not successful": lambda d: d[JOBS]["jobs"][1].update(
        conclusion="cancelled"
    ),
    "required check run failed": lambda d: d[CHECKS]["check_runs"][1].update(
        conclusion="failure"
    ),
    "required check run from another app": lambda d: d[CHECKS]["check_runs"][0][
        "app"
    ].update(id=1),
    "required check run missing": lambda d: d[CHECKS]["check_runs"].pop(0),
}


@pytest.mark.parametrize("name", sorted(REJECTED))
def test_incomplete_or_contradictory_evidence_is_rejected(name: str) -> None:
    """Every defect means "not tested": the full suite must run."""
    tested, reason = check(mutate(REJECTED[name]))
    assert not tested and reason


def test_newest_status_wins_over_an_older_success() -> None:
    """A later failed status for the same context cancels an earlier success."""
    data = world()
    older = copy.deepcopy(data[STATUSES][0])
    data[STATUSES].insert(0, {**older, "state": "failure"})
    assert check(data)[0] is False


def test_a_changed_tree_is_rejected_for_every_cause() -> None:
    """Base moved, conflict resolved or commit added after the test all change the tree."""
    assert check(world(), tree="1" * 40)[0] is False


def test_unreachable_api_means_not_tested() -> None:
    """The fail-safe: any API error counts as unproven."""
    data = world()
    del data[RUN_PATH]
    tested, reason = check(data)
    assert not tested and "could not be checked" in reason
