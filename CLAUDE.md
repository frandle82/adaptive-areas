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

Releases are stable versions only and agent-controlled in two phases: `/prepare-release <version>` (prepares and reports, never publishes) and `/publish-release <version>` (only after an explicit publish order for that version); a dry run (`dry_run=true`) only reports and authorises nothing. See `docs/RELEASING.md`.

CI: the full integration suite runs for changes inside `custom_components/`, central test infrastructure and test environment files; everything else gets targeted checks; see `docs/TESTING.md`, "CI". `main` is protected by a ruleset; do not bypass it. After a merge, remove the development branch, its local branch and its worktree (check the merge status first).

## Graphify coding workflow

Mandatory before every functional code change, bug fix and refactoring. Activating the skill alone
does not satisfy it: the result must be a traceable dependency analysis.

**Before editing**

1. Confirm the worktree being changed (`git rev-parse --show-toplevel`, branch, `HEAD`, status).
   Roles are listed in `docs/HANDOVER.md`. Switch worktrees deliberately, never by accident.
2. Run every Graphify command inside that worktree (`cd <root> && graphify …`); the shell may
   start elsewhere. Never reuse another worktree's graph.
3. Check freshness: `built_at_commit` against `HEAD`, and code changed since the last build.
   If a local working graph is stale, run `GRAPHIFY_NO_BACKUP=1 graphify update .` (incremental, no
   model call); it overwrites the tracked `graph.json`, so restore that file before committing.
   The versioned snapshot has no `built_at_commit`: run
   `python3 scripts/graphify_snapshot.py --check`. For a local working graph, an update that
   changes no structure leaves `built_at_commit` behind `HEAD`: compare the hashes in
   `graphify-out/manifest.json` before calling it stale.
4. Load the general `graphify` skill.
5. Analyse with the command that fits the question: `explain` (direct neighbours),
   `affected --depth 3` (indirect dependents), `path` (how two symbols connect), `query`
   (narrow open questions).
6. Name direct and indirect dependencies, lifecycle cleanup and the regression tests to run.
7. Verify the decisive results in source and tests, including a text search for callers.

**During editing:** reuse the verified scope. Analyse again only for a new interface, a new
dependency or an unexpected effect, not after every file edit.

**After each logical code patch:** run the update, re-check affected dependencies, compare them
with the Git diff, run the matching tests and state remaining gaps. Graphify never replaces
tests or source review.

**Known traps**

- Pass `path/to/file.py::symbol` when a name may be ambiguous. `affected` with a bare name can
  silently answer for a documentation node and list no code callers, with exit code 0.
- `path` follows edge direction; add `--undirected` when the link runs through imports.
- Broad `query` calls are truncated; narrow them instead of reading a cut result as complete.
- `update` refreshes code structure only. Meaning extracted from documents stays at the last
  semantic build, so read documents directly. Run a full semantic extraction only when missing
  relationships require it and the token cost is justified.
- Use `--force` only after proving that a deleted or renamed source remains in the graph.
- In a local graph that includes YAML, node IDs can collide when list items share a key name, so
  distinct entries may merge into one node.
- The minified panel JavaScript has unreliable method attribution; JSON and YAML mainly expose
  structure; panel-to-backend WebSocket calls are not edges. Check message types in the panel and
  `websocket.py`.
- An edge cites one line per caller; search the text for further call sites in the same function
  or file.
- A missing edge does not prove there is no dependency. Treat `INFERRED` edges as hypotheses.
- `graphify-out/` holds a versioned snapshot (see `graphify-out/README.md`). Working files stay ignored. `graphify update` rewrites
  `graph.json`: restore it before committing unrelated work, and refresh it only with
  `scripts/graphify_snapshot.py`, which also writes `graphify-out/GRAPH_TREE.html` and `graph.html` with Graphify's native `graphify tree` and `graphify export html` (both need a CDN and stay blank offline). Entry points per topic and the query commands are in that README. Graphify is operated through the official skill of Graphify-Labs; the HTML visualisation is created natively by Graphify, not by a project specific generator. Do not install Graphify, add hooks or change global Claude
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
