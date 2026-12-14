#!/usr/bin/env python3
"""Build or check the versioned Graphify snapshot in `graphify-out/`.

`graph.html` and `GRAPH_TREE.html` are the native output of `graphify export html` and
`graphify tree` for the committed `graph.json`. The build runs those commands; `--check`
verifies the recorded SHA-256 of both pages. Communities carry the names of Graphify's own
hub labeler (no model call).

The snapshot is a code-only dependency graph (AST extraction, no model calls) of the
git-tracked Python and JavaScript files. It is bound to the file contents, not to a
commit: `snapshot.json` lists the SHA-256 of every source file.

`--check` needs only the standard library and git. Building needs the Graphify
version named in `GRAPHIFY_VERSION`; run it with the Python of that installation.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

GRAPHIFY_VERSION = "0.9.115"
SOURCE_PATTERNS = ("*.py", "*.js", "*.mjs", "*.cjs")

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "graphify-out"
GRAPH = OUTPUT / "graph.json"
SNAPSHOT = OUTPUT / "snapshot.json"
HTML = OUTPUT / "graph.html"
TREE = OUTPUT / "GRAPH_TREE.html"

# `graphify tree` cuts a node after 200 children by default; nothing may be hidden.
TREE_MAX_CHILDREN = 1000

# Nothing machine specific or secret may be published.
FORBIDDEN = {
    "absolute user path": r"/Users/|/home/[a-z]|[A-Za-z]:\\\\Users|/private/var/",
    "e-mail address": r"[\w.+-]+@[\w-]+\.[a-z]{2,}",
    "access token": r"gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}",
    "JSON web token": r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.",
}


def git(*args: str) -> str:
    """Return the output of one git command in the repository."""
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout


def source_files() -> list[str]:
    """Return the tracked source files, relative to the repository root."""
    listed = git("ls-files", "-z", "--", *SOURCE_PATTERNS).split("\0")
    return sorted(name for name in listed if name and (ROOT / name).is_file())


def digest(path: Path) -> str:
    """Return the SHA-256 of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check() -> int:
    """Compare the snapshot with the current sources."""
    if not GRAPH.is_file() or not SNAPSHOT.is_file():
        print("No snapshot in graphify-out/.")
        return 1
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    recorded = snapshot["sources"]
    current = {name: digest(ROOT / name) for name in source_files()}
    problems = [f"new: {name}" for name in sorted(current.keys() - recorded.keys())]
    problems += [f"removed: {name}" for name in sorted(recorded.keys() - current)]
    problems += [
        f"changed: {name}"
        for name in sorted(current.keys() & recorded.keys())
        if current[name] != recorded[name]
    ]
    if digest(GRAPH) != snapshot["graph_sha256"]:
        problems.append("graph.json differs from the recorded snapshot")
    for page, key in ((HTML, "graph_html_sha256"), (TREE, "graph_tree_sha256")):
        if not page.is_file():
            problems.append(f"{page.name} is missing")
        elif digest(page) != snapshot.get(key):
            problems.append(f"{page.name} differs from the recorded snapshot")
    for problem in problems:
        print(problem)
    if problems:
        print(f"Snapshot is stale: {len(problems)} difference(s).")
        print(
            "Commit the changed sources first, then rebuild with the official Graphify "
            f"{GRAPHIFY_VERSION}: \"$(uv tool dir)/graphifyy/bin/python\" "
            "scripts/graphify_snapshot.py, and commit graphify-out/ separately."
        )
        return 1
    print(f"Snapshot matches {len(current)} source files.")
    return 0


def community_labels(graph_text: str) -> dict[str, str]:
    """Return the community names stored in graph.json."""
    return {
        str(node["community"]): node["community_name"]
        for node in json.loads(graph_text)["nodes"]
        if node.get("community_name")
    }


