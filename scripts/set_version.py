#!/usr/bin/env python3
"""Validate and update the integration version.

Only stable versions (`MAJOR.MINOR.PATCH`) are released. The pattern still reads a suffix,
because versions published before this rule have one and must stay comparable.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

MANIFEST_PATH = Path("custom_components/adaptive_areas/manifest.json")
VERSION_PATTERN = re.compile(
    r"^(?P<major>0|[1-9]\d*)\."
    r"(?P<minor>0|[1-9]\d*)\."
    r"(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<prerelease>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


def validate(version: str) -> str | None:
    """Return the problem with a version to release, or None if it is valid."""
    match = VERSION_PATTERN.fullmatch(version)
    if match is None:
        return "version must be MAJOR.MINOR.PATCH without a leading 'v'"
    if match.group("prerelease"):
        return "only stable versions are released: MAJOR.MINOR.PATCH without a suffix"
    return None


def main() -> int:
    """Validate the requested version and write it to the manifest."""
    parser = argparse.ArgumentParser()
    parser.add_argument("version")
    args = parser.parse_args()

    problem = validate(args.version)
    if problem:
        parser.error(problem)

    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest["version"] = args.version
    MANIFEST_PATH.write_text(
        f"{json.dumps(manifest, indent=2, ensure_ascii=False)}\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
