#!/usr/bin/env python3
"""Generate `graphify-out/graph.html`, an offline viewer for the versioned graph.

The page is generated from `graphify-out/graph.json` only: same nodes, same links, no
second data source and no new analysis. It is one self-contained file (no CDN, no server,
no library) and reproducible: the same `graph.json` always gives the same bytes.

    python3 scripts/graphify_html.py            # write graphify-out/graph.html
    python3 scripts/graphify_html.py --check    # fail if graph.html differs from graph.json

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
GRAPH = ROOT / "graphify-out" / "graph.json"
HTML = ROOT / "graphify-out" / "graph.html"
TEMPLATE = Path(__file__).resolve().parent / "graphify_viewer.html"
PLACEHOLDER = "/*GRAPH_DATA*/"

# Order is part of the format: the viewer indexes into it.
TYPES = ["file", "class", "function", "test", "doc", "concept"]
CONFIDENCE = {"EXTRACTED": 0, "INFERRED": 1}


def classify(node: dict, has_methods: bool) -> str:
    """Return the viewer type of one graph node.

    concept: external name (no source file); doc: docstring rationale node;
    test: any code node below tests/; file: node named like its source file;
    class: Graphify callable class or a node with methods; function: the rest.
    """
    kind = node.get("file_type")
    if kind == "concept":
        return "concept"
    if kind == "rationale":
        return "doc"
    source = node.get("source_file") or ""
    if source.startswith("tests/"):
        return "test"
    if source and node.get("label") == source.rsplit("/", 1)[-1]:
        return "file"
    if node.get("_callable_class") or has_methods:
        return "class"
    return "function"


def build_data(graph_bytes: bytes) -> dict:
    """Return the compact data structure embedded in the page."""
    graph = json.loads(graph_bytes)
    nodes, links = graph["nodes"], graph["links"]
    files = sorted(
        {n["source_file"] for n in nodes if n.get("source_file")}
        | {link["source_file"] for link in links if link.get("source_file")}
    )
    file_index = {name: i for i, name in enumerate(files)}
    relations = sorted({link["relation"] for link in links})
    relation_index = {name: i for i, name in enumerate(relations)}
    with_methods = {link["source"] for link in links if link["relation"] == "method"}
    node_index = {node["id"]: i for i, node in enumerate(nodes)}
    return {
        "meta": {
            "graphify_version": graph.get("graph", {}).get("graphify_version", ""),
            "schema_version": graph.get("graph", {}).get("schema_version", 0),
            "graph_sha256": hashlib.sha256(graph_bytes).hexdigest(),
            "nodes": len(nodes),
            "links": len(links),
        },
        "types": TYPES,
        "relations": relations,
        "files": files,
        "nodes": [
            [
                node["id"],
                node.get("label", ""),
                TYPES.index(classify(node, node["id"] in with_methods)),
                file_index.get(node.get("source_file") or "", -1),
                node.get("source_location") or "",
                node.get("community", -1),
            ]
            for node in nodes
        ],
        "edges": [
            [
                node_index[link["source"]],
                node_index[link["target"]],
                relation_index[link["relation"]],
                CONFIDENCE.get(link.get("confidence", "EXTRACTED"), 0),
                file_index.get(link.get("source_file") or "", -1),
                link.get("source_location") or "",
            ]
            for link in links
        ],
    }


def embed(data: dict) -> str:
    """Serialise for a `<script type="application/json">` element.

    `ensure_ascii` escapes every non-ASCII character (and U+2028/2029); `<`, `>` and `&`
    are escaped as well, so no graph text can close the script element or start markup.
    """
    text = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def render_text(graph_bytes: bytes, template_path: Path = TEMPLATE) -> str:
    """Return the complete page for the bytes of one graph.json."""
    template = template_path.read_text(encoding="utf-8")
    if template.count(PLACEHOLDER) != 1:
        raise ValueError(f"template must contain {PLACEHOLDER} exactly once")
    return template.replace(PLACEHOLDER, embed(build_data(graph_bytes)))


def render(graph_path: Path = GRAPH, template_path: Path = TEMPLATE) -> str:
    """Return the complete page for one graph.json file."""
    return render_text(graph_path.read_bytes(), template_path)


def write(graph_path: Path = GRAPH, html_path: Path = HTML) -> Path:
    """Write the page next to graph.json; unchanged content is not rewritten."""
    page = render(graph_path)
    if not html_path.is_file() or html_path.read_text(encoding="utf-8") != page:
        html_path.write_text(page, encoding="utf-8", newline="\n")
    return html_path


def check(graph_path: Path = GRAPH, html_path: Path = HTML) -> list[str]:
    """Return the problems of graph.html (empty when it matches graph.json)."""
    if not html_path.is_file():
        return [f"missing: {html_path.name}"]
    if html_path.read_text(encoding="utf-8") != render(graph_path):
        return ["graph.html differs from what graph.json generates"]
    return []


def main() -> int:
    """Write graph.html, or check it with --check."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare, do not write")
    parser.add_argument("--graph", type=Path, default=GRAPH, help="input graph.json")
    parser.add_argument("--output", type=Path, default=HTML, help="output graph.html")
    args = parser.parse_args()
    if args.check:
        problems = check(args.graph, args.output)
        for problem in problems:
            print(problem)
        print("graph.html is stale." if problems else "graph.html matches graph.json.")
        return 1 if problems else 0
    path = write(args.graph, args.output)
    print(f"Wrote {path} ({path.stat().st_size} bytes).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
