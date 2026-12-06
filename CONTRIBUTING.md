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

`main` is protected by the ruleset "Protect main": pull requests only, squash merge only, no force push, no deletion, no administrator bypass, branch must be up to date, required checks `CI result` and `Validate commits and PR title` from GitHub Actions. There is no bypass actor: not for administrators and not for automation (GitHub does not allow the Actions app as a bypass actor in a personal repository). Direct pushes to `main` are impossible; the **Create Release** workflow therefore uses its own `release/<version>` branch.

## Commit messages

This repository uses [Conventional Commits](https://www.conventionalcommits.org/). Stage the files that belong to the commit and use the helper to validate the message and run all configured hooks:

```bash
git add <files>
scripts/commit "feat(area): add occupancy strategy"
```

Supported types are `build`, `chore`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `revert`, `style`, and `test`. Pull-request titles and all commits are validated in CI.

## Releases

Every push to `main` updates a release draft from merged pull requests. To create a draft, pre-release, or final release, run the **Create Release** workflow from GitHub Actions and enter a semantic version without a leading `v`.

- Draft: `1.2.3` or `1.2.3-rc.1`
- Pre-release: a suffixed version such as `1.2.3-beta.1` or `1.2.3-rc.1`
- Release: a stable version such as `1.2.3`

The workflow first verifies the commit it was started on with the complete CI, then validates the version, updates the integration manifest in a `chore(release)` commit and pushes that commit to the branch `release/<version>` (`main` is protected and is not changed by the workflow). The GitHub release and its tag point to that commit. A published release deletes the branch again; a draft keeps it. The version in `main`'s manifest is therefore not changed by a release; change it in a normal pull request when needed. The input `verify_only` runs the verification and stops.

### Release strategy

- Every state handed over for practical acceptance on Home Assistant OS is a GitHub pre-release (the next release candidate), installable through HACS. Development branches are not installed manually.
- The path is pull request, squash merge to `main`, then the **Create Release** workflow, with a changelog entry and English release notes. The last stable release stays "Latest".
- Every fix after an acceptance becomes the next release candidate. After a pre-release, development pauses until its acceptance.
- A stable release needs a successful acceptance and its own explicit approval.
- An explicit order to publish a pre-release covers the pull request, the CI check, the squash merge and the release workflow. Nothing else is covered, and without such an order nothing is released.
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
