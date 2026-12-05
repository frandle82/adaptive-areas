# Versioned Graphify snapshot

A code-only dependency graph of this repository. It is a navigation aid; it replaces
neither reading the source nor tests.

| File | Content |
| --- | --- |
| `graph.json` | Directed graph, one node or link per line |
| `snapshot.json` | Graphify version, source commit, graph checksum and the SHA-256 of every source file |

Nothing else in this directory is tracked.

## What it describes

- Graphify 0.9.115, AST extraction only, no model calls.
- All git-tracked `*.py`, `*.js`, `*.mjs` and `*.cjs` files: integration, tests, scripts
  and frontend.
- `source_commit` in `snapshot.json` is the last commit that changed these files when the
  snapshot was built. A squash merge or rebase can remove that commit; the per-file
  checksums remain the proof of which sources are described.

## Check and update

```sh
# Standard library and git only
python3 scripts/graphify_snapshot.py --check

# Rebuild: commit the sources first, then run with the Python of Graphify 0.9.115
"$(uv tool dir)/graphifyy/bin/python" scripts/graphify_snapshot.py
```

Commit the rebuilt files separately from the source change.

`graphify query`, `explain`, `path` and `affected` read the snapshot directly.
`graphify update .` and a full `/graphify` run rewrite `graph.json` in another form;
restore it with `git restore graphify-out/graph.json` and use the script instead.

## Known limits

A missing link does not prove that there is no dependency.

- JSON, YAML, TOML, translations, documentation and images are not included.
- No links between frontend and backend: WebSocket message types are plain strings. Check
  `adaptive-areas-panel.js` against `websocket.py` by hand.
- Home Assistant calls platform setup, registry listeners, event filters, state callbacks
  and flow steps dynamically. Their callers are often missing.
- Pytest fixtures used as test parameters are not linked to their tests. Direct calls of
  helpers such as `init_integration` are.
- `INFERRED` links (`uses`, `indirect_call`, some `calls` and `references`) are
  hypotheses; read the cited line.
- Method attribution inside the minified panel file is unreliable.
- Isolated nodes and nodes without a source file (external names) are expected.
