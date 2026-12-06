#!/usr/bin/env python3
"""Check relative links in the tracked Markdown files (no network access).

A link is reported when its target file or directory does not exist, or when the `#anchor` of a
Markdown target matches no heading. External links (`http:`, `https:`, `mailto:`) are not
fetched. Fenced code blocks and inline code are ignored.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)|!\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^\s*(```|~~~)")
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.I)


def slug(heading: str) -> str:
    """Return the GitHub anchor of a heading."""
    text = re.sub(r"`|\*|<[^>]+>|\[([^\]]*)\]\([^)]*\)", lambda m: m.group(1) or "", heading)
    text = re.sub(r"[^\w\- ]", "", text.strip().lower(), flags=re.UNICODE)
    return text.replace(" ", "-")


def prose(text: str, inline: bool = True) -> list[tuple[int, str]]:
    """Return (line number, line) without fenced code; inline code is dropped unless `inline` is False."""
    lines, fenced = [], False
    for number, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            lines.append((number, re.sub(r"`[^`]*`", "", line) if inline else line))
    return lines


def anchors(path: Path) -> set[str]:
    """Return the heading anchors of a Markdown file (with GitHub's -1, -2 suffixes)."""
    seen: dict[str, int] = {}
    found: set[str] = set()
    for _, line in prose(path.read_text(encoding="utf-8"), inline=False):
        match = HEADING.match(line)
        if match:
            base = slug(match.group(1))
            count = seen.get(base, 0)
            seen[base] = count + 1
            unique = base if count == 0 else f"{base}-{count}"
            # GitHub keeps the hyphen an emoji leaves behind, MkDocs strips it: accept both.
            found.update({unique, unique.strip("-")})
    return found


def check_file(path: Path, root: Path) -> list[str]:
    """Return the problems of one Markdown file."""
    problems = []
    for number, line in prose(path.read_text(encoding="utf-8")):
        for match in LINK.finditer(line):
            target = match.group(1) or match.group(2)
            if EXTERNAL.match(target):
                continue
            name, _, anchor = target.partition("#")
            resolved = path if not name else (path.parent / unquote(name)).resolve()
            where = f"{path.relative_to(root)}:{number}"
            if not resolved.exists():
                problems.append(f"{where}: missing target {target}")
            elif anchor and resolved.suffix == ".md" and unquote(anchor).lower() not in anchors(resolved):
                problems.append(f"{where}: missing anchor {target}")
    return problems


def tracked_markdown(root: Path) -> list[Path]:
    """Return the git-tracked Markdown files."""
    names = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.md"], cwd=root, check=True, capture_output=True, text=True
    ).stdout.split("\0")
    return [root / name for name in names if name and (root / name).is_file()]


def main(argv: list[str] | None = None) -> int:
    """Check all tracked Markdown files, or the given ones."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args(argv)
    files = [path.resolve() for path in args.files] or tracked_markdown(ROOT)
    problems = [problem for path in files for problem in check_file(path, ROOT)]
    for problem in problems:
        print(problem)
    print(f"{len(files)} Markdown files checked, {len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
