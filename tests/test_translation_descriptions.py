"""Every config and options flow field has a description, in English and German."""

import json
from pathlib import Path

import pytest

BASE = Path(__file__).parent.parent / "custom_components/adaptive_areas"
FILES = ["strings.json", "translations/en.json", "translations/de.json"]


def _steps(name: str):
    data = json.loads((BASE / name).read_text(encoding="utf-8"))
    for kind in ("config", "options"):
        yield from ((kind, sid, st) for sid, st in data[kind]["step"].items())


@pytest.mark.parametrize("name", FILES)
def test_every_field_has_a_data_description(name: str) -> None:
    """The flow tells the user what each input does (quality scale: config-flow)."""
    missing = [
        f"{kind}.{sid}.{key}"
        for kind, sid, step in _steps(name)
        for key in step.get("data", {})
        if not str(step.get("data_description", {}).get(key, "")).strip()
    ]
    assert missing == []


def test_german_describes_the_same_fields_as_english() -> None:
    """The German file neither lacks nor adds described fields."""

    def described(name: str) -> set[str]:
        return {
            f"{kind}.{sid}.{key}"
            for kind, sid, step in _steps(name)
            for key in step.get("data_description", {})
        }

    assert described("translations/de.json") == described("strings.json")
    assert described("translations/en.json") == described("strings.json")
