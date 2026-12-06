---
description: Phase 1 of an agent-controlled release - prepare a version (branch, pull request, checks, verification) and deliver the approval report. Never publishes.
---

# Prepare release (phase 1)

Rules: `CONTRIBUTING.md` ("Releases") and `AGENTS.md`. Argument: the version, for example
`1.7.0-rc.20`. Without a version, propose the next release candidate and stop.

**Approval boundary:** a preparation order never authorises publication. Do not create a tag or a
release, do not run `release.yml` without `verify_only`, never bypass the branch protection, never
disable a required check, never merge an untested change, never force-push. Merge the release pull
request only if the order explicitly includes the merge ("... und merge den PR"); otherwise leave
it open and stop after the report.

**Dry run:** for "Prüfe die Vorbereitung von Version X im Dry-Run." run only
`gh workflow run release-prepare.yml --ref main -f version=<v> -f release_type=<t> -f dry_run=true`
(or `python3 scripts/release_guard.py prepare --version <v> --release-type <t> --dry-run` in a clean
checkout of `main`), report its output and stop. A dry run authorises neither the preparation nor
the publication; do not continue with section 2.

## 1. Preconditions

- `gh repo view --json nameWithOwner -q .nameWithOwner` prints `frandle82/adaptive-areas`.
- `git status --short --branch`, `git worktree list`, `git fetch origin`; local `main` equals
  `origin/main`, no unrelated changes. Stop and report a deviation.
- Version check: `python3 scripts/set_version.py` rules (SemVer without `v`, suffix = pre-release),
  not equal to the manifest version, no tag (`git tag --list`, `git ls-remote --tags origin`), no
  release (`gh release list`), no branch `release/<version>`, no open release pull request.
- The previous pre-release has passed its acceptance, or the open points were explicitly taken over.

## 2. Release branch and pull request

1. Optionally run the dry run first (above). Run the workflow from `main`:
   `gh workflow run release-prepare.yml --ref main -f version=<v> -f release_type=<prerelease|release>`;
   wait for it (`gh run watch`). It pushes `release/<v>` with the manifest commit and nothing else.
2. In a worktree on that branch add the `CHANGELOG.md` entry (`## <v> - <date>`, English, changes,
   migration, known limits) and any documentation the release needs. Nothing else changes.
   Commit with `scripts/commit "docs(changelog): ..."`. Push normally (no force).
3. Open the pull request with `gh pr create` (title `chore(release): <v>`, body ending with the
   Claude Code line). The agent opens it, not the workflow, so the required checks start.
4. Wait for the required checks `CI result` and `Validate commits and PR title`. A failing check
   blocks the release; report it.
5. Only if the order includes the merge: `gh pr merge --squash` with the title `chore(release): <v>`
   (the guard needs this subject), then check the push run on `main`, and remove the merged branch
   and worktree after a merge-status check.

## 3. Verification without publication

After the merge, run
`gh workflow run release.yml --ref main -f version=<v> -f release_type=<t> -f verify_only=true`
and wait. It checks the commit (tip of `main`, version, release commit, changelog, no tag) and runs
the complete CI fresh. It creates nothing.

## 4. Approval report

Version; current `main` commit; manifest version; release PR and merge SHA; stable integration test
result; coverage; HACS and Hassfest; Graphify consistency (`python3 scripts/graphify_snapshot.py --check`);
open relevant errors; release notes; verdict "ready for approval" or the blocking points. Then stop
and wait for the order "Veröffentliche Version <v>." (`/publish-release`).
