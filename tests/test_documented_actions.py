"""The action documentation matches the registered schemas and services.yaml."""

from pathlib import Path
import re

import pytest
import voluptuous as vol
import yaml

from custom_components.adaptive_areas.services import (
    AREA_SERVICE_SCHEMA,
    SET_SCORE_SERVICE_SCHEMA,
)

ROOT = Path(__file__).parent.parent
DOC = ROOT / "docs/source/how-to/actions.md"
SERVICES = ROOT / "custom_components/adaptive_areas/services.yaml"
SCHEMAS = {
    "adaptive_areas.mark_cleaned": AREA_SERVICE_SCHEMA,
    "adaptive_areas.reset": AREA_SERVICE_SCHEMA,
    "adaptive_areas.set_score": SET_SCORE_SERVICE_SCHEMA,
}


def _examples() -> list[tuple[str, dict]]:
    """Return every (action, data) pair found in the YAML examples of the page."""
    found = []

    def walk(node) -> None:
        if isinstance(node, dict):
            if isinstance(node.get("action"), str) and node["action"] in SCHEMAS:
                found.append((node["action"], node.get("data", {})))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    for block in re.findall(r"```yaml\n(.*?)```", DOC.read_text(), flags=re.S):
        walk(yaml.safe_load(block))
    return found


def test_every_action_has_at_least_one_example() -> None:
    """Each registered action appears in an example."""
    assert {action for action, _ in _examples()} == set(SCHEMAS)


@pytest.mark.parametrize(("action", "data"), _examples())
def test_documented_examples_pass_the_registered_schema(action, data) -> None:
    """A documented example is accepted exactly as written."""
    SCHEMAS[action](data)


def test_documented_limits_are_enforced_by_the_schema() -> None:
    """The documented rules (list or text, required score, 0 to 100) are real."""
    assert AREA_SERVICE_SCHEMA({"area_id": "kitchen"}) == {"area_id": ["kitchen"]}
    with pytest.raises(vol.Invalid):
        AREA_SERVICE_SCHEMA({})
    with pytest.raises(vol.Invalid):
        SET_SCORE_SERVICE_SCHEMA({"area_id": "kitchen"})
    for score in (-1, 100.5):
        with pytest.raises(vol.Invalid):
            SET_SCORE_SERVICE_SCHEMA({"area_id": "kitchen", "score": score})
    assert SET_SCORE_SERVICE_SCHEMA({"area_id": "k", "score": 0.5})["score"] == 0.5


def test_documented_fields_match_services_yaml() -> None:
    """The field tables list the fields of services.yaml, all marked as required."""
    services = yaml.safe_load(SERVICES.read_text())
    text = DOC.read_text()
    for action, definition in services.items():
        section = text.split(f"## `adaptive_areas.{action}`")[1].split("\n## ")[0]
        documented = re.findall(r"^\| `(\w+)` \| (Yes|No) \|", section, flags=re.M)
        assert {name for name, _ in documented} == set(definition["fields"])
        for name, required in documented:
            assert (required == "Yes") == definition["fields"][name]["required"]
