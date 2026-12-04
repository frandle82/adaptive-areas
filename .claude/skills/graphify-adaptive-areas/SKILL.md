---
name: graphify-adaptive-areas
description: Code, architecture, dependency and impact analysis for Adaptive Areas with the local Graphify graph. Load this skill with the Skill tool before every functional code change, bug fix or refactoring, for "what depends on / calls / uses X" and "how does X work" questions, for regression test planning, and to check whether the graph is outdated. German triggers - Abhängigkeiten, Auswirkungen, Architektur, "was hängt an".
---

# Graphify in Adaptive Areas

This is the only Graphify definition of this repository. It uses the installed `graphify` command
line tool; it does not copy or reimplement it. `AGENTS.md` takes precedence. Graphify supplements,
and never replaces, tests, static checks or code review.

## When it is mandatory

Query the graph before every functional code change, bug fix and refactoring, and for
architecture investigations, impact analysis and regression test planning.

| Question | Command |
| --- | --- |
| How does a behaviour work, which components take part | `graphify query "<question>"` |
| What depends on a symbol (impact, regression scope) | `graphify affected "<symbol>"` |
| How two components are connected | `graphify path "<A>" "<B>"` |
| One component and its neighbours | `graphify explain "<symbol>"` (`--all` for every edge) |
| Text of a documentation section | `graphify section "<heading>"` |

Exit code 3 means the name is ambiguous (choose a listed candidate), 4 means no match.

Documents that name a symbol create a node of the same name. `affected "<name>"` may then answer
for the document reference only and look as if no code depends on it. Qualify the symbol with its
file: `graphify affected "custom_components/adaptive_areas/helpers/<module>.py::<name>"`.

For regression planning, take the affected modules from `affected` and `path`, then look up the
tests in `tests/` that import or exercise them and the mapping tables in `docs/TESTING.md`.

## Validate every result

- Read the cited file and line before relying on a result.
- Some `INFERRED` edges are mislabelled or wrong; check their evidence.
- A missing node or edge does not prove that no dependency exists. Search the source as well.
- A file listed as a graph source does not mean that all of its content is in the graph. Read
  binding documents (`docs/DECISIONS.md`, `docs/specifications/`) directly.

## Freshness

```bash
python3 -c "import json;print(json.load(open('graphify-out/graph.json'))['built_at_commit'])"
git rev-parse HEAD
git status --short
```

The graph is outdated when `built_at_commit` differs from `HEAD` or uncommitted changes are not
covered. Say so and propose an update.

## Updating (only when asked)

| Need | Command |
| --- | --- |
| Code changed | `graphify update .` (AST only, no model calls) |
| Documents changed, or first build | `graphify extract . --backend claude-cli` (uses model calls) |
| Report and community names | `graphify cluster-only .` |

- No graph is regenerated, and nothing is installed or upgraded, without being asked. If
  `graphify` or the graph is missing, analyse the source directly and say that the graph was not
  used. A fresh clone must work without Graphify.
- `graphify-out/` is local, ignored by Git and never committed.
- Do not run `graphify claude install` or `graphify install --project`, and add no Graphify hooks:
  they create a second skill definition and conflicting instructions.

## Known parser limits

- `custom_components/adaptive_areas/frontend/adaptive-areas-panel.js` is minified into very long
  lines. Method attribution is unreliable there; verify in the source.
- Translation files (`translations/*.json`) and `dashboard_texts/*.json` are not in the graph.
  Search them directly.
- WebSocket calls from the panel to the backend are not edges. Match the message types in the panel
  against `websocket.py` by hand.
- YAML node IDs can collide when list items share a key name, so distinct entries may merge.

## Why this skill has its own name

Claude Code prefers a personal skill over a project skill of the same name, so a project skill
called `graphify` is hidden on machines that have `~/.claude/skills/graphify`. This skill therefore
has a distinct name, and `.claude/settings.json` disables the generic `graphify` skill in this
repository. Global files are not changed.
