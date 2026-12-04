# CI failure diagnosis

Verify the repository before any `gh` query (it must print `frandle82/adaptive-areas`):

```bash
gh repo view --json nameWithOwner -q .nameWithOwner
gh run list --limit 5
gh run view <run_id> --log-failed
```

| Workflow | What it runs | Local reproduction |
| --- | --- | --- |
| `pytest.yml` stable | `tox -e ha-stable` | `scripts/test stable` |
| `pytest.yml` beta | `tox -e ha-beta` | `scripts/test beta` |
| `lint.yml` | `tox -e lint` | `scripts/lint` |
| `commitlint.yml` | `scripts/validate_commit.py` | same script |
| `validation.yaml` | Hassfest and HACS | not reproducible locally without those tools |

A beta job that fails at dependency resolution has run **no tests**: see `docs/TESTING.md`
("Beta test job status"). It is not a pass, and no earlier release exception carries over. Do not
change pins, CI configuration or tests to hide it without an explicit order.
