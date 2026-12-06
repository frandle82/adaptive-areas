"""Markdown link check (scripts/check_docs.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location(
    "check_docs", ROOT / "scripts" / "check_docs.py"
)
docs = importlib.util.module_from_spec(SPEC)
sys.modules["check_docs"] = docs
SPEC.loader.exec_module(docs)


def write(tmp_path: Path, name: str, text: str) -> Path:
    """Write a Markdown file below tmp_path."""
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_links_and_anchors_pass(tmp_path: Path) -> None:
    """Existing files, directories and headings are fine; external links are not fetched."""
    write(
        tmp_path,
        "b.md",
        "# Title\n\n## 🌙 Secondary States\n\n## Default `binary_sensor` Classes\n",
    )
    (tmp_path / "img").mkdir()
    page = write(
        tmp_path,
        "a.md",
        "[x](b.md) [y](b.md#secondary-states) [z](b.md#default-binary_sensor-classes) "
        "[d](img) [e](https://example.org/missing) [m](mailto:a@example.org) [s](#own)\n\n## Own\n",
    )
    assert docs.check_file(page, tmp_path) == []


def test_missing_target_and_anchor_are_reported(tmp_path: Path) -> None:
    """A missing file and a missing heading are problems with file and line."""
    write(tmp_path, "b.md", "# Title\n")
    page = write(tmp_path, "a.md", "text\n[x](missing.md)\n[y](b.md#nope)\n")
    problems = docs.check_file(page, tmp_path)
    assert len(problems) == 2
    assert problems[0].startswith("a.md:2:") and problems[1].startswith("a.md:3:")


def test_code_is_ignored(tmp_path: Path) -> None:
    """Links inside fenced and inline code are examples, not links."""
    page = write(tmp_path, "a.md", "```\n[x](missing.md)\n```\n`[y](missing.md)`\n")
    assert docs.check_file(page, tmp_path) == []


def test_repository_documentation_has_no_broken_links() -> None:
    """Every tracked Markdown file of the repository passes."""
    problems = [
        problem
        for path in docs.tracked_markdown(ROOT)
        for problem in docs.check_file(path, ROOT)
    ]
    assert problems == []
