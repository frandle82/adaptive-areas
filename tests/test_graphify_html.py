"""The pages in `graphify-out/` are native Graphify output for graph.json.

`graph.html` comes from `graphify export html`, `GRAPH_TREE.html` from `graphify tree`.
Tests that run Graphify are skipped without it; `GRAPHIFY_REQUIRED=1` (CI) turns a
missing Graphify into a failure. All of them use the real sources of this repository.
"""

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
TREE = ROOT / "graphify-out" / "GRAPH_TREE.html"
GUIDE = ROOT / "graphify-out" / "README.md"
INTEGRATION = "custom_components/adaptive_areas"
DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
CDN = "https://unpkg.com/vis-network@9.1.6/standalone/umd/vis-network.min.js"


def _page() -> str:
    return HTML.read_text(encoding="utf-8")


def _graph() -> dict:
    return json.loads(GRAPH.read_text(encoding="utf-8"))


def test_page_matches_the_recorded_snapshot() -> None:
    """The committed page is the one recorded together with graph.json."""
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert snapshot["graph_sha256"] == hashlib.sha256(GRAPH.read_bytes()).hexdigest()
    assert (
        snapshot["graph_html_sha256"] == hashlib.sha256(HTML.read_bytes()).hexdigest()
    )


def test_page_is_a_native_graphify_export() -> None:
    """The page is Graphify's own output, not a project specific viewer."""
    page = _page()
    assert "<title>graphify - graph.html</title>" in page
    assert 'id="graphify-theme-init"' in page
    assert CDN in page


def test_cdn_library_is_pinned_by_integrity_hash() -> None:
    """The only external resource is one vis-network script with an SRI hash."""
    page = _page()
    assert re.findall(r"https?://[^\"'\s)]+", page) == [CDN]
    assert re.search(r'integrity="sha384-[A-Za-z0-9+/=]+"', page)


def test_page_describes_the_communities_of_graph_json() -> None:
    """The aggregated view has one node per community of graph.json."""
    communities = {node["community"] for node in _graph()["nodes"]}
    match = re.search(
        r"(\d+) nodes &middot; (\d+) edges &middot; (\d+) communities", _page()
    )
    assert match, "statistics line missing"
    nodes, _edges, count = map(int, match.groups())
    if len(_graph()["nodes"]) > 5000:
        assert nodes == len(communities)
    assert count == len(communities)


def test_page_contains_no_machine_specific_text() -> None:
    """Neither a user path nor an e-mail address is published."""
    page = _page()
    assert not re.search(r"/Users/|/home/[a-z]|/private/var/", page)
    assert not re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", page)


def test_page_is_a_reasonable_size() -> None:
    """The committed page stays small enough to review and clone."""
    assert HTML.stat().st_size < 2_000_000


def test_page_is_not_git_ignored() -> None:
    """A tracked page must not be hidden by .gitignore."""
    result = subprocess.run(
        ["git", "check-ignore", "-q", str(HTML)], cwd=ROOT, check=False
    )
    assert result.returncode == 1


def _graphify_available() -> bool:
    probe = subprocess.run(
        [sys.executable, "-c", "import graphify"], capture_output=True, check=False
    )
    return probe.returncode == 0


needs_graphify = pytest.mark.skipif(
    not _graphify_available() and not os.environ.get("GRAPHIFY_REQUIRED"),
    reason="Graphify is not importable",
)


def _script():
    """Load scripts/graphify_snapshot.py as a module."""
    spec = importlib.util.spec_from_file_location(
        "graphify_snapshot", ROOT / "scripts" / "graphify_snapshot.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _sources() -> set[str]:
    return set(json.loads(SNAPSHOT.read_text(encoding="utf-8"))["sources"])


def _tree() -> dict:
    page = TREE.read_text(encoding="utf-8")
    marker = "const initialJsonData = "
    start = page.index(marker) + len(marker)
    return json.JSONDecoder().raw_decode(page[start:])[0]


def _tree_files() -> set[str]:
    """Walk the folder levels of the tree; below a file there are only symbols."""
    found: set[str] = set()

    def walk(node: dict, path: str) -> None:
        for child in node.get("children", []):
            name = f"{path}/{child['name']}" if path else child["name"]
            if (ROOT / name).is_dir():
                walk(child, name)
            else:
                found.add(name)

    walk(_tree(), "")
    return found


def _entry_points() -> dict[str, list[str]]:
    """Read the topic table of the guide: topic -> entry files."""
    topics = {}
    for line in GUIDE.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 2 and "`" in cells[1] and ".py`" in cells[1]:
            files = re.findall(r"`([^`]+\.(?:py|js))`", cells[1])
            topics[cells[0]] = [f"{INTEGRATION}/{name}" for name in files]
    return topics


def _graphify(*arguments: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "graphify", *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "GRAPHIFY_NO_BACKUP": "1"},
    )


@needs_graphify
@pytest.mark.parametrize("name", ["graph.html", "GRAPH_TREE.html"])
def test_native_commands_reproduce_the_committed_pages(name: str) -> None:
    """Running Graphify on graph.json gives the committed bytes."""
    page = _script().native_page(GRAPH.read_text(encoding="utf-8"), name)
    assert page == (ROOT / "graphify-out" / name).read_bytes()


