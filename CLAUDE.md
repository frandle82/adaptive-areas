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

## Model routing

- **Sonnet, medium (default):** coordinates. Checks graph freshness, updates it, runs concrete
  queries, verifies them against source, selects tests and implements. Raise to high only for
  complex implementation when medium is insufficient, then return to medium.
- **`focused-researcher` (Haiku, low):** bounded read-only search, only when a separate context
  is worth the extra call. It does not update the graph.
- **`architecture-reviewer` (Opus, high):** difficult architecture, complex debugging, high-risk
  migrations or ambiguous cross-module changes. Implementation then returns to Sonnet.

Sonnet hands Opus a compact brief; Opus must not have to rebuild the analysis:

1. One bounded question and what is out of scope.
2. Current Graphify evidence: worktree, `HEAD`, `built_at_commit`, commands and relevant results,
   and which results the source did or did not confirm.
3. File paths with line references.
4. Known architecture boundaries.
5. At most three or four main risks and open questions.

Ask for a verdict per risk with source evidence, a recommendation and required tests. Limit the
question rather than raising `maxTurns`.

For substantial plan-first work, `opusplan` is an optional session model. Reserve `xhigh` for
exceptional risk or uncertainty. Do not escalate because a task touches many files, and never let
model choice bypass Graphify, source verification, tests, safety or compatibility rules. These
routes rely on Claude Code settings and subagent definitions; instructions alone do not switch a
model.
