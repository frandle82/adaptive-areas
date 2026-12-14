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
import re
from pathlib import Path, PurePosixPath
import subprocess
import sys

INTEGRATION = "custom_components/"
INTEGRATION_FRONTEND = "/frontend/"

GRAPHIFY_PATHS = (
    "graphify-out/",
    "scripts/graphify_snapshot.py",
    "tests/test_graphify_html.py",
    "tests/frontend/graph-html.mjs",
)
# Files that define how the whole suite is installed, configured and measured. A change can alter
# what every test means (dependency versions, coverage rules, pytest options), so the full suite
# is the safety check; collecting the tests would not prove the environment works.
SUITE_CONFIG_FILES = (
    "tox.ini",
    "setup.cfg",
    "pyproject.toml",
    "pytest.ini",
    "requirements.txt",
    "requirements-test.txt",
)
# Always central test infrastructure, whatever imports it.
ALWAYS_CENTRAL = ("tests/conftest.py", "tests/__init__.py")
# A non-test module in tests/ is central when this many test files import it.
CENTRAL_IMPORTERS = 10
HACS_FILES = ("hacs.json",)
# `hacs.json` declares the minimum Home Assistant release; changing it must re-run the minimum
# release suite and the harness check even when nothing else changed.
MIN_VERSION_FILES = ("hacs.json",)
# The import scanner and its regression tests. The tests need Home Assistant (they resolve the
# integration imports), so a scanner change runs exactly this file, not the whole suite.
SCANNER_FILES = ("scripts/check_ha_imports.py",)
SCANNER_TESTS = ("tests/test_ha_compatibility.py",)
HA_MARKERS = ("homeassistant", "pytest_homeassistant", "custom_components", "from tests", "import tests", "from .")

# Every output name, in a fixed order. Booleans are printed as "true" or "false".
FLAGS = (
    "suite",  # full stable suite with coverage (integration, central test infrastructure, suite config)
    "integration",  # a file inside custom_components/ changed
    "min_version",  # suite on the minimum Home Assistant release (hacs.json) and its harness check
    "typing",  # mypy on the enforced modules (integration code, mypy configuration, dependencies)
    "frontend",  # browser harness for the panel
    "hacs",
    "hassfest",
    "docs",  # Markdown and link check
    "graphify",  # snapshot consistency and Graphify tests
    "workflows",  # workflow syntax and trigger logic
    "tools",  # developer tools and their tests
    "tests_standalone",  # changed test files that need no Home Assistant
    "tests_ha",  # changed test files that need the harness (run only those files)
)


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == prefix or path.startswith(prefix) for prefix in prefixes)


def _needs_home_assistant(text: str) -> bool:
    return any(marker in text for marker in HA_MARKERS)


def _imports(text: str, stem: str) -> bool:
    """Return whether a test module imports tests/<stem>.py."""
    return bool(
        re.search(rf"^\s*(?:from\s+(?:tests\.|\.)?{stem}\s+import|import\s+tests\.{stem}\b|from\s+tests\s+import\s+[^\n]*\b{stem}\b)", text, re.M)
    )


def central_test_files(tests_dir: Path = Path("tests")) -> set[str]:
    """Return the test infrastructure that every integration test depends on.

    conftest.py and the package marker always count. A helper module counts when at least
    CENTRAL_IMPORTERS test files import it or conftest.py does, so the list follows real usage
    instead of a guess.
    """
    central = set(ALWAYS_CENTRAL)
    if not tests_dir.is_dir():
        return central
    tests = {path: path.read_text(encoding="utf-8") for path in sorted(tests_dir.glob("test_*.py"))}
    conftest = tests_dir / "conftest.py"
    conftest_text = conftest.read_text(encoding="utf-8") if conftest.is_file() else ""
    for module in sorted(tests_dir.glob("*.py")):
        name = module.name
        if name.startswith("test_") or name in ("conftest.py", "__init__.py"):
            continue
        used = sum(_imports(text, module.stem) for text in tests.values())
        if used >= CENTRAL_IMPORTERS or _imports(conftest_text, module.stem):
            central.add(f"tests/{name}")
    return central


