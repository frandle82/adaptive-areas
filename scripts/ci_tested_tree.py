#!/usr/bin/env python3
"""Decide whether a commit on main was already tested as exactly this tree by its pull request.

A push to `main` after a squash merge may skip the full integration suite only when the evidence
is complete and consistent. A commit status alone is not trusted: anybody with write access can
create one. The evidence has to agree with data that only the workflow itself can produce:

1. the commit is the squash merge of a merged pull request into `main` (not a direct push);
2. the newest `ci/tested-tree` status of the pull request head is a success created by
   `github-actions[bot]`, and its description names exactly the tree of the pushed commit;
3. its link leads to a completed, successful run of `.github/workflows/ci.yml` for this
   repository, event `pull_request`, on exactly the head commit of the pull request;
4. that run's integration job and its final `CI result` job succeeded;
5. the check runs of the head commit from GitHub Actions confirm `CI result` and
   `Validate commits and PR title`.

Anything missing, failed, stale, contradictory or not retrievable means "not tested": the caller
then runs the full suite. The script only reads; it never writes.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys

BOT = "github-actions[bot]"
ACTIONS_APP_ID = 15368
WORKFLOW = ".github/workflows/ci.yml"
INTEGRATION_JOB = "Integration tests (stable) with coverage"
REQUIRED_CHECKS = ("CI result", "Validate commits and PR title")
CONTEXT = "ci/tested-tree"


def evaluate(repo: str, sha: str, tree: str, api) -> tuple[bool, str]:
    """Return (tested, reason). `api(path)` returns the decoded JSON of a GitHub API path."""
    try:
        return _evaluate(repo, sha, tree, api)
    except Exception as error:  # noqa: BLE001 - any failure means "not proven"
        return False, f"evidence could not be checked ({type(error).__name__}: {error})"


def _evaluate(repo: str, sha: str, tree: str, api) -> tuple[bool, str]:
    pulls = [
        pull
        for pull in api(f"repos/{repo}/commits/{sha}/pulls")
        if pull.get("merged_at")
        and pull["base"]["ref"] == "main"
        and pull.get("merge_commit_sha") == sha
    ]
    if len(pulls) != 1:
        return False, "not the squash merge of exactly one pull request into main (direct push?)"
    head = pulls[0]["head"]["sha"]
    if pulls[0]["head"]["repo"]["full_name"] != repo:
        return False, "pull request comes from a fork"

    statuses = [s for s in api(f"repos/{repo}/commits/{head}/statuses?per_page=100") if s["context"] == CONTEXT]
    if not statuses:
        return False, f"no {CONTEXT} status on the pull request head"
    latest = statuses[0]  # the API lists the newest first
    if latest["state"] != "success":
        return False, f"newest {CONTEXT} status is {latest['state']}"
    if latest["creator"]["login"] != BOT:
        return False, f"status was not created by {BOT}"
    if latest.get("description") != f"tree:{tree}":
        return False, "status names a different tree (base moved, conflict resolved or changed after the test)"
    match = re.search(rf"/{re.escape(repo)}/actions/runs/(\d+)$", latest.get("target_url") or "")
    if not match:
        return False, "status does not link to a workflow run of this repository"

    run = api(f"repos/{repo}/actions/runs/{match.group(1)}")
    problems = []
    if run["path"] != WORKFLOW:
        problems.append(f"run belongs to {run['path']}")
    if run["event"] != "pull_request":
        problems.append(f"run event is {run['event']}")
    if run["head_sha"] != head:
        problems.append("run tested a different head commit")
    if run["status"] != "completed" or run["conclusion"] != "success":
        problems.append(f"run is {run['status']}/{run['conclusion']}")
    if run["repository"]["full_name"] != repo or run["head_repository"]["full_name"] != repo:
        problems.append("run is not from this repository")
    if problems:
        return False, "; ".join(problems)

    jobs = {job["name"]: job["conclusion"] for job in api(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")["jobs"]}
    for name in (INTEGRATION_JOB, "CI result"):
        if jobs.get(name) != "success":
            return False, f"job '{name}' is {jobs.get(name)}"

    checks = {
        (check["name"], check["app"]["id"]): check["conclusion"]
        for check in api(f"repos/{repo}/commits/{head}/check-runs?per_page=100")["check_runs"]
    }
    for name in REQUIRED_CHECKS:
        if checks.get((name, ACTIONS_APP_ID)) != "success":
            return False, f"check run '{name}' of GitHub Actions is not successful on the head commit"
    return True, f"tree {tree} was tested by run {run['id']} on {head[:7]}"


def gh_api(path: str):
    """Read one GitHub API path with the gh CLI."""
    out = subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def main(argv: list[str] | None = None) -> int:
    """Print `already_tested=true|false` and the reason."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--tree", required=True)
    args = parser.parse_args(argv)
    tested, reason = evaluate(args.repo, args.sha, args.tree, gh_api)
    print(f"already_tested={str(tested).lower()}")
    print(f"reason={reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
