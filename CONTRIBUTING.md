# Contribution guidelines

Contributing to this project should be as easy and transparent as possible, whether it's:

- Reporting a bug
- Discussing the current state of the code
- Submitting a fix
- Proposing new features
- Helping with translation

## GitHub is used for (almost) everything

GitHub is used to host code, track issues and feature requests, and accept pull requests. Translation updates are accepted as pull requests as well.

Pull requests are the best way to propose changes to the codebase.

1. Fork the repo and create your branch from `main`.
2. If you've changed (or added) something, update the documentation.
3. Make sure your code lints (using `scripts/lint`).
4. Test your contribution (using `scripts/test`). Contributions that don't provide tests may take longer to be incorporated.
5. Issue that pull request!

## Branches and pull requests

- A pull request belongs to one temporary development branch. After the squash merge the branch is removed: GitHub deletes the remote branch automatically (repository setting), and the local branch and its worktree are removed afterwards with `git worktree remove` and `git branch -d` (a squash merge needs `-D` after comparing the diff with `main`).
- Check the merge status before removing anything. Never delete a branch with unmerged work, a backup branch, a Dependabot branch or a branch that a worktree still uses.
- A long-lived branch needs a recorded reason. Backups are not deleted automatically.

## Continuous integration

The full Home Assistant integration suite runs on pull requests when a file inside `custom_components/` changed, when central test infrastructure (`tests/conftest.py`, helpers that many tests import) changed, or when the test environment or coverage configuration changed. Other changes get the checks that fit them (see `docs/TESTING.md`, "CI"). Beta compatibility is checked separately by `beta.yml`.

### Branch protection

`main` is protected by the ruleset "Protect main": pull requests only, squash merge only, no force push, no deletion, no administrator bypass, branch must be up to date, required checks `CI result` and `Validate commits and PR title` from GitHub Actions. There is no bypass actor: not for administrators and not for automation (GitHub does not allow the Actions app as a bypass actor in a personal repository). Direct pushes to `main` are impossible; a release therefore reaches `main` through its own pull request (see "Releases").

## Commit messages