def native_page(graph_text: str, name: str) -> bytes:
    """Return the page that Graphify itself writes for this graph.json."""
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        (folder / "graph.json").write_text(graph_text, encoding="utf-8")
        if name == HTML.name:
            (folder / "labels.json").write_text(
                json.dumps(community_labels(graph_text)), encoding="utf-8"
            )
            command = ["export", "html", "--labels", "labels.json"]
        else:
            command = ["tree", "--output", name, "--label", "Adaptive Areas"]
            command += ["--max-children", str(TREE_MAX_CHILDREN)]
        subprocess.run(
            [sys.executable, "-m", "graphify", *command, "--graph", "graph.json"],
            cwd=folder,
            check=True,
            capture_output=True,
        )
        return (folder / name).read_bytes()


def serialise(graph: dict) -> str:
    """Write one node or link per line: stable order and readable diffs."""

    def line(item: object) -> str:
        return json.dumps(item, sort_keys=True, ensure_ascii=False)

    parts = []
    for key in sorted(graph):
        value = graph[key]
        if key in ("nodes", "links"):
            rows = ",\n".join(sorted(line(item) for item in value))
            parts.append(f'"{key}": [\n{rows}\n]')
        else:
            parts.append(f'"{key}": {line(value)}')
    return "{\n" + ",\n".join(parts) + "\n}\n"


def build() -> int:
    """Extract the graph and write it with its provenance."""
    try:
        from graphify.build import build_from_json
        from graphify.cluster import cluster, label_communities_by_hub
        from graphify.export import to_json
        from graphify.extract import extract
        from importlib.metadata import version
    except ImportError:
        print("Graphify is not importable; run with the Python of its installation.")
        return 2
    if version("graphifyy") != GRAPHIFY_VERSION:
        print(f"Graphify {GRAPHIFY_VERSION} is required, found {version('graphifyy')}.")
        return 2
    names = source_files()
    if git("status", "--porcelain", "--", *names).strip():
        print("Commit the source files first; the snapshot names their commit.")
        return 2

    with tempfile.TemporaryDirectory() as temporary:
        extraction = extract(
            [ROOT / name for name in names],
            cache_root=Path(temporary),
            root=ROOT,
        )
        graph = build_from_json(extraction, root=str(ROOT), directed=True)
        raw = Path(temporary) / "graph.json"
        communities = cluster(graph)
        to_json(
            graph,
            communities,
            str(raw),
            force=True,
            community_labels=label_communities_by_hub(graph, communities),
        )
        data = json.loads(raw.read_text(encoding="utf-8"))
    data.pop("built_at_commit", None)
    text = serialise(data)

    found = [name for name, pattern in FORBIDDEN.items() if re.search(pattern, text)]
    if found:
        print(f"Refusing to write the snapshot: it contains {', '.join(found)}.")
        return 1

    pages = {}
    for target in (HTML, TREE):
        page = native_page(text, target.name)
        if page != native_page(text, target.name):
            print(f"Graphify's {target.name} is not reproducible; refusing to write it.")
            return 1
        found = [
            name
            for name, pattern in FORBIDDEN.items()
            if re.search(pattern, page.decode("utf-8", "replace"))
        ]
        if found:
            print(f"Refusing to write {target.name}: it contains {', '.join(found)}.")
            return 1
        pages[target] = page

    OUTPUT.mkdir(exist_ok=True)
    GRAPH.write_text(text, encoding="utf-8")
    for target, page in pages.items():
        target.write_bytes(page)
    snapshot = {
        "graphify_version": GRAPHIFY_VERSION,
        "source_commit": git("log", "-1", "--format=%H", "--", *names).strip(),
        "graph_sha256": digest(GRAPH),
        "graph_html_sha256": digest(HTML),
        "graph_tree_sha256": digest(TREE),
        "nodes": len(data["nodes"]),
        "links": len(data["links"]),
        "sources": {name: digest(ROOT / name) for name in names},
    }
    SNAPSHOT.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    print(
        f"Wrote {snapshot['nodes']} nodes and {snapshot['links']} links "
        f"from {len(names)} files."
    )
    return 0


def main() -> int:
    """Build the snapshot, or check it with --check."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="compare, do not build")
    return check() if parser.parse_args().check else build()


if __name__ == "__main__":
    sys.exit(main())
