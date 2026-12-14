#!/usr/bin/env python3
"""Guards for the agent-controlled release process (prepare, check, tag-check).

Releases are made in two phases that never skip the protected `main`:

1. `prepare` (or `prepare --dry-run`, which only reports) creates the branch `release/<version>` with one commit that only changes the
   manifest version. A pull request (opened by the agent) integrates it into `main` through the
   normal checks and a squash merge. Nothing is published.
2. `check` runs before and inside the release workflow. It proves that the commit to release is
   the current tip of `main`, carries exactly the requested version, is the squash merge of the
   release pull request, and that no tag exists. For a publication it also requires the
   maintainer's confirmation. `tag-check` proves afterwards that the tag points to that commit
   and that the tagged manifest has the version.

Only stable versions are released. Every function only reads or, for `prepare`, creates one new branch. Nothing is overwritten,
forced or deleted. Problems are printed one per line and make the exit code 1.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import set_version  # noqa: E402 (needs the path line above)

MANIFEST = "custom_components/adaptive_areas/manifest.json"
CHANGELOG = "CHANGELOG.md"
BRANCH = "refs/heads/main"


def git(*args: str, check: bool = True) -> str:
    """Return the output of one git command."""
    return subprocess.run(["git", *args], check=check, capture_output=True, text=True).stdout.strip()


def remote_ref(remote: str, ref: str) -> str:
    """Return the commit a ref has on the remote, or an empty string."""
    peeled = git("ls-remote", remote, f"{ref}^{{}}", check=False)
    plain = git("ls-remote", remote, ref, check=False)
    line = (peeled or plain).splitlines()
    return line[0].split()[0] if line else ""


def manifest_version(commit: str = "HEAD") -> str:
    """Return the manifest version of a commit."""
    return json.loads(git("show", f"{commit}:{MANIFEST}"))["version"]


def precedence(version: str) -> tuple:
    """Return a sortable key following SemVer precedence (a prerelease sorts before its release)."""
    match = set_version.VERSION_PATTERN.fullmatch(version)
    core = tuple(int(match.group(part)) for part in ("major", "minor", "patch"))
    suffix = match.group("prerelease")
    if suffix is None:
        return (core, 1, ())
    # Numeric identifiers sort below alphanumeric ones and compare as numbers.
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in suffix.split("."))
    return (core, 0, parts)


def preflight(version: str, remote: str) -> dict:
    """Check every precondition of a preparation without changing anything.

    This is the single implementation behind the real preparation and the dry run. The result
    holds `problems` (what prevents the preparation), `passed` (the checks that succeeded) and
    the facts for the report.
    """
    info = {"version": version, "branch": f"release/{version}", "problems": [], "passed": []}
    problems, passed = info["problems"], info["passed"]

    def result(ok: bool, passed_text: str, problem: str) -> None:
        (passed if ok else problems).append(passed_text if ok else problem)

    invalid = set_version.validate(version)
    info["valid"] = invalid is None
    result(invalid is None, "version is valid", invalid or "")
    info["head"] = git("rev-parse", "HEAD")
    info["tip"] = remote_ref(remote, BRANCH)
    info["current"] = manifest_version()
    info["clean"] = not git("status", "--porcelain")
    info["head_current"] = info["head"] == info["tip"]
    info["tag_exists"] = bool(remote_ref(remote, f"refs/tags/{version}") or git("tag", "--list", version))
    info["branch_exists"] = bool(remote_ref(remote, f"refs/heads/release/{version}"))
    result(info["clean"], "working tree is clean", "the working tree is not clean")
    result(
        info["head_current"],
        f"HEAD is the tip of {remote}/main",
        f"HEAD {info['head'][:7]} is not the tip of {remote}/main ({info['tip'][:7] or 'unknown'})",
    )
    result(not info["tag_exists"], "no tag exists", f"the tag {version} already exists")
    result(not info["branch_exists"], "no release branch exists", f"the branch release/{version} already exists")
    if info["valid"]:
        if info["current"] == version:
            problems.append(f"the manifest on main already has version {version}")
        elif precedence(version) < precedence(info["current"]):
            problems.append(f"version {version} is lower than the manifest version {info['current']}")
        else:
            passed.append(f"version is newer than {info['current']}")
    info["files"] = [MANIFEST] if info["valid"] and info["current"] != version else []
    return info


def dry_run_report(info: dict) -> str:
    """Return the human-readable report of a preflight; it describes, it never acts."""
    yes_no = lambda flag: "YES" if flag else "NO"  # noqa: E731
    lines = [
        "Release preparation dry run",
        "",
        f"Requested version: {info['version']}",
        f"Current version: {info['current']}",
        "Base: main",
        f"Branch: {info['branch']}",
        "",
        f"Version validation: {'PASS' if info['valid'] else 'FAIL'}",
        f"Existing tag: {yes_no(info['tag_exists'])}",
        f"Existing branch: {yes_no(info['branch_exists'])}",
        f"Base HEAD: {'CURRENT' if info['head_current'] else 'STALE'} ({info['head'][:7]})",
        f"Working tree: {'CLEAN' if info['clean'] else 'DIRTY'}",
        f"Planned changes: {', '.join(Path(f).name for f in info['files']) or 'none'}",
        "",
        "Passed checks:",
        *[f"  - {text}" for text in info["passed"]],
        "Blocking problems:",
        *([f"  - {text}" for text in info["problems"]] or ["  - none"]),
        "",
        "Preparation possible: " + ("YES" if not info["problems"] else "NO"),
        "No branch created.",
        "No commit created.",
        "No tag created.",
        "No release published.",
    ]
    return "\n".join(lines)


def prepare(version: str, remote: str, push: bool, dry_run: bool = False) -> list[str]:
    """Create the release branch with the version commit; return the problems.

    With dry_run the same checks run and the report is printed, but nothing is written.
    """
    info = preflight(version, remote)
    if dry_run:
        print(dry_run_report(info))
        return info["problems"]
    if info["problems"]:
        return info["problems"]

    subprocess.run([sys.executable, str(Path(__file__).with_name("set_version.py")), version], check=True)
    if not git("status", "--porcelain", "--", MANIFEST):
        return ["setting the version changed nothing"]
    git("add", MANIFEST)
    git("commit", "-q", "-m", f"chore(release): {version}")
    if push:
        # A new ref only: the push fails if the branch appeared in the meantime.
        git("push", remote, f"HEAD:refs/heads/release/{version}")
    print(f"branch=release/{version}")
    print(f"commit={git('rev-parse', 'HEAD')}")
    return []


def confirmation(version: str) -> str:
    """Return the text the maintainer has to type to publish a version."""
    return f"publish {version}"


def approval(version: str, confirm: str, actor: str, owner: str) -> list[str]:
    """Require the explicit publish decision of the repository owner."""
    problems = []
    if confirm != confirmation(version):
        problems.append(f"publishing needs the confirmation {confirmation(version)!r}")
    if not owner or actor != owner:
        problems.append("only the repository owner may publish")
    return problems


def changelog_problems(version: str, text: str) -> list[str]:
    """Require one dated, filled section for the version and nothing left unreleased."""
    sections = re.split(r"^## ", text, flags=re.M)[1:]
    own = [s for s in sections if re.match(rf"{re.escape(version)}( |\n|$)", s)]
    if not own:
        return [f"{CHANGELOG} has no section for {version}"]
    problems = []
    if len(own) > 1:
        problems.append(f"{CHANGELOG} has more than one section for {version}")
    heading, _, body = own[0].partition("\n")
    if not re.fullmatch(rf"{re.escape(version)} - \d{{4}}-\d{{2}}-\d{{2}}", heading.strip()):
        problems.append(f"the {CHANGELOG} heading must be '## {version} - YYYY-MM-DD'")
    if not body.strip():
        problems.append(f"the {CHANGELOG} section for {version} is empty")
    for section in sections:
        heading, _, body = section.partition("\n")
        if heading.strip() == "Unreleased" and body.strip():
            problems.append(f"{CHANGELOG} still lists changes under 'Unreleased'")
    return problems


def release_notes(version: str, text: str | None = None) -> str:
    """Return the changelog section of a version, which is the text of its release."""
    text = Path(CHANGELOG).read_text(encoding="utf-8") if text is None else text
    for section in re.split(r"^## ", text, flags=re.M)[1:]:
        heading, _, body = section.partition("\n")
        if heading.split(" ")[0].strip() == version:
            return body.strip() + "\n"
    return ""


def check(version: str, remote: str, expect_sha: str, require_expected: bool) -> list[str]:
    """Prove that HEAD may be released as this version; return the problems."""
    invalid = set_version.validate(version)
    if invalid:
        return [invalid]
    problems = []
    head = git("rev-parse", "HEAD")
    tip = remote_ref(remote, BRANCH)
    if head != tip:
        problems.append(f"HEAD {head[:7]} is not the tip of main ({tip[:7] or 'unknown'}): main moved or this is not main")
    if require_expected and not expect_sha:
        problems.append("the commit to release (expected_sha) was not given")
    if expect_sha and head != expect_sha:
        problems.append(f"HEAD {head[:7]} is not the verified commit {expect_sha[:7]}")
    if manifest_version() != version:
        problems.append(f"the manifest has version {manifest_version()}, not {version}")
    subject = git("log", "-1", "--format=%s")
    if not re.fullmatch(rf"chore\(release\): {re.escape(version)}( \(#\d+\))?", subject):
        problems.append(f"the commit is not the release commit 'chore(release): {version}' ({subject!r})")
    # A first release commit changes the manifest and the changelog. After a fix found by the
    # acceptance, the manifest already has the version and only the changelog changes.
    changed = git("diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD").splitlines()
    if not {MANIFEST, CHANGELOG} & set(changed):
        problems.append(f"the release commit changes neither the manifest nor {CHANGELOG}")
    problems.extend(changelog_problems(version, Path(CHANGELOG).read_text(encoding="utf-8")))
    if remote_ref(remote, f"refs/tags/{version}") or git("tag", "--list", version):
        problems.append(f"the tag {version} already exists")
    if not problems:
        print(f"sha={head}")
        print(f"tree={git('rev-parse', 'HEAD^{tree}')}")
        print(f"manifest_version={version}")
    return problems


def tag_check(version: str, remote: str, sha: str) -> list[str]:
    """Prove that the tag points to the released commit."""
    target = remote_ref(remote, f"refs/tags/{version}")
    if not target:
        return [f"the tag {version} does not exist on {remote}"]
    if target != sha:
        return [f"the tag {version} points to {target[:7]}, not to the released commit {sha[:7]}"]
    if manifest_version(sha) != version:
        return [f"the tag {version} holds manifest version {manifest_version(sha)}"]
    print(f"tag_sha={target}")
    return []


def main(argv: list[str] | None = None) -> int:
    """Run one guard; print the problems and fail if there are any."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "check", "tag-check"):
        command = sub.add_parser(name)
        command.add_argument("--version", required=True)
        command.add_argument("--remote", default="origin")
    sub.choices["prepare"].add_argument("--push", action="store_true")
    sub.choices["prepare"].add_argument("--dry-run", action="store_true", help="check and report, change nothing")
    sub.choices["check"].add_argument("--expect-sha", default="")
    sub.choices["check"].add_argument("--require-expected", action="store_true")
    sub.choices["check"].add_argument("--publish", action="store_true", help="also require the owner's confirmation")
    for flag in ("--confirm", "--actor", "--owner"):
        sub.choices["check"].add_argument(flag, default="")
    sub.choices["tag-check"].add_argument("--sha", required=True)
    args = parser.parse_args(argv)

    if args.command == "prepare":
        problems = prepare(args.version, args.remote, args.push, args.dry_run)
    elif args.command == "check":
        problems = approval(args.version, args.confirm, args.actor, args.owner) if args.publish else []
        problems += check(args.version, args.remote, args.expect_sha, args.require_expected or args.publish)
    else:
        problems = tag_check(args.version, args.remote, args.sha)
    for problem in problems:
        if not (args.command == "prepare" and args.dry_run):  # the dry run report lists them
            print(f"PROBLEM: {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
