---
description: Phase 1 of an agent-controlled release - prepare a stable version (branch, pull request, checks, verification) and deliver the approval report. Never publishes.
---

# Prepare release (phase 1)

Rules: `docs/RELEASING.md` and `AGENTS.md`. Argument: a stable version `MAJOR.MINOR.PATCH`, for
example `1.7.0`. Without a version, propose the next one and stop. Never prepare a suffixed
version.

**Approval boundary:** a preparation order never authorises publication. Do not create a tag or a
release, run `release.yml` only with `mode=verify` (or `mode=draft` if the order asks for a
draft), never bypass the branch protection, never disable a required check, never merge an
untested change, never force-push. Merge the release pull request only if the order explicitly
includes the merge; otherwise leave it open and stop after the report.

**Dry run:** run only
`gh workflow run release-prepare.yml --ref main -f version=<v> -f dry_run=true` (or
`python3 scripts/release_guard.py prepare --version <v> --dry-run` in a clean checkout of
`main`), report its output and stop.

## 1. Preconditions

- `gh repo view --json nameWithOwner -q .nameWithOwner` prints `frandle82/adaptive-areas`.
- `git status --short --branch`, `git worktree list`, `git fetch origin`; local `main` equals
  `origin/main`, no unrelated changes. Stop and report a deviation.
- No tag, no published release and no branch `release/<v>` for the version, no open release pull
  request. An unpublished draft of the version may exist.

## 2. Release branch and pull request

1. `gh workflow run release-prepare.yml --ref main -f version=<v>`; wait (`gh run watch`).
2. In a worktree on `release/<v>` write the `CHANGELOG.md` section `## <v> - <date>` (English:
   changes, migration, known limits) and move everything from `Unreleased` into it. It is the
   release text. Commit with `scripts/commit "docs(changelog): ..."` and push (no force).
3. `gh pr create` with the title `chore(release): <v>`, body ending with the Claude Code line.
4. Wait for `CI result` and `Validate commits and PR title`. A failing check blocks the release.
5. Only if the order includes the merge: `gh pr merge --squash` with the title
   `chore(release): <v>`, check the push run on `main`, remove the merged branch and worktree
   after a merge-status check.

If the manifest already has the version (a fix before publication), there is no prepare
run: create the branch from `main`, update the changelog section and its date, and continue with
step 3.

## 3. Verification without publication

`gh workflow run release.yml --ref main -f version=<v> -f mode=verify` and wait. It creates
nothing.

## 4. Approval report

Version; `main` commit; manifest version; release PR and merge SHA; test results and coverage;
HACS and Hassfest; Graphify consistency; open relevant errors; release notes; verdict "ready for
verification and publication" or the blocking points. Then stop. Verification and publication are
separate orders; the acceptance on Home Assistant OS follows the publication.
