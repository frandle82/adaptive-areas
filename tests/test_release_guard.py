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
    assert release_guard.prepare("1.1.0", "release", "origin", push=True) == []
    remote_main = run(repo, "ls-remote", "origin", "refs/heads/main").split()[0]
    branch = run(repo, "ls-remote", "origin", "refs/heads/release/1.1.0").split()[0]
    assert remote_main == main
    assert branch == run(repo, "rev-parse", "HEAD")
    assert run(repo, "diff", "--name-only", main, "HEAD") == MANIFEST
    assert run(repo, "log", "-1", "--format=%s") == "chore(release): 1.1.0"
    assert run(repo, "tag", "--list") == ""


@pytest.mark.parametrize(
    ("version", "release_type", "text"),
    [
        ("v1.1.0", "release", "SemVer"),
        ("1.1.0-rc.1", "release", "final release"),
        ("1.1.0", "prerelease", "requires a suffix"),
        ("1.0.0", "release", "already has version"),
    ],
)
def test_prepare_refuses_invalid_requests(
    repo: Path, version: str, release_type: str, text: str
) -> None:
    """A malformed version, a wrong type or an unchanged version stops the preparation."""
    problems = release_guard.prepare(version, release_type, "origin", push=True)
    assert any(text in problem for problem in problems)
    assert run(repo, "ls-remote", "origin", "refs/heads/release/*") == ""


def test_prepare_refuses_existing_tag_and_branch(repo: Path) -> None:
    """An existing tag or release branch is never overwritten."""
    run(repo, "tag", "1.1.0")
    run(repo, "push", "-q", "origin", "1.1.0")
    assert any(
        "tag 1.1.0 already exists" in p
        for p in release_guard.prepare("1.1.0", "release", "origin", push=True)
    )
    run(repo, "tag", "-d", "1.1.0")
    run(repo, "push", "-q", "origin", ":refs/tags/1.1.0")
    assert release_guard.prepare("1.1.0", "release", "origin", push=True) == []
    run(repo, "reset", "-q", "--hard", "origin/main")
    assert any(
        "branch release/1.1.0 already exists" in p
        for p in release_guard.prepare("1.1.0", "release", "origin", push=True)
    )


def test_prepare_refuses_a_stale_or_dirty_checkout(repo: Path) -> None:
    """Only the current tip of main with a clean tree is a base for a release."""
    (repo / "dirty.txt").write_text("x")
    assert any(
        "not clean" in p
        for p in release_guard.prepare("1.1.0", "release", "origin", push=False)
    )
    (repo / "dirty.txt").unlink()
    run(repo, "commit", "-q", "--allow-empty", "-m", "feat: local only")
    assert any(
        "not the tip" in p
        for p in release_guard.prepare("1.1.0", "release", "origin", push=False)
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
    assert release_guard.check("1.1.0", "release", "origin", sha, True) == []
    assert f"sha={sha}" in capsys.readouterr().out


def test_check_refuses_everything_that_is_not_the_verified_release_commit(
    repo: Path,
) -> None:
    """Moved main, wrong sha, wrong version, missing changelog and existing tag are refused."""
    sha = merged_release(repo, "1.1.0")
    assert any(
        "expected_sha" in p
        for p in release_guard.check("1.1.0", "release", "origin", "", True)
    )
    assert any(
        "verified commit" in p
        for p in release_guard.check("1.1.0", "release", "origin", "0" * 40, True)
    )
    assert any(
        "manifest has version" in p
        for p in release_guard.check("1.2.0", "release", "origin", sha, True)
    )
    run(repo, "tag", "1.1.0")
    assert any(
        "already exists" in p
        for p in release_guard.check("1.1.0", "release", "origin", sha, True)
    )
    run(repo, "tag", "-d", "1.1.0")
    run(repo, "commit", "-q", "--allow-empty", "-m", "feat: later")
    run(repo, "push", "-q", "origin", "main")
    assert any(
        "not the verified commit" in p
        for p in release_guard.check("1.1.0", "release", "origin", sha, True)
    )


def test_check_refuses_a_commit_that_is_not_the_release_commit(repo: Path) -> None:
    """A manifest edit under another subject, or without a changelog entry, is not releasable."""
    sha = merged_release(repo, "1.3.0", subject="feat: sneaky bump")
    problems = release_guard.check("1.3.0", "release", "origin", sha, True)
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
        for p in release_guard.check("1.1.0", "release", "origin", sha, True)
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
        assert (
            release_guard.prepare("1.1.0", "release", "origin", push=True, dry_run=True)
            == []
        )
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


@pytest.mark.parametrize(
    ("version", "release_type"),
    [
        ("v1.1.0", "release"),
        ("1.0.0", "release"),
        ("0.9.0", "release"),
        ("1.1.0-rc.1", "release"),
    ],
)
def test_dry_run_reports_invalid_and_not_newer_versions(
    repo: Path, version: str, release_type: str
) -> None:
    """Invalid, equal and lower versions block the preparation and the dry run says so."""
    before = snapshot(repo)
    problems = release_guard.prepare(
        version, release_type, "origin", push=True, dry_run=True
    )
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
    problems = release_guard.prepare(
        "1.1.0", "release", "origin", push=True, dry_run=True
    )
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
    ("setup", "version", "release_type"),
    [
        (None, "1.1.0", "release"),
        (None, "v1.1.0", "release"),
        (None, "1.0.0", "release"),
        (None, "0.5.0", "release"),
        ("tag", "1.1.0", "release"),
        ("branch", "1.1.0", "release"),
        ("stale", "1.1.0", "release"),
        ("dirty", "1.1.0", "release"),
    ],
)
def test_dry_run_and_real_preparation_agree(
    repo: Path, setup: str | None, version: str, release_type: str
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
    dry = release_guard.prepare(
        version, release_type, "origin", push=True, dry_run=True
    )
    real = release_guard.prepare(version, release_type, "origin", push=True)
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
