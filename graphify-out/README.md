# Versioned Graphify snapshot

A code-only dependency graph of this repository. It is a navigation aid; it replaces
neither reading the source nor tests.

| File | Content |
| --- | --- |
| `graph.json` | Directed graph, one node or link per line |
| `snapshot.json` | Graphify version, source commit, graph checksum, graph.html checksum and the SHA-256 of every source file |
| `graph.html` | Native output of `graphify export html` for exactly this `graph.json` (needs internet, see below) |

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

The rebuild also runs Graphify's own `graphify export html --graph graph.json` on the new `graph.json` (twice, and refuses to write if the two pages differ). `--check` needs no Graphify: it fails when `graph.html` is missing or differs from the recorded checksum. Commit `graph.html` together with the other snapshot files.

`graphify query`, `explain`, `path` and `affected` read the snapshot directly.
`graphify update .` and a full `/graphify` run rewrite `graph.json` in another form;
restore it with `git restore graphify-out/graph.json` and use the script instead.

## Interactive page (`graph.html`)

**Graphify is operated through the official skill of Graphify-Labs. The HTML visualisation is created natively by Graphify and not by a project specific generator.** The command is `graphify export html [--graph PATH] [--labels PATH] [--node-limit N] [--no-viz]` (Graphify 0.9.115).

- **What it shows:** above 5000 nodes (this graph has 7797 nodes and 22096 links) Graphify writes the aggregated community view: one node per community (242 of them), 1238 aggregated cross-community edges, colours per community, search by name, click for details and neighbours, hover, community hulls and a select-all checkbox. Node-level detail is not in the page: use `graph.json`, `graphify query|explain|path|affected` or `graphify export obsidian`. `--node-limit 10000` would embed every node, but gives a 10 MB page, a physics hairball that takes seconds to settle and no way to read dependencies; it is not committed.
- **Labels:** communities are named `Community N`; the committed snapshot has no curated labels (`--labels` accepts a file, none is maintained here). The legend list is empty in the aggregated view (Graphify sets `LEGEND = []`).
- **Reproducible:** two runs give identical bytes (verified); `scripts/graphify_snapshot.py` runs the export twice and records the SHA-256.
- **Offline: not supported.** The page loads vis-network 9.1.6 from `https://unpkg.com/` (with a SHA-384 integrity hash). Without internet the page stays blank (`vis is not defined`; checked in headless Chrome with the network switched off). Graphify 0.9.115 has no option to embed the library, and no second viewer is built as a workaround. If offline reading matters, use `graphify query` or `graph.json`.
- **Comparison with fschubi/shutter_pilot:** its `graphify-out/graph.html` is the same native export (same template and CDN, 0.9.x) of a much smaller graph, so it shows individual nodes. The presentation is therefore the same kind of page; only the graph size decides between node view and community view.

Tests: `tests/test_graphify_html.py` and `node tests/frontend/graph-html.mjs` (needs Node, Chrome and CDN access; without the CDN it exits with code 3 = skipped).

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
- `graph.html` shows the same graph, so it has the same blind spots: no edge in it does not mean no dependency.