def test_tree_matches_the_recorded_snapshot_and_is_native() -> None:
    """The tree is the recorded output of `graphify tree` without local paths."""
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert (
        snapshot["graph_tree_sha256"] == hashlib.sha256(TREE.read_bytes()).hexdigest()
    )
    page = TREE.read_text(encoding="utf-8")
    assert "graphify tree viewer</title>" in page
    assert re.findall(r"<script src=\"([^\"]+)", page) == [
        "https://d3js.org/d3.v7.min.js"
    ]
    assert not re.search(r"/Users/|/home/[a-z]|/private/var/", page)


def test_tree_shows_exactly_the_source_files() -> None:
    """Every source file is in the tree, and no path that does not exist."""
    files = _tree_files()
    assert files == _sources()
    assert all((ROOT / name).is_file() for name in files)


def test_tree_hides_nothing() -> None:
    """No node was cut off by the child limit of `graphify tree`."""
    assert not re.search(r'"name":"\(\+\d+ more\)"', TREE.read_text(encoding="utf-8"))


def test_communities_have_names() -> None:
    """Graphify's hub labeler named every community; none is just a number."""
    nodes = _graph()["nodes"]
    names = {node["community"]: node.get("community_name") for node in nodes}
    unnamed = [cid for cid, name in names.items() if name in (None, f"Community {cid}")]
    assert not unnamed
    assert "Community 0" not in _page()


def test_entry_points_exist_and_are_part_of_the_graph() -> None:
    """The topic table of the guide names real files that the graph knows."""
    topics = _entry_points()
    assert len(topics) >= 10
    known = {node["source_file"] for node in _graph()["nodes"]}
    for topic, files in topics.items():
        assert files, topic
        for name in files:
            assert name in _sources() and name in known, f"{topic}: {name}"


@needs_graphify
def test_dependency_commands_answer_for_every_topic() -> None:
    """The documented commands find the entry files by their full path."""
    for topic, files in _entry_points().items():
        for command in (["explain"], ["affected"]):
            result = _graphify(*command, files[0])
            assert result.returncode == 0, f"{topic}: {result.stdout}{result.stderr}"
            assert "No exact match" not in result.stdout, topic


@needs_graphify
def test_unknown_names_are_reported_clearly() -> None:
    """A wrong name is an error with its own exit code, not an empty answer."""
    result = _graphify("explain", "no_such_module_anywhere.py")
    assert result.returncode == 4, result.stdout + result.stderr


@needs_graphify
def test_integration_extract_analyses_the_current_sources(tmp_path: Path) -> None:
    """`extract` covers every integration module and stays below the node limit."""
    result = _graphify(
        "extract", str(ROOT / INTEGRATION), "--code-only", "--out", str(tmp_path)
    )
    assert result.returncode == 0, result.stdout + result.stderr
    graph = json.loads(
        (tmp_path / "graphify-out" / "graph.json").read_text(encoding="utf-8")
    )
    found = {node.get("source_file") for node in graph["nodes"]}
    expected = {
        name.removeprefix(f"{INTEGRATION}/")
        for name in _sources()
        if name.startswith(f"{INTEGRATION}/") and (ROOT / name).stat().st_size
    }
    assert expected <= found, sorted(expected - found)
    # Above this limit `export html` only shows communities.
    assert len(graph["nodes"]) < 5000


@pytest.mark.parametrize("missing", ["graph.html", "GRAPH_TREE.html"])
def test_check_reports_a_stale_page(
    missing: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """`--check` fails when a committed page differs from the recorded one."""
    script = _script()
    changed = tmp_path / missing
    changed.write_text("changed", encoding="utf-8")
    monkeypatch.setattr(script, "HTML" if missing == "graph.html" else "TREE", changed)
    assert script.check() == 1
    assert f"{missing} differs from the recorded snapshot" in capsys.readouterr().out


def test_build_refuses_another_graphify_version(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    """A different or missing Graphify is a clear message, not a new snapshot."""
    script = _script()
    monkeypatch.setattr(script, "GRAPHIFY_VERSION", "0.0.0")
    assert script.build() == 2
    assert re.search(
        r"Graphify (0\.0\.0 is required|is not importable)", capsys.readouterr().out
    )


def test_ci_installs_the_snapshot_version() -> None:
    """The CI job tests with the Graphify version that builds the snapshot."""
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert f'"graphifyy=={_script().GRAPHIFY_VERSION}"' in workflow
    assert 'GRAPHIFY_REQUIRED: "1"' in workflow


@pytest.mark.skipif(
    shutil.which("node") is None
    or not Path(os.environ.get("CHROME_BIN", DEFAULT_CHROME)).exists(),
    reason="needs Node and Chrome (browser harness, see tests/frontend/README.md)",
)
def test_browser_checks_pass() -> None:
    """Open graph.html in headless Chrome; skipped without access to the CDN."""
    result = subprocess.run(
        ["node", str(ROOT / "tests" / "frontend" / "graph-html.mjs")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if result.returncode == 3:
        pytest.skip("vis-network CDN not reachable")
    assert result.returncode == 0, result.stdout + result.stderr
