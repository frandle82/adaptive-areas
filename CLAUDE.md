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
| Code, architecture, dependency and impact analysis | general `graphify` skill |
| Backend, config flow, registries, migrations, translations, presence, lights | `home-assistant` |
| Panel, dashboard texts and DTOs, visual checks | `dashboard` |
| Tests, lint, review, CI failures | `quality-assurance` |

Release readiness: `/prepare-release`.

## Graphify project rules

Use the general `graphify` skill before every functional code change, bug fix and refactoring.
Before querying it, compare `graphify-out/graph.json`'s `built_at_commit` with `HEAD` and check the
working tree. Never present an outdated analysis as the current project state.

- Prefer `graphify update .` for code-only changes; it is incremental and does not call a model.
- Run a full semantic extraction only when changed documents or missing semantic relationships
  actually require it, after considering the token cost. Documentation changes alone do not
  automatically justify a full extraction.
- Verify cited files and lines. A missing node or edge is not proof that no dependency exists;
  check the source as well. Treat `INFERRED` edges as hypotheses.
- The minified panel JavaScript has unreliable method attribution. JSON and YAML primarily expose
  structure, and panel-to-backend WebSocket calls are not reliable cross-language edges; verify
  message types in the panel and `websocket.py` directly.
- `graphify-out/` is local and ignored. Do not install Graphify, add hooks or change global Claude
  files automatically.

The general skill is intentionally not copied into this repository. On another computer it may
need to be set up separately. A fresh clone must remain usable without it; if it is unavailable,
inspect the source directly and report that no current Graphify analysis was used.
