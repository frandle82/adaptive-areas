"""`graphify-out/graph.html` is the native output of `graphify export html` for graph.json."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = Path(__file__).resolve().parent.parent
GRAPH = ROOT / "graphify-out" / "graph.json"
HTML = ROOT / "graphify-out" / "graph.html"
SNAPSHOT = ROOT / "graphify-out" / "snapshot.json"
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


@pytest.mark.skipif(not _graphify_available(), reason="Graphify is not importable")
def test_native_export_reproduces_the_committed_page() -> None:
    """Running `graphify export html` on graph.json gives the committed bytes."""
    with tempfile.TemporaryDirectory() as temporary:
        shutil.copy(GRAPH, Path(temporary) / "graph.json")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "graphify",
                "export",
                "html",
                "--graph",
                "graph.json",
            ],
            cwd=temporary,
            check=True,
            capture_output=True,
        )
        assert (Path(temporary) / "graph.html").read_bytes() == HTML.read_bytes()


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
