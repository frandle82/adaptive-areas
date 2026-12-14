"""Tests for the release guards, run against temporary repositories and a bare remote."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import release_guard  # noqa: E402

MANIFEST = release_guard.MANIFEST


def run(cwd: Path, *args: str) -> str:
    """Run git in a directory."""
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def write_manifest(repo: Path, version: str) -> None:
    """Write a manifest with a version."""
    path = repo / MANIFEST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"domain": "x", "version": version}, indent=2) + "\n")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a working clone of a bare remote whose main has version 1.0.0."""
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    run(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    run(tmp_path, "init", "-q", "-b", "main", str(work))
    for key, value in (("user.name", "t"), ("user.email", "t@example.org")):
        run(work, "config", key, value)
    run(work, "remote", "add", "origin", str(remote))
    write_manifest(work, "1.0.0")
    (work / "CHANGELOG.md").write_text("# Changelog\n\n## 1.1.0 - 2026-01-01\n\n- x\n")
    run(work, "add", ".")
    run(work, "commit", "-q", "-m", "feat: start")
    run(work, "push", "-q", "origin", "main")
    monkeypatch.chdir(work)
    return work


def test_prepare_creates_only_the_release_branch(repo: Path) -> None:
    """Preparing pushes one branch with one manifest commit and leaves main alone."""
    main = run(repo, "rev-parse", "HEAD")
    assert release_guard.prepare("1.1.0", "origin", push=True) == []
    remote_main = run(repo, "ls-remote", "origin", "refs/heads/main").split()[0]
    branch = run(repo, "ls-remote", "origin", "refs/heads/release/1.1.0").split()[0]
    assert remote_main == main
    assert branch == run(repo, "rev-parse", "HEAD")
    assert run(repo, "diff", "--name-only", main, "HEAD") == MANIFEST
    assert run(repo, "log", "-1", "--format=%s") == "chore(release): 1.1.0"
    assert run(repo, "tag", "--list") == ""


@pytest.mark.parametrize(
    ("version", "text"),
    [
        ("v1.1.0", "MAJOR.MINOR.PATCH"),
        ("1.1", "MAJOR.MINOR.PATCH"),
        ("01.1.0", "MAJOR.MINOR.PATCH"),
        ("1.1.0+build.1", "MAJOR.MINOR.PATCH"),
        ("1.1.0-rc.1", "stable versions"),
        ("1.1.0-beta", "stable versions"),
        ("1.1.0-alpha.1", "stable versions"),
        ("1.1.0-dev", "stable versions"),
        ("1.0.0", "already has version"),
    ],
)
def test_prepare_refuses_invalid_requests(repo: Path, version: str, text: str) -> None:
    """A malformed version, a prerelease or an unchanged version stops the preparation."""
    problems = release_guard.prepare(version, "origin", push=True)
    assert any(text in problem for problem in problems)
    assert run(repo, "ls-remote", "origin", "refs/heads/release/*") == ""


def test_prepare_refuses_existing_tag_and_branch(repo: Path) -> None:
    """An existing tag or release branch is never overwritten."""
    run(repo, "tag", "1.1.0")
    run(repo, "push", "-q", "origin", "1.1.0")
    assert any(
        "tag 1.1.0 already exists" in p
        for p in release_guard.prepare("1.1.0", "origin", push=True)
    )
    run(repo, "tag", "-d", "1.1.0")
    run(repo, "push", "-q", "origin", ":refs/tags/1.1.0")
    assert release_guard.prepare("1.1.0", "origin", push=True) == []
    run(repo, "reset", "-q", "--hard", "origin/main")
    assert any(
        "branch release/1.1.0 already exists" in p
        for p in release_guard.prepare("1.1.0", "origin", push=True)
    )


def test_prepare_refuses_a_stale_or_dirty_checkout(repo: Path) -> None:
    """Only the current tip of main with a clean tree is a base for a release."""
    (repo / "dirty.txt").write_text("x")
    assert any(
        "not clean" in p for p in release_guard.prepare("1.1.0", "origin", push=False)
    )
    (repo / "dirty.txt").unlink()
    run(repo, "commit", "-q", "--allow-empty", "-m", "feat: local only")
    assert any(
        "not the tip" in p for p in release_guard.prepare("1.1.0", "origin", push=False)
    )


def merged_release(repo: Path, version: str, subject: str | None = None) -> str:
    """Land the release commit on main like a squash merge and return its sha."""
    write_manifest(repo, version)
    run(repo, "add", ".")
    run(repo, "commit", "-q", "-m", subject or f"chore(release): {version} (#7)")
    run(repo, "push", "-q", "origin", "main")
    return run(repo, "rev-parse", "HEAD")


def test_check_accepts_the_merged_release_commit(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The tip of main with the version, subject and changelog passes and reports its sha."""
    sha = merged_release(repo, "1.1.0")
    assert release_guard.check("1.1.0", "origin", sha, True) == []
    assert f"sha={sha}" in capsys.readouterr().out


def test_check_refuses_everything_that_is_not_the_verified_release_commit(
    repo: Path,
) -> None:
    """Moved main, wrong sha, wrong version, missing changelog and existing tag are refused."""
    sha = merged_release(repo, "1.1.0")
    assert any(
        "expected_sha" in p for p in release_guard.check("1.1.0", "origin", "", True)
    )
    assert any(
        "verified commit" in p
        for p in release_guard.check("1.1.0", "origin", "0" * 40, True)
    )
    assert any(
        "manifest has version" in p
        for p in release_guard.check("1.2.0", "origin", sha, True)
    )
    run(repo, "tag", "1.1.0")
    assert any(
        "already exists" in p for p in release_guard.check("1.1.0", "origin", sha, True)
    )
    run(repo, "tag", "-d", "1.1.0")
    run(repo, "commit", "-q", "--allow-empty", "-m", "feat: later")
    run(repo, "push", "-q", "origin", "main")
    assert any(
        "not the verified commit" in p
        for p in release_guard.check("1.1.0", "origin", sha, True)
    )


def test_check_refuses_a_commit_that_is_not_the_release_commit(repo: Path) -> None:
    """A manifest edit under another subject, or without a changelog entry, is not releasable."""
    sha = merged_release(repo, "1.3.0", subject="feat: sneaky bump")
    problems = release_guard.check("1.3.0", "origin", sha, True)
    assert any("not the release commit" in p for p in problems)
    assert any("no section" in p for p in problems)


def test_check_refuses_a_commit_outside_main(repo: Path) -> None:
    """A release branch tip that never reached main is refused."""
    run(repo, "checkout", "-q", "-b", "release/1.1.0")
    write_manifest(repo, "1.1.0")
    run(repo, "commit", "-q", "-am", "chore(release): 1.1.0")
    sha = run(repo, "rev-parse", "HEAD")
    assert any(
        "not the tip of main" in p
        for p in release_guard.check("1.1.0", "origin", sha, True)
    )


def test_tag_check_binds_the_tag_to_the_released_commit(repo: Path) -> None:
    """The tag must exist and point to exactly the released commit (annotated or not)."""
    sha = merged_release(repo, "1.1.0")
    assert release_guard.tag_check("1.1.0", "origin", sha)[0].startswith(
        "the tag 1.1.0 does not exist"
    )
    run(repo, "tag", "-a", "-m", "r", "1.1.0")
    run(repo, "push", "-q", "origin", "1.1.0")
    assert release_guard.tag_check("1.1.0", "origin", sha) == []
    assert any(
        "points to" in p for p in release_guard.tag_check("1.1.0", "origin", "0" * 40)
    )


def snapshot(repo: Path) -> dict[str, str]:
    """Return everything a preparation could change: refs, HEAD, manifest and status."""
    return {
        "local_refs": run(repo, "for-each-ref"),
        "remote_refs": run(repo, "ls-remote", "origin"),
        "head": run(repo, "rev-parse", "HEAD"),
        "status": run(repo, "status", "--porcelain"),
        "manifest": (repo / MANIFEST).read_text(),
    }


def test_dry_run_changes_nothing_and_reports(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A dry run prints the plan; refs, commits, tags, branches and files stay as they were."""
    before = snapshot(repo)
    for _ in range(2):  # repeatable with the same input
        assert release_guard.prepare("1.1.0", "origin", push=True, dry_run=True) == []
        assert snapshot(repo) == before
    out = capsys.readouterr().out
    assert out.count("Release preparation dry run") == 2
    for text in (
        "Requested version: 1.1.0",
        "Current version: 1.0.0",
        "Branch: release/1.1.0",
        "Version validation: PASS",
        "Existing tag: NO",
        "Existing branch: NO",
        "Base HEAD: CURRENT",
        "Planned changes: manifest.json",
        "Preparation possible: YES",
        "No branch created.",
        "No commit created.",
        "No tag created.",
        "No release published.",
    ):
        assert text in out
    assert (
        run(repo, "tag", "--list") == ""
        and run(repo, "ls-remote", "origin", "refs/heads/release/*") == ""
    )


@pytest.mark.parametrize("version", ["v1.1.0", "1.0.0", "0.9.0", "1.1.0-rc.1"])
def test_dry_run_reports_invalid_and_not_newer_versions(
    repo: Path, version: str
) -> None:
    """Invalid, equal and lower versions block the preparation and the dry run says so."""
    before = snapshot(repo)
    problems = release_guard.prepare(version, "origin", push=True, dry_run=True)
    assert problems
    assert snapshot(repo) == before


def test_dry_run_sees_existing_tag_branch_stale_base_and_dirty_tree(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each blocking precondition shows up in the report without touching anything."""
    run(repo, "tag", "1.1.0")
    run(repo, "push", "-q", "origin", "1.1.0")
    run(repo, "push", "-q", "origin", "HEAD:refs/heads/release/1.1.0")
    run(repo, "commit", "-q", "--allow-empty", "-m", "feat: local only")
    (repo / "dirty.txt").write_text("x")
    before = snapshot(repo)
    problems = release_guard.prepare("1.1.0", "origin", push=True, dry_run=True)
    out = capsys.readouterr().out
    assert len(problems) == 4
    for text in (
        "Existing tag: YES",
        "Existing branch: YES",
        "Base HEAD: STALE",
        "Working tree: DIRTY",
        "Preparation possible: NO",
    ):
        assert text in out
    assert snapshot(repo) == before


@pytest.mark.parametrize(
    ("setup", "version"),
    [
        (None, "1.1.0"),
        (None, "v1.1.0"),
        (None, "1.0.0"),
        (None, "0.5.0"),
        (None, "1.1.0-rc.1"),
        ("tag", "1.1.0"),
        ("branch", "1.1.0"),
        ("stale", "1.1.0"),
        ("dirty", "1.1.0"),
    ],
)
def test_dry_run_and_real_preparation_agree(
    repo: Path, setup: str | None, version: str
) -> None:
    """Both modes use the same checks: the same problems, and the real run acts only without any."""
    if setup == "tag":
        run(repo, "tag", version)
    elif setup == "branch":
        run(repo, "push", "-q", "origin", f"HEAD:refs/heads/release/{version}")
    elif setup == "stale":
        run(repo, "commit", "-q", "--allow-empty", "-m", "feat: local only")
    elif setup == "dirty":
        (repo / "dirty.txt").write_text("x")
    dry = release_guard.prepare(version, "origin", push=True, dry_run=True)
    real = release_guard.prepare(version, "origin", push=True)
    assert dry == real
    assert (run(repo, "log", "-1", "--format=%s") == f"chore(release): {version}") == (
        not dry
    )


def test_version_precedence_follows_semver() -> None:
    """Prereleases sort before their release, numbers compare as numbers."""
    order = [
        "1.7.0-rc.2",
        "1.7.0-rc.10",
        "1.7.0-rc.10.a",
        "1.7.0",
        "1.7.1-rc.1",
        "1.8.0",
    ]
    assert sorted(order, key=release_guard.precedence) == order
    assert release_guard.precedence("1.7.0-1") < release_guard.precedence("1.7.0-alpha")


@pytest.mark.parametrize(
    ("confirm", "actor", "text"),
    [
        ("", "owner", "confirmation"),
        ("yes", "owner", "confirmation"),
        ("publish 1.2.0", "owner", "confirmation"),
        ("publish 1.1.0", "somebody", "owner"),
        ("publish 1.1.0", "github-actions[bot]", "owner"),
    ],
)
def test_publishing_needs_the_explicit_decision_of_the_owner(
    repo: Path, confirm: str, actor: str, text: str
) -> None:
    """Without the typed confirmation of the owner a verified commit is not published."""
    sha = merged_release(repo, "1.1.0")
    args = ["check", "--version", "1.1.0", "--expect-sha", sha, "--publish"]
    args += ["--confirm", confirm, "--actor", actor, "--owner", "owner"]
    assert release_guard.main(args) == 1
    assert any(
        text in p for p in release_guard.approval("1.1.0", confirm, actor, "owner")
    )


def test_publishing_passes_with_confirmation_owner_and_verified_commit(
    repo: Path,
) -> None:
    """All conditions together pass; publishing without the verified commit does not."""
    sha = merged_release(repo, "1.1.0")
    decided = ["--publish", "--confirm", "publish 1.1.0"]
    decided += ["--actor", "owner", "--owner", "owner"]
    args = ["check", "--version", "1.1.0", *decided]
    assert release_guard.main([*args, "--expect-sha", sha]) == 0
    assert release_guard.main(args) == 1


@pytest.mark.parametrize(
    ("changelog", "text"),
    [
        ("## 1.1.0\n\n- x\n", "YYYY-MM-DD"),
        ("## 1.1.0 - 2026-01-01\n\n", "empty"),
        (
            "## 1.1.0 - 2026-01-01\n\n- x\n\n## 1.1.0 - 2026-01-02\n\n- y\n",
            "more than one",
        ),
        ("## Unreleased\n\n- z\n\n## 1.1.0 - 2026-01-01\n\n- x\n", "Unreleased"),
        ("## 1.1.0-rc.1 - 2026-01-01\n\n- x\n", "no section"),
    ],
)
def test_the_changelog_must_be_unambiguous(changelog: str, text: str) -> None:
    """One dated, filled section for the version and nothing left unreleased."""
    problems = release_guard.changelog_problems("1.1.0", "# Changelog\n\n" + changelog)
    assert any(text in p for p in problems)


def test_release_notes_are_exactly_the_section_of_the_version() -> None:
    """The release text comes from the changelog and stops at the next version."""
    text = (
        "# C\n\n## Unreleased\n\n## 1.1.0 - 2026-01-02\n\n### Added\n\n- new\n\n"
        "## 1.0.0 - 2026-01-01\n\n- old\n"
    )
    assert release_guard.changelog_problems("1.1.0", text) == []
    assert release_guard.release_notes("1.1.0", text) == "### Added\n\n- new\n"


def test_tag_check_requires_the_tagged_manifest_to_match(repo: Path) -> None:
    """A tag whose commit carries another manifest version is reported."""
    sha = merged_release(repo, "1.1.0")
    run(repo, "tag", "1.2.0")
    run(repo, "push", "-q", "origin", "1.2.0")
    assert any(
        "manifest version 1.1.0" in p
        for p in release_guard.tag_check("1.2.0", "origin", sha)
    )


def test_a_fix_after_the_acceptance_needs_a_new_release_commit(repo: Path) -> None:
    """The manifest keeps the version; a changelog commit makes the fixed state releasable."""
    first = merged_release(repo, "1.1.0")
    run(
        repo,
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "fix: found on the test system (#8)",
    )
    run(repo, "push", "-q", "origin", "main")
    fixed = run(repo, "rev-parse", "HEAD")
    assert release_guard.check("1.1.0", "origin", first, True)
    assert any(
        "not the release commit" in p
        for p in release_guard.check("1.1.0", "origin", fixed, True)
    )
    run(repo, "commit", "-q", "--allow-empty", "-m", "chore(release): 1.1.0 (#9)")
    run(repo, "push", "-q", "origin", "main")
    empty = run(repo, "rev-parse", "HEAD")
    assert any(
        "neither the manifest" in p
        for p in release_guard.check("1.1.0", "origin", empty, True)
    )
    (repo / "CHANGELOG.md").write_text(
        "# Changelog\n\n## 1.1.0 - 2026-01-02\n\n- x\n- y\n"
    )
    run(repo, "commit", "-q", "-am", "chore(release): 1.1.0 (#10)")
    run(repo, "push", "-q", "origin", "main")
    final = run(repo, "rev-parse", "HEAD")
    assert release_guard.check("1.1.0", "origin", final, True) == []
