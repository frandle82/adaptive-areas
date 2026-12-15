---
description: Phase 2 of an agent-controlled release - publish a prepared and automatically verified stable version (the practical acceptance follows). Only after an explicit publish order.
---

# Publish release (phase 2)

Rules: `docs/RELEASING.md`. Argument: the version. Run this only after the repository owner
explicitly ordered the publication of this exact version ("Veröffentliche Version <v>."). A
preparation or draft order, a green verification, a merge or an approval for another version is
not that order.

Never: approve the `release` environment (the owner does this themselves), create a tag or a
release by hand (`git tag`, `gh release create`, the API or the interface), bypass the branch
protection, disable a required check, overwrite or move a tag, force-push, publish a commit that
is not the verified tip of `main`.

## 1. Recheck

- Repository identity, `git fetch origin`; the version is stable; no tag and no published release
  (`git ls-remote --tags origin <v>`, `gh release view <v>`).
- `origin/main` has manifest version `<v>` and its tip is `chore(release): <v> (#n)`.
  `SHA=$(git rev-parse origin/main)`.
- `SHA` is the verified release commit: a successful `mode=verify` run exists for exactly this
  SHA. If it differs or no such run exists, stop and ask.
- The practical acceptance on Home Assistant OS follows the publication (`docs/RELEASING.md`). Say
  in the order's answer and in the final report that it is still an open proof; never claim it.

## 2. Publish

`gh workflow run release.yml --ref main -f version=<v> -f mode=publish -f expected_sha=$SHA -f confirm="publish <v>"`

After the verification the run waits for the approval of the environment `release`: give the
owner the run link and wait. If the run fails, do not retry blindly: follow "If a release run
fails" in `docs/RELEASING.md`, report and ask. Never delete a tag to retry.

## 3. Final report

Version; tag SHA (equals `$SHA`); release link
(`gh release view <v> --json url,isPrerelease,isDraft,targetCommitish`); cleanup (merged
`release/<v>` branch and worktree, nothing else); remaining risks, including the open practical acceptance and that the version is available as
stable before it.
