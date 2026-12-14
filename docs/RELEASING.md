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

## 3. Practical acceptance on Home Assistant OS

The version is not published yet, so the maintainer installs the release commit itself:

1. Create a Home Assistant backup.
2. In Developer tools, call the action `update.install` on the HACS update entity of Adaptive Areas
   with `version` set to the full commit SHA, then restart Home Assistant. HACS documents this as
   an advanced option of the action; it has not been tried with this repository yet.
3. Check the Control Center, automatic and manual control of lights, switch groups and climate, and
   the behaviour after a reload and after a restart. Note the Home Assistant version.

No workflow and no agent starts this installation.

**If a fault is found:** fix it through a normal pull request. Then merge a second release pull
request `chore(release): <version>` that updates the changelog section of the version (and its
date). Run `mode=verify` again, install the new commit and repeat the acceptance. The version
number stays, because it was never published.

## 4. Draft (optional)

**Create Release** with `mode=draft` and `expected_sha=<commit>` verifies again and creates or
updates the one unpublished draft from the changelog section. It creates no tag and never changes a
published release.

> Never press **Publish release** on a draft in the GitHub interface. That skips every check of
> this process and tags whatever the draft points to.

## 5. Publish

Start **Create Release** on `main` with:

- `version`: the version,
- `mode`: `publish`,
- `expected_sha`: the accepted commit, which must still be the tip of `main`,
- `confirm`: `publish <version>`.

The run stops unless the repository owner started it, the confirmation matches, the commit is the
release commit of this version, no tag and no published release exist, and the environment
`release` has a required reviewer. It then verifies the commit again and **waits for the approval
of the environment `release`**. The owner approves this in the GitHub interface; an agent never
approves it. After the approval the guard runs once more, the release and its tag are created at
that commit as a regular release marked "latest", and the tag is checked.

## 6. Verify after publishing

- `git ls-remote --tags origin <version>` shows the accepted commit.
- `gh release view <version> --json isDraft,isPrerelease,targetCommitish,url` shows neither a
  draft nor a pre-release.
- The manifest at the tag has the version, and HACS offers it. Install it once on the test system,
  so that HACS follows releases again.
- Remove the merged release branch and its worktree after a merge-status check.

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
