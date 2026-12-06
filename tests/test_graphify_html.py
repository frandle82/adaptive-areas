"""The offline graph viewer `graphify-out/graph.html` is generated from graph.json only."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parent.parent
GRAPH = ROOT / "graphify-out" / "graph.json"
HTML = ROOT / "graphify-out" / "graph.html"
SNAPSHOT = ROOT / "graphify-out" / "snapshot.json"
DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gh = _load("graphify_html")
DATA_PATTERN = re.compile(
    r'<script type="application/json" id="graph-data">(.*?)</script>', re.S
)


def _embedded(page: str) -> dict:
    match = DATA_PATTERN.search(page)
    assert match, "graph data element missing"
    return json.loads(match.group(1))


def _tiny_graph(path: Path, **overrides) -> Path:
    graph = {
        "directed": True,
        "multigraph": False,
        "graph": {"graphify_version": "0.0", "schema_version": 1},
        "hyperedges": [],
        "nodes": [
            {
                "id": "a",
                "label": "x.py",
                "file_type": "code",
                "source_file": "custom_components/x.py",
                "source_location": "L1",
                "community": 0,
            },
            {
                "id": "b",
                "label": "Thing",
                "file_type": "code",
                "_callable_class": True,
                "source_file": "custom_components/x.py",
                "source_location": "L3",
                "community": 1,
            },
            {
                "id": "c",
                "label": "test_it",
                "file_type": "code",
                "_callable": True,
                "source_file": "tests/test_x.py",
                "source_location": "L9",
                "community": 1,
            },
            {
                "id": "d",
                "label": "does",
                "file_type": "rationale",
                "source_file": "custom_components/x.py",
            },
            {"id": "e", "label": "os", "file_type": "concept", "source_file": ""},
            {
                "id": "f",
                "label": "helper()",
                "file_type": "code",
                "_callable": True,
                "source_file": "custom_components/x.py",
            },
        ],
        "links": [
            {
                "source": "a",
                "target": "b",
                "relation": "contains",
                "confidence": "EXTRACTED",
                "source_file": "custom_components/x.py",
                "source_location": "L3",
            },
            {
                "source": "c",
                "target": "f",
                "relation": "calls",
                "confidence": "INFERRED",
                "source_file": "tests/test_x.py",
                "source_location": "L10",
            },
            {
                "source": "a",
                "target": "e",
                "relation": "imports",
                "confidence": "EXTRACTED",
            },
        ],
    }
    graph.update(overrides)
    path.write_text(json.dumps(graph), encoding="utf-8")
    return path


def test_committed_page_is_what_graph_json_generates() -> None:
    """graph.html is in sync with graph.json and the template (the repository check)."""
    assert gh.check(GRAPH, HTML) == []


def test_page_contains_every_node_and_edge_of_graph_json() -> None:
    """Page contains every node and edge of graph json."""
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))
    data = _embedded(HTML.read_text(encoding="utf-8"))
    ids = [row[0] for row in data["nodes"]]
    assert ids == [node["id"] for node in graph["nodes"]]
    assert len(set(ids)) == len(ids)
    assert len(data["edges"]) == len(graph["links"])
    assert data["meta"]["nodes"] == len(graph["nodes"])
    assert data["meta"]["links"] == len(graph["links"])
    assert (
        data["meta"]["graph_sha256"] == hashlib.sha256(GRAPH.read_bytes()).hexdigest()
    )
    assert data["relations"] == sorted({link["relation"] for link in graph["links"]})


def test_edges_reference_existing_nodes_and_keep_direction() -> None:
    """Edges reference existing nodes and keep direction."""
    graph = json.loads(GRAPH.read_text(encoding="utf-8"))
    data = _embedded(HTML.read_text(encoding="utf-8"))
    ids = [row[0] for row in data["nodes"]]
    expected = [
        (link["source"], link["target"], link["relation"]) for link in graph["links"]
    ]
    actual = [
        (ids[s], ids[t], data["relations"][r]) for s, t, r, *_rest in data["edges"]
    ]
    assert actual == expected


def test_node_types_and_files_are_consistent() -> None:
    """Node types and files are consistent."""
    data = _embedded(HTML.read_text(encoding="utf-8"))
    assert data["types"] == gh.TYPES
    for _id, _label, type_index, file_index, _loc, _community in data["nodes"]:
        assert 0 <= type_index < len(gh.TYPES)
        assert -1 <= file_index < len(data["files"])
    assert {gh.TYPES[row[2]] for row in data["nodes"]} == set(gh.TYPES)
    tests = [row for row in data["nodes"] if gh.TYPES[row[2]] == "test"]
    assert tests
    assert all(data["files"][row[3]].startswith("tests/") for row in tests)


def test_classification_rules(tmp_path: Path) -> None:
    """Classification rules."""
    graph = _tiny_graph(tmp_path / "graph.json")
    data = gh.build_data(graph.read_bytes())
    kinds = {row[0]: gh.TYPES[row[2]] for row in data["nodes"]}
    assert kinds == {
        "a": "file",
        "b": "class",
        "c": "test",
        "d": "doc",
        "e": "concept",
        "f": "function",
    }
    assert [e[3] for e in data["edges"]] == [0, 1, 0]
    assert data["nodes"][4][3] == -1  # concept without a source file


def test_class_detected_by_methods_only(tmp_path: Path) -> None:
    """Class detected by methods only."""
    graph = json.loads(_tiny_graph(tmp_path / "g.json").read_text())
    graph["nodes"][5].pop("_callable")
    graph["links"].append({"source": "f", "target": "b", "relation": "method"})
    path = tmp_path / "g2.json"
    path.write_text(json.dumps(graph))
    kinds = {
        row[0]: gh.TYPES[row[2]] for row in gh.build_data(path.read_bytes())["nodes"]
    }
    assert kinds["f"] == "class"


def test_page_has_no_external_resources() -> None:
    """Page has no external resources."""
    page = HTML.read_text(encoding="utf-8")
    assert not re.search(r"https?://", page)
    assert not re.search(r"<link\b|@import|<iframe|<img\b|\bsrc=", page)
    assert "cdn" not in page.lower()
    assert page.count("<script") == 2 and page.count("</script>") == 2
    assert page.startswith("<!DOCTYPE html>")


def test_graph_text_is_never_written_as_html() -> None:
    """The viewer builds its panels from textContent; no innerHTML or eval."""
    page = HTML.read_text(encoding="utf-8")
    script = page.split('id="graph-data">', 1)[1].split("</script>", 1)[1]
    for forbidden in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "eval(",
        "new Function",
        "document.write",
    ):
        assert forbidden not in script


def test_generation_is_deterministic(tmp_path: Path) -> None:
    """Generation is deterministic."""
    first, second = gh.render(GRAPH), gh.render(GRAPH)
    assert first == second
    target = tmp_path / "graph.html"
    gh.write(GRAPH, target)
    stamp = target.stat().st_mtime_ns
    gh.write(GRAPH, target)
    assert target.stat().st_mtime_ns == stamp, "unchanged content must not be rewritten"
    assert (
        re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:", first) is None
    ), "no timestamp in the page"


def test_hostile_characters_are_escaped(tmp_path: Path) -> None:
    """Hostile characters are escaped."""
    hostile = '</script><img src=x onerror=alert(1)> & "q"   ünï <!-- '
    graph = json.loads(_tiny_graph(tmp_path / "g.json").read_text())
    graph["nodes"][1]["label"] = hostile
    graph["nodes"][2]["source_file"] = "tests/<b>.py"
    graph["links"][0]["relation"] = "calls</script>"
    path = tmp_path / "hostile.json"
    path.write_text(json.dumps(graph), encoding="utf-8")
    page = gh.render(path)
    assert page.count("</script>") == 2
    assert (
        "<img" not in page
        and "<!--" not in page.split('id="graph-data">', 1)[1].split("</script>", 1)[0]
    )
    assert " " not in page
    data = _embedded(page)
    assert data["nodes"][1][1] == hostile
    assert "tests/<b>.py" in data["files"]
    assert "calls</script>" in data["relations"]


def test_template_placeholder_must_be_unique(tmp_path: Path) -> None:
    """Template placeholder must be unique."""
    template = tmp_path / "t.html"
    template.write_text("<p>no placeholder</p>")
    with pytest.raises(ValueError):
        gh.render_text(GRAPH.read_bytes(), template)
    template.write_text(f"{gh.PLACEHOLDER}{gh.PLACEHOLDER}")
    with pytest.raises(ValueError):
        gh.render_text(GRAPH.read_bytes(), template)


def test_check_reports_missing_and_stale(tmp_path: Path) -> None:
    """Check reports missing and stale."""
    graph = _tiny_graph(tmp_path / "graph.json")
    target = tmp_path / "graph.html"
    assert gh.check(graph, target) == [f"missing: {target.name}"]
    gh.write(graph, target)
    assert gh.check(graph, target) == []
    target.write_text(target.read_text() + " ")
    assert gh.check(graph, target)


def test_cli_writes_and_checks(tmp_path: Path) -> None:
    """Cli writes and checks."""
    graph = _tiny_graph(tmp_path / "graph.json")
    target = tmp_path / "out.html"
    script = str(ROOT / "scripts" / "graphify_html.py")
    run = lambda *args: subprocess.run(  # noqa: E731
        [sys.executable, script, "--graph", str(graph), "--output", str(target), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run("--check").returncode == 1
    assert run().returncode == 0
    assert run("--check").returncode == 0
    assert _embedded(target.read_text())["meta"]["nodes"] == 6


def test_snapshot_records_the_page() -> None:
    """Snapshot records the page."""
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert (
        snapshot["graph_html_sha256"] == hashlib.sha256(HTML.read_bytes()).hexdigest()
    )
    assert snapshot["graph_sha256"] == hashlib.sha256(GRAPH.read_bytes()).hexdigest()


def test_page_is_not_git_ignored() -> None:
    """Page is not git ignored."""
    result = subprocess.run(
        ["git", "check-ignore", "-q", "graphify-out/graph.html"], cwd=ROOT, check=False
    )
    assert result.returncode == 1, "graph.html must be tracked"


def test_page_is_a_reasonable_size() -> None:
    """Page is a reasonable size."""
    assert 100_000 < HTML.stat().st_size < 5_000_000


def test_snapshot_script_check_covers_the_page(tmp_path: Path, monkeypatch) -> None:
    """Snapshot script check covers the page."""
    snapshot = _load("graphify_snapshot")
    graph = tmp_path / "graph.json"
    graph.write_bytes(GRAPH.read_bytes())
    page = tmp_path / "graph.html"
    gh.write(graph, page)
    stale = tmp_path / "stale.html"
    stale.write_text(page.read_text() + "x")
    monkeypatch.setattr(snapshot, "GRAPH", graph)
    monkeypatch.setattr(snapshot, "HTML", stale)
    problems = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: problems.append(a))
    assert snapshot.check() == 1
    assert any("graph.html" in " ".join(map(str, p)) for p in problems)


@pytest.mark.skipif(
    shutil.which("node") is None
    or not Path(os.environ.get("CHROME_BIN", DEFAULT_CHROME)).exists(),
    reason="needs Node and Chrome (browser harness, see tests/frontend/README.md)",
)
def test_browser_checks_pass() -> None:
    """Open graph.html by file URL in headless Chrome and exercise search, filters, zoom."""
    result = subprocess.run(
        ["node", str(ROOT / "tests" / "frontend" / "graph-viewer.mjs")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
