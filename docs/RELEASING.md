# Releasing Adaptive Areas

For maintainers. This is the only release guide; the agent commands
[`/prepare-release`](../.claude/commands/prepare-release.md) and
[`/publish-release`](../.claude/commands/publish-release.md) follow it.

## Versions

- Only stable versions `MAJOR.MINOR.PATCH` are released: patch for fixes, minor for features,
  major for breaking changes.
- No `-alpha`, `-beta`, `-rc`, `-dev` or other suffix, and no GitHub pre-release. The published
  release candidates, their tags and changelog entries stay as they are.
- Tag, release name and manifest version are the same string, without a leading `v`.
- A new version must be higher than the one in `manifest.json` on `main`.
- The manifest is the only place that holds the version of the integration. `hacs.json` holds the
  minimum Home Assistant release, not the integration version.

## What is not an approval

A merge to `main`, a green CI run, a draft release and a changed manifest version release nothing.
No push, pull request or schedule creates a release or a tag. A release needs an explicit decision
of the repository owner for exactly that version, and each step needs its own order:

| Order | Effect |
| --- | --- |
| "Prüfe die Vorbereitung von Version X im Dry-Run." | Reports what a preparation would do. Creates nothing. |
| "Bereite Version X vor." | Release branch and pull request; merge only if the order says so. |
| "Erstelle den Release-Entwurf für Version X." | Unpublished draft; no tag. |
| "Veröffentliche Version X." | Publication of exactly this version. |

## Release order and practical acceptance (decided 2026-12-15)

A stable version is published once its **automated** verification has passed. The practical
acceptance on Home Assistant OS follows **after** the publication.

1. The complete automated verification before the publication stays mandatory: `mode=verify` on
   the release commit (fresh CI, release guard).
2. The practical acceptance may follow the publication. Until it is done it is an **open proof**:
   the release notes, the status documents and every report say so, and a publication never claims
   an accepted state.
3. A fault found there is fixed through a normal pull request and published as a **new patch
   version** (for example 1.7.1). A published tag or release is never moved, overwritten or reused.
4. The personal approval of the environment `release` stays mandatory.
5. Branch protection, CI, the release guard and every other safeguard stay as they are.

Consequence: HACS offers a published stable version at once, before it was seen on a real
installation. Users who update in between receive a fault that the acceptance finds; the next
patch release corrects it and its changelog says so.

## 1. Check the development state

- `git fetch origin`; local `main` is clean and equals `origin/main`.
- The last push run of [CI](TESTING.md) on `main` succeeded. The release workflow runs the whole
  validation again: stable suite with coverage of at least 95 %, minimum Home Assistant release,
  mypy, Ruff and Black, frontend harness, Hassfest, HACS, Graphify snapshot, documentation check.
- No open error that blocks the release. Beta compatibility is not claimed without a test run.

## 2. Prepare

1. Start **Prepare Release** (`release-prepare.yml`) on `main` with the version; `dry_run=true`
   only reports. It pushes the branch `release/<version>` with one commit that changes only the
   manifest version.
2. On that branch, write the changelog: a section `## <version> - YYYY-MM-DD` with changes,
   migration and known limits. Move everything from `Unreleased` into it. This section is the
   text of the release, word for word.
3. Open the pull request with the title `chore(release): <version>`, wait for the required checks
   and squash-merge it.
4. Start **Create Release** with `mode=verify`. It creates nothing.

## 3. Draft (optional)

**Create Release** with `mode=draft` and `expected_sha=<commit>` verifies again and creates or
updates the one unpublished draft from the changelog section. It creates no tag and never changes a
published release.

> Never press **Publish release** on a draft in the GitHub interface. That skips every check of
> this process and tags whatever the draft points to.

## 4. Publish

Start **Create Release** on `main` with:

- `version`: the version,
- `mode`: `publish`,
- `expected_sha`: the verified release commit, which must still be the tip of `main`,
- `confirm`: `publish <version>`.