This repository uses [Conventional Commits](https://www.conventionalcommits.org/). Stage the files that belong to the commit and use the helper to validate the message and run all configured hooks:

```bash
git add <files>
scripts/commit "feat(area): add occupancy strategy"
```

Supported types are `build`, `chore`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `revert`, `style`, and `test`. Pull-request titles and all commits are validated in CI.

## Releases

Releases are controlled by instructions to the maintainer's agent (Claude Code); nobody has to work in the GitHub interface. They have two phases that are authorised separately. The release commit is always the squash merge of a pull request, so it is part of the history of `main`, and the protection of `main` stays fully in force (no bypass, no direct push, no force push).

| Phase | Order (example) | What happens | What never happens |
| --- | --- | --- | --- |
| 1 Prepare | "Prepare version 1.7.0-rc.20." | The **Prepare Release** workflow creates the branch `release/<version>` with one `chore(release): <version>` commit that changes only the manifest version. The agent adds the changelog entry, opens the pull request, waits for the required checks, merges it only if the order says so, runs `release.yml` with `verify_only` and delivers the approval report. | tag, release, publication |
| 2 Publish | "Publish version 1.7.0-rc.20." | The agent rechecks version and `main`, re-verifies if `main` changed, and runs **Create Release** with the verified commit as `expected_sha`. The workflow publishes the release and its tag at exactly that commit and reports the tag SHA. | commit, push, moving or overwriting a tag |

Three orders cover the whole process; the maintainer needs nothing in the GitHub interface:

| Order | Effect |
| --- | --- |
| "Prüfe die Vorbereitung von Version X im Dry-Run." | Only checks and reports what a preparation would do. Creates nothing. |
| "Bereite Version X vor." | Phase 1 for that version. |
| "Veröffentliche Version X." | Phase 2 for exactly that version. |

A dry run authorises neither a preparation nor a publication, a preparation order never authorises publication, and a publish order covers only the version it names.

**Dry run.** `release-prepare.yml` with `dry_run=true` (locally `scripts/release_guard.py prepare --dry-run`) runs the same checks as the real preparation: it is the same function (`preflight`), so both always agree. The job has `contents: read` only. It reports the requested and current version, the base commit (current or stale), whether tag and branch exist, the version order (a version must be newer than the manifest version), whether the working tree is clean, the files that would change (`manifest.json`) and every blocking problem. It exits with an error if a precondition prevents the preparation. It creates no branch, commit, tag, pull request or release and writes no file.

A preparation order alone never authorises publication. The runbooks are `.claude/commands/prepare-release.md` and `.claude/commands/publish-release.md`.

Version kinds: a suffixed version such as `1.2.3-rc.1` is a pre-release, a stable version such as `1.2.3` a release, and `draft` creates a draft release without a tag. The guards live in `scripts/release_guard.py` and are covered by `tests/test_release_guard.py`.

**Prepare Release** (`release-prepare.yml`, only on `main`) refuses an invalid version, a version that is not newer than the one `main` has, an existing tag or branch, and a base that is not the tip of `main`. It pushes only a new branch.

**Create Release** (`release.yml`, only on `main`) never commits or pushes. It runs these steps in order:

1. `guard`: HEAD is the current tip of `main` and equals `expected_sha`; the manifest has the requested version; the commit subject is `chore(release): <version>` (squash suffix `(#n)` allowed) and changes the manifest; `CHANGELOG.md` has a section for the version; no tag exists.
2. `verify`: the complete `ci.yml` runs fresh on that commit (stable suite with coverage, Lint, HACS, Hassfest, frontend harness, Graphify snapshot, docs). Nothing from an earlier run is reused.
3. `release`: the guard runs again (main may have moved), a published release of the same version stops the run, the release and its tag are created at `github.sha`, and `tag-check` fails the run if the tag does not point to that commit. Concurrent runs queue (`concurrency: release`), and a second run finds the tag and stops.

With `verify_only` the workflow stops after step 2 and creates nothing.

### Release strategy

- Every state handed over for practical acceptance on Home Assistant OS is a GitHub pre-release (the next release candidate), installable through HACS. Development branches are not installed manually.
- The path is the two phases above, with a changelog entry and English release notes. The last stable release stays "Latest".
- Every fix after an acceptance becomes the next release candidate. After a pre-release, development pauses until its acceptance.
- A stable release needs a successful acceptance and its own explicit approval.
- An order to prepare covers branch, pull request, CI check, the merge only if named, and the verification. An order to publish is the only authority for tag and release. Without such an order nothing is released.
- The agent never bypasses the branch protection, disables a required check, merges an untested change, overwrites an existing tag, force-pushes or publishes without approval.
- A failing required check blocks the release. An exception (for example the beta job that cannot resolve its dependencies) is approved for one release only, recorded in the pull request, and never carried over. Beta compatibility is not claimed without a test run.

## Any contributions you make will be under the MIT Software License

In short, when you submit code changes, your submissions are understood to be under the same [MIT License](http://choosealicense.com/licenses/mit/) that covers the project. Feel free to contact the maintainers if that's a concern.

## Report bugs using GitHub's [issues](https://github.com/frandle82/adaptive-areas/issues)

GitHub issues are used to track public bugs.
Report a bug by [opening a new issue](https://github.com/frandle82/adaptive-areas/issues/new/choose); it's that easy!

## Write bug reports with detail, background, and sample code

**Great Bug Reports** tend to have:

- A quick summary and/or background
- Steps to reproduce
  - Be specific!
  - Give sample code if you can.
- What you expected would happen
- What actually happens
- Notes (possibly including why you think this might be happening, or stuff you tried that didn't work)

People *love* thorough bug reports. I'm not even kidding.

## Use a Consistent Coding Style

Use [black](https://github.com/ambv/black) to make sure the code follows the style. (Running `scripts/lint` will run `black`)

## Test your code modification

This custom component is based on [integration_blueprint template](https://github.com/ludeeus/integration_blueprint).

It comes with development environment in a container, easy to launch if you use Visual Studio Code. With this container you will have a stand alone Home Assistant instance running and already configured with the included [`configuration.yaml`](./config/configuration.yaml) file.

If you need help with your environment or understanding the code, open a topic in [GitHub Discussions](https://github.com/frandle82/adaptive-areas/discussions).

## License

By contributing, you agree that your contributions will be licensed under its MIT License.
