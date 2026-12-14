"""Tests for writing GitHub releases, run against an in-memory API: nothing is published."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import github_release  # noqa: E402

REPO = "o/r"
SHA = "a" * 40
PROTECTED = {
    "protection_rules": [
        {"type": "required_reviewers", "reviewers": [{"type": "User"}]}
    ]
}


class FakeApi:
    """Releases and one environment in memory; every write is recorded."""

    def __init__(self, releases=(), environment=PROTECTED) -> None:
        """Start with the given releases."""
        self.releases = [dict(item) for item in releases]
        self.environment = environment
        self.writes: list[tuple[str, str, dict]] = []

    def __call__(self, method: str, path: str, payload: dict | None = None):
        """Answer one request."""
        if method == "GET" and "/environments/" in path:
            if self.environment is None:
                raise RuntimeError("404")
            return self.environment
        if method == "GET":
            page = int(path.rsplit("page=", 1)[1])
            return self.releases[(page - 1) * 100 : page * 100]
        self.writes.append((method, path, payload))
        return {"html_url": "https://example.org/release"}


def release(version: str, draft: bool, number: int = 1) -> dict:
    """Return one release as the API lists it."""
    return {"id": number, "tag_name": version, "name": version, "draft": draft}


@pytest.mark.parametrize("publish", [False, True])
def test_a_new_release_is_a_stable_release_at_the_given_commit(publish: bool) -> None:
    """Never a prerelease; a draft is not the latest release and stays a draft."""
    api = FakeApi([release("1.0.0", draft=False)])
    problems, url = github_release.write(REPO, "1.1.0", SHA, "notes", publish, api)
    assert problems == [] and url
    ((method, path, payload),) = api.writes
    assert (method, path) == ("POST", "repos/o/r/releases")
    assert payload["tag_name"] == payload["name"] == "1.1.0"
    assert payload["target_commitish"] == SHA and payload["body"] == "notes"
    assert payload["prerelease"] is False
    assert payload["draft"] is not publish
    assert payload["make_latest"] == ("true" if publish else "false")


def test_an_existing_draft_is_updated_not_duplicated() -> None:
    """The one draft of the version gets the new text and commit."""
    api = FakeApi([release("1.1.0", draft=True, number=7)])
    assert github_release.write(REPO, "1.1.0", SHA, "notes", False, api)[0] == []
    assert api.writes[0][:2] == ("PATCH", "repos/o/r/releases/7")


@pytest.mark.parametrize("publish", [False, True])
def test_a_published_release_is_never_changed(publish: bool) -> None:
    """Neither a draft run nor a second publication touches it, also on a later page."""
    others = [release(f"0.0.{n}", draft=False, number=n + 10) for n in range(120)]
    api = FakeApi([*others, release("1.1.0", draft=False)])
    problems, _ = github_release.write(REPO, "1.1.0", SHA, "notes", publish, api)
    assert "already published" in problems[0]
    assert api.writes == []


@pytest.mark.parametrize(
    ("version", "sha", "notes"),
    [
        ("1.1.0-rc.1", SHA, "n"),
        ("v1.1.0", SHA, "n"),
        ("1.1.0", "main", "n"),
        ("1.1.0", SHA, "  "),
    ],
)
def test_invalid_input_writes_nothing(version: str, sha: str, notes: str) -> None:
    """A prerelease, a malformed version, a branch name or missing notes are refused."""
    api = FakeApi()
    assert github_release.write(REPO, version, sha, notes, True, api)[0]
    assert api.writes == []


def test_two_drafts_of_a_version_are_not_guessed_between() -> None:
    """The maintainer keeps one; the script picks none."""
    api = FakeApi([release("1.1.0", True, 1), release("1.1.0", True, 2)])
    assert github_release.write(REPO, "1.1.0", SHA, "n", True, api)[0]
    assert api.writes == []


@pytest.mark.parametrize(
    "environment",
    [
        None,
        {"protection_rules": []},
        {"protection_rules": [{"type": "wait_timer"}]},
        {"protection_rules": [{"type": "required_reviewers", "reviewers": []}]},
        {},
    ],
)
def test_publishing_fails_closed_without_a_required_reviewer(
    environment: dict | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing, unprotected or unreadable environment stops the publication."""
    api = FakeApi(environment=environment)
    (tmp_path / "CHANGELOG.md").write_text("## 1.1.0 - 2026-01-01\n\n- x\n")
    monkeypatch.chdir(tmp_path)
    args = ["publish", "--repo", REPO, "--version", "1.1.0", "--sha", SHA]
    assert github_release.main(args, api) == 1
    assert api.writes == []


def test_the_command_publishes_the_changelog_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a protected environment the notes of the version are published."""
    api = FakeApi()
    (tmp_path / "CHANGELOG.md").write_text("## 1.1.0 - 2026-01-01\n\n- x\n")
    monkeypatch.chdir(tmp_path)
    args = ["publish", "--repo", REPO, "--version", "1.1.0", "--sha", SHA]
    assert github_release.main(args, api) == 0
    assert api.writes[0][2]["body"] == "- x\n"


def test_a_draft_needs_no_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Preparing a draft publishes nothing and therefore needs no approval."""
    api = FakeApi(environment=None)
    (tmp_path / "CHANGELOG.md").write_text("## 1.1.0 - 2026-01-01\n\n- x\n")
    monkeypatch.chdir(tmp_path)
    args = ["draft", "--repo", REPO, "--version", "1.1.0", "--sha", SHA]
    assert github_release.main(args, api) == 0
    assert api.writes[0][2]["draft"] is True


def test_the_api_call_sends_the_payload_on_standard_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Booleans stay booleans: the body goes to gh as JSON, not as command fields."""
    seen: dict = {}

    def fake_run(command, **kwargs):
        seen.update(command=command, **kwargs)
        return type("Done", (), {"stdout": "{}"})()

    monkeypatch.setattr(github_release.subprocess, "run", fake_run)
    github_release.gh_api("POST", "repos/o/r/releases", {"draft": True})
    assert seen["command"][-2:] == ["--input", "-"]
    assert json.loads(seen["input"]) == {"draft": True} and seen["check"] is True
