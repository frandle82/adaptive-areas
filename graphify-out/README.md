# Versioned Graphify snapshot

A code-only dependency graph of this repository. It is a navigation aid; it replaces
neither reading the source nor tests.

| File | Content |
| --- | --- |
| `graph.json` | Directed graph, one node or link per line |
| `snapshot.json` | Graphify version, source commit, graph checksum, graph.html checksum and the SHA-256 of every source file |
| `graph.html` | Offline interactive viewer of exactly this `graph.json` (one self-contained file) |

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

The rebuild also regenerates `graph.html` from the new `graph.json`; `--check` fails when `graph.html` is
missing, stale or differs from the recorded checksum. To regenerate only the page (for example after changing
the viewer template `scripts/graphify_viewer.html`): `python3 scripts/graphify_html.py` (standard library only;
`--check` compares without writing). Commit `graph.html` together with the other snapshot files.

`graphify query`, `explain`, `path` and `affected` read the snapshot directly.
`graphify update .` and a full `/graphify` run rewrite `graph.json` in another form;
restore it with `git restore graphify-out/graph.json` and use the script instead.

## Interactive viewer (`graph.html`)

Open the file in a browser (double click, or `open graphify-out/graph.html`). It works offline: one file, no CDN,
no server, no library, no network request. Graphify 0.9.115's own `export html` was not used: it loads vis-network
from a CDN and shows only an aggregated community view for graphs above 5000 nodes.

- **Data:** the page embeds `graph.json` in compact form (all nodes and all links, with ids, labels, files, lines,
  relations and confidence); it adds no relation and no node. The sidebar shows the graph checksum.
- **Overview:** one node per source file (squares = product files, triangles = test files), links aggregated per
  file pair; the slider hides weak links. Select a file to see what it depends on and what uses it; double click or
  *Open file contents* shows its classes and functions.
- **Detail view:** a node plus its neighbours (at most 400 nodes on screen). Double click, or *Add neighbours*, adds
  more. Orange edges leave the selected node (it uses), blue edges enter it (it is used by); dashed edges are
  INFERRED. The selection panel lists all outgoing and incoming edges with relation and confidence; click one to
  follow it.
- **Search** (also `/`): name, id or file path; filters by node type (file, class, function, test, doc, concept) and by
  edge type; zoom with the wheel or +/-, pan by dragging, *Fit*, *Reset*, *Re-layout*, light/dark theme.
- **Legend:** square = file, diamond = class, circle = function, triangle = test, hexagon = doc (docstring),
  star = concept (external name). Docs are hidden by default.
- **Scale:** indices are built once; only the overview (about 240 nodes) or a small subgraph is drawn, never the
  whole graph. Measured in headless Chrome on the full 7760 nodes and 22019 links: page ready in about 0.1 s.
- **Reproducible:** no timestamps or random values; generating twice gives identical bytes, and unchanged content is
  not rewritten.
- **Safety:** graph text is written with `textContent` only and embedded with `<`, `>`, `&` and non-ASCII escaped;
  nothing from the graph is executed.

Tests: `tests/test_graphify_html.py` (generator, data, escaping, determinism, snapshot) and the browser checks
`node tests/frontend/graph-viewer.mjs` (needs Node and Chrome; pytest runs it when both exist).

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
- The viewer shows the same graph, so it has the same blind spots: no edge in `graph.html` does not mean no dependency.