def importers(module: str, tests_dir: Path = Path("tests")) -> list[str]:
    """Return the test files that import tests/<module>.py (for a non-central helper)."""
    stem = Path(module).stem
    return sorted(
        path.as_posix()
        for path in tests_dir.glob("test_*.py")
        if _imports(path.read_text(encoding="utf-8"), stem)
    )


def classify(
    files: list[str],
    *,
    full: bool = False,
    read=lambda path: Path(path).read_text(encoding="utf-8"),
    central: set[str] | None = None,
) -> dict[str, object]:
    """Return the flags and the file lists for a set of changed files."""
    files = sorted({PurePosixPath(name).as_posix() for name in files if name})
    central = central_test_files() if central is None else central
    result: dict[str, object] = dict.fromkeys(FLAGS, False)
    result["tests_standalone"] = []
    result["tests_ha"] = []
    result["files"] = files
    result["reasons"] = []
    if full:
        for name in FLAGS:
            if isinstance(result[name], bool):
                result[name] = True
        result["full"] = True
        result["reasons"] = ["full run requested"]
        return result
    result["full"] = False

    reasons: list[str] = result["reasons"]  # type: ignore[assignment]
    for path in files:
        if path.startswith(INTEGRATION):
            result["integration"] = True
            result["typing"] = True
            result["suite"] = True
            reasons.append(f"{path}: file inside {INTEGRATION}")
            if INTEGRATION_FRONTEND in path:
                result["frontend"] = True
        elif path.startswith(".github/"):
            result["workflows"] = True
        elif _under(path, GRAPHIFY_PATHS):
            result["graphify"] = True
        elif path in SUITE_CONFIG_FILES:
            result["suite"] = True
            result["typing"] = True
            reasons.append(f"{path}: test environment or coverage configuration")
        elif path.endswith(".md") or path.startswith("docs/"):
            result["docs"] = True
        elif path.startswith("tests/frontend/"):
            result["frontend"] = True
        elif path.startswith("tests/"):
            name = PurePosixPath(path).name
            if path in central:
                result["suite"] = True
                reasons.append(f"{path}: central test infrastructure")
            elif name.startswith("test_") and name.endswith(".py"):
                try:
                    ha = _needs_home_assistant(read(path))
                except OSError:
                    continue  # a deleted test file has nothing to run
                result["tests_ha" if ha else "tests_standalone"].append(path)
            elif name.endswith(".py"):
                # A helper that few tests import: run those tests.
                result["tests_ha"].extend(importers(path))
        elif path.startswith("scripts/"):
            result["tools"] = True
            if path in SCANNER_FILES:
                result["tests_ha"].extend(SCANNER_TESTS)
                reasons.append(f"{path}: import scanner, its regression tests run")
        elif path in HACS_FILES:
            result["hacs"] = True
            if path in MIN_VERSION_FILES:
                result["min_version"] = True
                reasons.append(f"{path}: declared minimum Home Assistant release")
        elif path in (".pre-commit-config.yaml", ".gitignore"):
            result["tools"] = True
        elif path == "LICENSE":
            # The integration folder carries a copy; the standalone tests compare both.
            result["tools"] = True
        # Other repository files (assets, prototypes, ...) need no check of their own.
    if result["suite"]:
        result["min_version"] = True
    if result["integration"]:
        result["hacs"] = True
        result["hassfest"] = True
        # A change to the product code must come with a fresh snapshot (the snapshot hashes the
        # source files it describes).
        result["graphify"] = True
    result["tests_ha"] = sorted(set(result["tests_ha"]))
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
    if args.files:
        files = Path(args.files).read_text(encoding="utf-8").split()
    elif full:
        files = []
    else:
        found = changed_files(args.event, args.before)
        if found is None:
            files, full = [], True  # fail safe: unknown change, everything is required
        else:
            files, _ = found
    result = classify(files, full=full)
    for name in FLAGS:
        value = result[name]
        text = " ".join(value) if isinstance(value, list) else str(bool(value)).lower()
        print(f"{name}={text}")
    print(f"full={str(result['full']).lower()}")
    print("reasons=" + "; ".join(result["reasons"])[:300])
    print(f"changed_count={len(result['files'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
