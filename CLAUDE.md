# Adaptive Areas – Claude Code

Shared rules for all agents:

@AGENTS.md

## Claude Code specifics

- Do not use `--dangerously-skip-permissions`.
- Keep Claude Code's permission prompts enabled. Do not add broad command allowlists.

## Skills

When a task matches, load the skill with the Skill tool before working on it, including for pure
questions. Reading its `SKILL.md` as a file does not count.

| Task | Skill |
| --- | --- |
| Code, architecture, dependency and impact analysis | `graphify-adaptive-areas` |
| Backend, config flow, registries, migrations, translations, presence, lights | `home-assistant` |
| Panel, dashboard texts and DTOs, visual checks | `dashboard` |
| Tests, lint, review, CI failures | `quality-assurance` |

Release readiness: `/prepare-release`.

Graphify is mandatory before every functional code change, bug fix and refactoring, through
`graphify-adaptive-areas`. Do not use a generic `graphify` skill for this repository.
