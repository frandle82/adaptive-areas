#!/usr/bin/env python3
"""Write the GitHub release of a stable version (draft or publication).

The text is the changelog section of the version; nothing is generated from pull requests.
Only an unpublished draft is ever changed: if the version is already published, nothing is
written. A draft creates no tag. Publishing creates the release and its tag at the given commit
and needs the environment `release` with a required reviewer (`environment`).

`scripts/release_guard.py check` must have passed before this script runs.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_guard  # noqa: E402 (needs the path line above)
import set_version  # noqa: E402

ENVIRONMENT = "release"


def gh_api(method: str, path: str, payload: dict | None = None):
    """Call one GitHub API path with the gh CLI and return the decoded answer."""
    command = ["gh", "api", "--method", method, path]
    if payload is not None:
        command += ["--input", "-"]
    done = subprocess.run(
        command, input=None if payload is None else json.dumps(payload), check=True, capture_output=True, text=True
    )
    return json.loads(done.stdout)


def environment_problems(repo: str, api=gh_api) -> list[str]:
    """Require that publishing waits for a person: fail closed if this cannot be proven."""
    try:
        environment = api("GET", f"repos/{repo}/environments/{ENVIRONMENT}")
        reviewers = any(
            rule.get("type") == "required_reviewers" and rule.get("reviewers")
            for rule in environment["protection_rules"]
        )
    except Exception as error:  # noqa: BLE001 - not proven means not protected
        return [f"the environment '{ENVIRONMENT}' could not be checked ({type(error).__name__})"]
    if not reviewers:
        return [f"the environment '{ENVIRONMENT}' has no required reviewer (repository settings)"]
    return []


def releases(repo: str, api=gh_api) -> list[dict]:
    """Return every release of the repository, drafts included."""
    found: list[dict] = []
    for page in range(1, 100):
        batch = api("GET", f"repos/{repo}/releases?per_page=100&page={page}")
        found.extend(batch)
        if len(batch) < 100:
            return found
    raise RuntimeError("too many releases to list")


def write(repo: str, version: str, sha: str, notes: str, publish: bool, api=gh_api) -> tuple[list[str], str]:
    """Create or update the draft of a version, or publish it; return (problems, URL)."""
    invalid = set_version.validate(version)
    if invalid:
        return [invalid], ""
    if len(sha) != 40:
        return ["the release needs the full commit SHA"], ""
    if not notes.strip():
        return [f"there are no release notes for {version}"], ""
    same = [r for r in releases(repo, api) if version in (r.get("tag_name"), r.get("name"))]
    if any(not r["draft"] for r in same):
        return [f"the release {version} is already published; it is not changed"], ""
    if len(same) > 1:
        return [f"there are {len(same)} drafts for {version}; keep one"], ""
    payload = {
        "tag_name": version,
        "name": version,
        "target_commitish": sha,
        "body": notes,
        "draft": not publish,
        "prerelease": False,
        "make_latest": "true" if publish else "false",
    }
    if same:
        answer = api("PATCH", f"repos/{repo}/releases/{same[0]['id']}", payload)
    else:
        answer = api("POST", f"repos/{repo}/releases", payload)
    return [], answer["html_url"]


def main(argv: list[str] | None = None, api=gh_api) -> int:
    """Run one step; print the problems and fail if there are any."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("environment", "draft", "publish"):
        command = sub.add_parser(name)
        command.add_argument("--repo", required=True)
        if name != "environment":
            command.add_argument("--version", required=True)
            command.add_argument("--sha", required=True)
    args = parser.parse_args(argv)

    url = ""
    if args.command == "environment":
        problems = environment_problems(args.repo, api)
    else:
        publish = args.command == "publish"
        problems = environment_problems(args.repo, api) if publish else []
        if not problems:
            notes = release_guard.release_notes(args.version)
            problems, url = write(args.repo, args.version, args.sha, notes, publish, api)
    for problem in problems:
        print(f"PROBLEM: {problem}", file=sys.stderr)
    if url:
        print(f"url={url}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
