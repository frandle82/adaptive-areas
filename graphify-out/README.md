# Versioned Graphify snapshot

A code-only dependency graph of this repository. It is a navigation aid; it replaces
neither reading the source nor tests.

| File | Content |
| --- | --- |
| `GRAPH_TREE.html` | **Start here:** folders, files, classes and functions (native `graphify tree`, needs internet) |
| `graph.html` | Overview of the communities and their links (native `graphify export html`, needs internet) |
| `graph.json` | Directed graph, one node or link per line; the data behind all commands |
| `snapshot.json` | Graphify version, source commit, checksums of the graph, both pages and every source file |

Nothing else in this directory is tracked.

## What it describes

- Graphify 0.9.115, AST extraction only, no model calls.
- All git-tracked `*.py`, `*.js`, `*.mjs` and `*.cjs` files: integration, tests, scripts
  and frontend.
- `source_commit` in `snapshot.json` is the last commit that changed these files when the
  snapshot was built. A squash merge or rebase can remove that commit; the per-file
  checksums remain the proof of which sources are described.

## Finding your way

All commands run in the repository root and read the committed `graph.json`. They need
Graphify 0.9.115; the two pages do not.

**Which files and functions exist?** Open `GRAPH_TREE.html` in a browser and expand
folder by folder (drag to move, scroll to zoom). Do not use **Expand All**: it opens about 9000
nodes and takes around 25 seconds. The page has no search and shows no dependencies.

**Which files belong to a topic?** Paths are relative to `custom_components/adaptive_areas/`.

| Topic | Entry files |
| --- | --- |
| Setup, config entry, runtime, reload and unload | `__init__.py`, `global_entry.py`, `runtime_data.py`, `helpers/lifecycle.py` |
| Areas and Meta Areas | `base/adaptive.py`, `base/entities.py` |
| Presence and area states | `binary_sensor/presence.py`, `helpers/sources.py`, `helpers/brightness.py` |
| Lighting | `light.py`, `helpers/light_priority.py`, `helpers/light_ownership.py`, `helpers/light_hierarchy.py`, `helpers/meta_light_control.py` |
| Switch groups | `switch/group_control.py`, `switch/__init__.py` |
| Climate control | `switch/climate_control.py`, `helpers/climate_override.py`, `helpers/climate_profile.py` |
| Fan, cover and media player | `switch/fan_control.py`, `fan.py`, `cover.py`, `media_player/area_aware_media_player.py` |
| Sensors and aggregation | `sensor/__init__.py`, `helpers/aggregate_catalog.py`, `helpers/aggregate_selection.py` |
| Control Center and WebSocket | `websocket.py`, `dashboard.py`, `dashboard_texts.py`, `frontend/adaptive-areas-panel.js` |
| Decision Trace and diagnostics | `helpers/decision_trace.py`, `diagnostics.py`, `system_health.py` |
| Configuration and validation | `area_config.py`, `config_flow.py` |

**What is connected to a file or function?** Name files with their full path, functions as
`path::name`.

```sh
F=custom_components/adaptive_areas/switch/group_control.py
graphify explain "$F" --all                  # direct neighbours, both directions
graphify affected "$F" --depth 2             # who depends on it (check before a change)
graphify path custom_components/adaptive_areas/websocket.py "$F" --undirected
graphify query "manual override" --seed "$F" --depth 1
```

**A clickable dependency view of one part.** The whole graph is above Graphify's limit for a
node page, the integration alone is below it. Write it outside the repository:

```sh
OUT=$(mktemp -d)
graphify extract custom_components/adaptive_areas --code-only --out "$OUT"
graphify export html --graph "$OUT/graphify-out/graph.json"   # writes $OUT/graphify-out/graph.html
```

The page has a search and shows the neighbours of a clicked node. As a whole it is a dense
network: search for a file or function instead of reading it. `extract` takes one folder, so
`…/switch` or `…/helpers` give smaller pages without the links that leave the folder.
`graphify tree --graph "$OUT/graphify-out/graph.json"` is the tree of the integration alone.

## Check and update

```sh
# Standard library and git only
python3 scripts/graphify_snapshot.py --check

# Rebuild: commit the sources first, then run with the Python of Graphify 0.9.115
"$(uv tool dir)/graphifyy/bin/python" scripts/graphify_snapshot.py
```

Commit the rebuilt files separately from the source change.

The rebuild also runs Graphify's own `graphify export html` and `graphify tree` on the new `graph.json` (each twice, and refuses to write if the results differ). `--check` needs no Graphify: it fails when a page is missing or differs from the recorded checksum, or a source file changed. Commit all snapshot files together. CI runs the check and the Graphify tests with the same Graphify version.

`graphify query`, `explain`, `path` and `affected` read the snapshot directly.
`graphify update .` and a full `/graphify` run rewrite `graph.json` in another form;
restore it with `git restore graphify-out/graph.json` and use the script instead.

## The two pages

Graphify is operated through the official skill of Graphify-Labs. Both pages are created natively by Graphify and not by a project specific generator.

- **Why `graph.html` shows communities:** above 5000 nodes Graphify writes one node per community
  instead of one per symbol. No relationship is dropped from `graph.json`.
- **Community names:** each community is named after its most connected member (Graphify's
  deterministic hub labeler, no model call), usually a file or class. Communities come from
  link structure, not from folders, and their numbers may change between snapshots.
- **Offline: not supported.** `graph.html` loads vis-network from unpkg.com (with an integrity
  hash), `GRAPH_TREE.html` loads D3 from d3js.org (without one). Without internet both stay
  empty. Graphify 0.9.115 has no option to embed the libraries.
- **Not used:** `graphify export callflow-html`. Without a hand-written section file it files this
  project under Graphify's own sections ("Extraction Pipeline", "CLI & Skill Installers"), and a
  section file would refer to community numbers that change.
- `graphify tree` ignores `--top-k-edges` and cuts a node after 200 children by default; the
  snapshot is built with `--max-children 1000`.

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
