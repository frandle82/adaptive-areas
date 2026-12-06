#!/usr/bin/env python3
"""Decide which CI checks a change needs (path-aware validation).

The rule that drives everything: the full Home Assistant integration suite runs only when a
file inside `custom_components/` changed (or when a full run is requested explicitly).
Everything else gets the checks that fit what changed. See `docs/TESTING.md`, "CI".

The changed files of a pull request are the files of the whole PR against its base, not of the
last commit: GitHub checks out the merge commit `refs/pull/N/merge` for `pull_request`, and
`HEAD^1` of that commit is the current tip of the base branch. Anything that cannot be
determined makes every check required (fail safe).

Usage in a workflow:

    python3 scripts/ci_changes.py --event "$GITHUB_EVENT_NAME" --full "$FULL" >> "$GITHUB_OUTPUT"

The script only prints `name=value` lines; it never writes anywhere else.
"""

from __future__ import annotations

import argparse
from pathlib import Path, PurePosixPath
import subprocess
import sys

INTEGRATION = "custom_components/"
INTEGRATION_FRONTEND = "/frontend/"
MANIFEST = "custom_components/adaptive_areas/manifest.json"

GRAPHIFY_PATHS = (
    "graphify-out/",
    "scripts/graphify_snapshot.py",
    "tests/test_graphify_html.py",
    "tests/frontend/graph-html.mjs",
)
# Files that define the test environment (dependencies, coverage, tox): they get an install and
# collection check, not the full suite.
ENVIRONMENT_FILES = (
    "tox.ini",
    "setup.cfg",
    "pyproject.toml",
    "requirements.txt",
    "requirements-test.txt",
)
HACS_FILES = ("hacs.json",)
HA_MARKERS = ("homeassistant", "pytest_homeassistant", "custom_components", "from tests", "import tests", "from .")

# Every output name, in a fixed order. Booleans are printed as "true" or "false".
FLAGS = (
    "integration",  # full stable suite with coverage
    "frontend",  # browser harness for the panel
    "hacs",
    "hassfest",
    "docs",  # Markdown and link check
    "graphify",  # snapshot consistency and Graphify tests
    "workflows",  # workflow syntax and trigger logic
    "tools",  # developer tools and their tests
    "environment",  # dependency or tox change: install and collect only
    "tests_standalone",  # changed test files that need no Home Assistant
    "tests_ha",  # changed test files that need the harness (run only those files)
    "shared_test_helper",  # conftest or helper changed: a full run is recommended
    "release_bump",  # nothing but the manifest version of a release commit
)


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == prefix or path.startswith(prefix) for prefix in prefixes)


def _needs_home_assistant(text: str) -> bool:
    return any(marker in text for marker in HA_MARKERS)


def classify(
    files: list[str],
    *,
    full: bool = False,
    subject: str = "",
    read=lambda path: Path(path).read_text(encoding="utf-8"),
) -> dict[str, object]:
    """Return the flags and the file lists for a set of changed files."""
    files = sorted({PurePosixPath(name).as_posix() for name in files if name})
    result: dict[str, object] = dict.fromkeys(FLAGS, False)
    result["tests_standalone"] = []
    result["tests_ha"] = []
    result["files"] = files
    if full:
        for name in FLAGS:
            if isinstance(result[name], bool):
                result[name] = name not in ("shared_test_helper", "release_bump")
        result["full"] = True
        return result
    result["full"] = False

    if files == [MANIFEST] and subject.startswith("chore(release):"):
        # The release workflow verifies the same state before it bumps the version.
        result["release_bump"] = True
        return result

    for path in files:
        graphify = _under(path, GRAPHIFY_PATHS)
        if path.startswith(INTEGRATION):
            result["integration"] = True
            if INTEGRATION_FRONTEND in path:
                result["frontend"] = True
        elif path.startswith(".github/"):
            result["workflows"] = True
        elif graphify:
            result["graphify"] = True
        elif path.endswith(".md") or path.startswith("docs/"):
            result["docs"] = True
        elif path.startswith("tests/frontend/"):
            result["frontend"] = True
        elif path.startswith("tests/"):
            name = PurePosixPath(path).name
            if name.startswith("test_") and name.endswith(".py"):
                try:
                    ha = _needs_home_assistant(read(path))
                except OSError:
                    ha = True  # deleted or unreadable: cannot be run, check the environment
                    result["environment"] = True
                    continue
                key = "tests_ha" if ha else "tests_standalone"
                result[key].append(path)
            else:
                result["shared_test_helper"] = True
        elif path.startswith("scripts/"):
            result["tools"] = True
        elif path in ENVIRONMENT_FILES:
            result["environment"] = True
        elif path in HACS_FILES:
            result["hacs"] = True
        elif path in (".pre-commit-config.yaml", ".gitignore"):
            result["tools"] = True
        # Other repository files (licence, assets, prototypes, ...) need no check of their own.
        if path in ENVIRONMENT_FILES:
            result["environment"] = True
    if result["integration"]:
        result["hacs"] = True
        result["hassfest"] = True
    return result


def standalone_tests(root: Path = Path("tests")) -> list[str]:
    """Return every test file that needs neither Home Assistant nor the shared fixtures."""
    return sorted(
        path.as_posix()
        for path in root.glob("test_*.py")
        if not _needs_home_assistant(path.read_text(encoding="utf-8"))
    )


def git(*args: str) -> str:
    """Return the output of one git command."""
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def changed_files(event: str, before: str = "") -> tuple[list[str], str] | None:
    """Return (files, head subject) of the change under test, or None if unknown."""
    try:
        subject = git("log", "-1", "--format=%s").strip()
        if event in ("pull_request", "pull_request_target", "merge_group"):
            # HEAD is the merge commit of the PR into its base; the first parent is the base tip.
            return git("diff", "--name-only", "HEAD^1", "HEAD").splitlines(), subject
        if event == "push" and before and set(before) != {"0"}:
            return git("diff", "--name-only", before, "HEAD").splitlines(), subject
        if event == "push":
            return git("diff", "--name-only", "HEAD^1", "HEAD").splitlines(), subject
    except subprocess.CalledProcessError:
        return None
    return None


def main(argv: list[str] | None = None) -> int:
    """Print the decision as `name=value` lines (GitHub output format)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", default="pull_request")
    parser.add_argument("--before", default="", help="previous tip of the branch (push events)")
    parser.add_argument("--full", default="", help="'true' requests every check")
    parser.add_argument("--standalone-tests", action="store_true", help="list tests that need no Home Assistant")
    parser.add_argument("--files", help="read changed files from this file instead of git")
    args = parser.parse_args(argv)
    if args.standalone_tests:
        print(" ".join(standalone_tests()))
        return 0

    full = args.full.lower() == "true" or args.event in ("schedule", "workflow_dispatch", "workflow_call")
    subject = ""
    if args.files:
        files = Path(args.files).read_text(encoding="utf-8").split()
    elif full:
        files = []
    else:
        found = changed_files(args.event, args.before)
        if found is None:
            files, full = [], True  # fail safe: unknown change, everything is required
        else:
            files, subject = found
    result = classify(files, full=full, subject=subject)
    for name in FLAGS:
        value = result[name]
        text = " ".join(value) if isinstance(value, list) else str(bool(value)).lower()
        print(f"{name}={text}")
    print(f"full={str(result['full']).lower()}")
    print(f"changed_count={len(result['files'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
