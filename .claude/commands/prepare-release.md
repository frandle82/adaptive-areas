---
description: Check release readiness for Adaptive Areas (version, changelog, tests, CI, approvals). Prepares and reports; never releases without explicit approval.
---

# Prepare release

Rules: `CONTRIBUTING.md` ("Releases") and `AGENTS.md`. This command **inspects and reports**.

**Approval boundary:** without an explicit order from the maintainer to publish this release, do not
commit, push, open or merge a pull request, tag, change the version, or run the "Create Release"
workflow. Invoking this command is not such an order.

## 1. Preconditions

- `git status --short --branch`, `git worktree list`: correct branch and worktree, no unrelated
  changes. Stop and report a deviation.
- `main` is contained in the branch, or the missing merge is reported.
- The previous pre-release has passed its practical acceptance, or the open points were explicitly
  taken over.
- `gh repo view --json nameWithOwner -q .nameWithOwner` prints `frandle82/adaptive-areas`.

## 2. Version

- Current version: `custom_components/adaptive_areas/manifest.json`; minimum Home Assistant:
  `hacs.json`.
- Compare with existing tags and releases (`git tag --sort=-creatordate`, `gh release list`).
- The proposed next version is the next release candidate. The version is set by the "Create
  Release" workflow (`scripts/set_version.py`), not by hand.

## 3. Changelog

- `CHANGELOG.md` has an entry for this version, in English, including migration and known limits.
- Documentation and README match the change.

## 4. Tests

Required, with results (see the `quality-assurance` skill):

- `scripts/test stable`, `scripts/lint`;
- `node tests/frontend/run.mjs`, `node tests/frontend/cold-start.mjs`;
- required CI checks on the pull request head. A beta job failure is reported as it is; an
  exception needs its own approval for this release.

## 5. Report

Version proposal, branch and commit, check results (run and skipped), CI state, changelog state,
known limits, open decisions, and the exact next actions that need approval. Then stop.

## After an explicit publish order

Follow `CONTRIBUTING.md` ("Releases"). Report version, release commit, CI result, release URL and
known limits. A stable release always needs its own approval.
