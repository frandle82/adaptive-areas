---
name: quality-assurance
description: Testing and review for Adaptive Areas - choose and run Python tests, frontend browser harness, Ruff, Black, tox and pre-commit, regression tests, code review, CI failure diagnosis, compatibility and security checks. Use when verifying a change, reviewing a diff or analysing a failed CI run.
---

# Quality assurance

Commands, supported versions and mappings are maintained in `docs/TESTING.md`; use them, do not
copy them.

## Select checks

| Change | Run |
| --- | --- |
| Backend behaviour | affected `tests/test_*.py`; `scripts/test stable` for broad changes |
| Config flow, stored options, entry version | flow and entry-version tests (`test_legacy_entry_rejection.py`) plus the above |
| WebSocket contract or DTO | backend tests, `tests/test_frontend_fixtures.py`, browser harness |
| Panel or dashboard texts | `node tests/frontend/run.mjs`, `node tests/frontend/cold-start.mjs` |
| Harness runner itself | `node tests/frontend/runner-selftest.mjs` |
| Any code or JSON | `scripts/lint` (pre-commit: Ruff, Black, JSON checks) |
| Documentation only | links, paths and diff review |

Targeted run: `.tox/ha-stable/bin/pytest -q tests/test_<area>.py`.

Behaviour changes need regression tests; a bug fix needs a test that fails without it. Never weaken
an assertion to make a test pass. Report what ran, with results, and what was skipped and why.

## Review

Use [references/review-checklist.md](references/review-checklist.md) on the full diff.

## CI failures

Follow [references/ci.md](references/ci.md).