The run stops unless the repository owner started it, the confirmation matches, the commit is the
release commit of this version, no tag and no published release exist, and the environment
`release` has a required reviewer. It then verifies the commit again and **waits for the approval
of the environment `release`**. The owner approves this in the GitHub interface; an agent never
approves it. After the approval the guard runs once more, the release and its tag are created at
that commit as a regular release marked "latest", and the tag is checked.

Any commit on `main` after the release commit (also a documentation change) makes a new release
commit `chore(release): <version>` necessary, because the guard only releases the tip of `main`.
Run `mode=verify` again on it before publishing.

## 5. Verify after publishing

- `git ls-remote --tags origin <version>` shows the verified release commit.
- `gh release view <version> --json isDraft,isPrerelease,targetCommitish,url` shows neither a
  draft nor a pre-release.
- The manifest at the tag has the version, and HACS offers it.

## 6. Practical acceptance on Home Assistant OS (after publication)

The maintainer accepts the published version on a real installation. It is an open proof until
then, and no report claims otherwise. No workflow and no agent starts this installation.

1. Create a Home Assistant backup.
2. Update Adaptive Areas through HACS to the published version (the normal update path, which also
   makes HACS follow releases again). Restart Home Assistant and note its version.
3. Check the Control Center, automatic and manual control of lights, switch groups and climate,
   the start-up behaviour (no automatic command before Home Assistant has started), and the
   behaviour after a reload and after a restart.
4. Record the result. A passed acceptance is entered in `docs/CURRENT_STATE.md` through a normal
   documentation pull request; it does not change the release.

**If a fault is found:** document it reproducibly and do not touch the published release. Fix it
through a normal pull request, then prepare the next patch version (**Prepare Release** with a
higher version) and run the process again; its changelog names the fault and the version that
fixes it. A critical fault is assessed at once: the owner decides whether to warn users (for
example in an issue) before the patch is out. Restoring the backup is the user's own step (see
Rollback).

## If a release run fails

Nothing is repaired automatically. Read the failed step, then check what exists
(`gh release view <version>`, `git ls-remote --tags origin <version>`).

| Where it failed | What exists | What to do |
| --- | --- | --- |
| Guard, verification or approval | Nothing | Fix through a pull request and start again. |
| Publish step | Usually nothing | Check both commands above; if both are empty, start again. |
| Publish step, tag without release | A tag | Stop. The owner decides; the guard refuses the existing tag, and no tag is moved or deleted. |
| Tag check after publishing | A release | Stop. Do not move the tag; correct with the next patch version. |

## Rollback

- A published version is not replaced: no moved tag, no overwritten assets, no reused number. A
  fault is corrected with the next patch version.
- Withdrawing a GitHub release does **not** reset any installation. Installed systems keep the
  version until their user changes it.
- Going back on Home Assistant OS is the user's own step: restore the backup made before the
  update. Installing an older version through HACS does not undo stored changes; a release that
  cannot read the current config entry version will not load it.
- No workflow touches a user's installation.

## Repository settings

The workflows cannot set these themselves; the owner does, once.

1. **Required.** Settings → Environments → `release`: add the owner as required reviewer, leave
   "Prevent self-review" off (there is one maintainer), and allow deployments from `main` only.
   Without a required reviewer, `mode=publish` fails.
2. **Recommended.** A tag ruleset for all tags that blocks updates and deletions, without bypass.
   Do not restrict creation, or the workflow can no longer create the tag.
3. **Recommended.** Enable immutable releases, so that a published release and its tag are locked.

## Limits of these safeguards

Anyone with write access can still create a tag or a release by hand (interface or API), edit a
workflow through a merged pull request or change the settings above. That includes tools that act
with the owner's credentials. The approval is only a personal one if the owner gives it
themselves. The interplay with GitHub (environment approval, draft update, publication) is covered
by offline tests only; the first real `publish` run is its first end-to-end test.
