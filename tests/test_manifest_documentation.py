"""The manifest documentation URL points to documentation that exists in the repository."""

import json
from pathlib import Path

ROOT = Path(__file__).parents[1]
PREFIX = "https://github.com/frandle82/adaptive-areas/blob/main/"


def test_documentation_url_targets_an_existing_repository_page() -> None:
    """The URL must not point at the (empty) wiki."""
    manifest = json.loads(
        (ROOT / "custom_components/adaptive_areas/manifest.json").read_text()
    )
    url = manifest["documentation"]
    assert url.startswith(PREFIX)
    assert (ROOT / url.removeprefix(PREFIX)).is_file()
