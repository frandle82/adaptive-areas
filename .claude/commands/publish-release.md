---
description: Phase 2 of an agent-controlled release - publish a prepared and verified version. Only after an explicit publish order.
---

# Publish release (phase 2)

Rules: `CONTRIBUTING.md` ("Releases"). Argument: the version. Run this only after the maintainer
explicitly ordered the publication of this exact version ("Veröffentliche Version <v>."). A preparation
order, a green verification or an earlier approval for another version is not that order.

Never: bypass the branch protection, disable a required check, overwrite or move a tag,
force-push, publish a commit that is not the verified tip of `main`.

## 1. Recheck

- Repository identity (`frandle82/adaptive-areas`), `git fetch origin`, version valid, tag and
  release for the version do not exist (`git ls-remote --tags origin <v>`, `gh release view <v>`).
- `origin/main` has manifest version `<v>` and the release commit `chore(release): <v> (#n)`; note
  `SHA=$(git rev-parse origin/main)`.
- Changes since the last verification (`git log <verified-sha>..origin/main`): none means the
  verification stands; anything else means verify again with `verify_only=true` first.

## 2. Publish

`gh workflow run release.yml --ref main -f version=<v> -f release_type=<t> -f expected_sha=$SHA`

Wait for it (`gh run watch`). The workflow guards the commit again, verifies it fresh, creates the
release and tag at that commit and fails if the tag does not point to it. If it fails, do not
retry blindly: read the failed step, report it, and ask. Never delete a tag to retry.

## 3. Final report

Version; tag and tag SHA (`git ls-remote --tags origin <v>` equals `$SHA`); release link
(`gh release view <v> --json url,isPrerelease,isDraft,targetCommitish`); publication status
(pre-release or release); cleanup (the merged `release/<v>` branch and local worktree removed,
nothing else deleted); remaining risks.
