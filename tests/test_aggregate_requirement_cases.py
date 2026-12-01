"""One set of aggregate requirement cases for backend and panel.

Each case is an edited feature configuration of the Area editor. The expected
requirements and minimums come from the backend functions. The cases are stored in
tests/frontend/fixtures/aggregate_requirement_cases.json; tests/frontend/run.mjs
checks that the panel derives the same values from the DTO rules. The fixture must
match the backend at all times; rewrite it with ADAPTIVE_AREAS_WRITE_FIXTURES=1.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from custom_components.adaptive_areas.helpers.aggregate_catalog import AGGREGATE_TYPES
from custom_components.adaptive_areas.helpers.aggregate_selection import (
    aggregate_selection_dto,
    minimum_source_count,
    required_aggregate_classes,
)
from tests.aggregate_rules import apply_dto_minimum, apply_dto_requirements

FIXTURE = (
    Path(__file__).parent / "frontend" / "fixtures" / "aggregate_requirement_cases.json"
)

# Edited configurations: features as the panel draft holds them.
CASES: list[tuple[str, dict[str, Any]]] = [
    ("aggregates only", {"aggregates": {"aggregates_min_entities": 2}}),
    (
        "wasp in a box with defaults",
        {"aggregates": {"aggregates_min_entities": 2}, "wasp_in_a_box": {}},
    ),
    (
        "wasp in a box with presence as wasp",
        {
            "aggregates": {"aggregates_min_entities": 3},
            "wasp_in_a_box": {"wasp_device_classes": ["presence"]},
        },
    ),
    (
        "fan control with the default class",
        {"aggregates": {"aggregates_min_entities": 2}, "fan_groups": {}},
    ),
    (
        "fan control tracking carbon dioxide",
        {
            "aggregates": {"aggregates_min_entities": 2},
            "fan_groups": {"tracked_device_class": "carbon_dioxide"},
        },
    ),
    (
        "illuminance threshold set",
        {
            "aggregates": {
                "aggregates_min_entities": 2,
                "aggregates_illuminance_threshold": 150,
            }
        },
    ),
    (
        "illuminance threshold zero",
        {
            "aggregates": {
                "aggregates_min_entities": 2,
                "aggregates_illuminance_threshold": 0,
            }
        },
    ),
    ("minimum one", {"aggregates": {"aggregates_min_entities": 1}}),
    (
        "minimum four with every requirement",
        {
            "aggregates": {
                "aggregates_min_entities": 4,
                "aggregates_illuminance_threshold": 80,
            },
            "wasp_in_a_box": {"wasp_device_classes": ["motion", "presence"]},
            "fan_groups": {"tracked_device_class": "humidity"},
        },
    ),
    ("no minimum stored", {"aggregates": {}}),
    (
        "requirements without the aggregates feature",
        {"wasp_in_a_box": {}, "fan_groups": {}},
    ),
]


def _probe_classes() -> dict[str, list[str]]:
    probes: dict[str, list[str]] = {"sensor": [], "binary_sensor": []}
    for item in AGGREGATE_TYPES:
        probes[item.domain].append(item.device_class)
    probes["binary_sensor"] += ["garage_door"]
    probes["sensor"] += ["aqi"]
    return probes


def _expected() -> dict[str, Any]:
    probes = _probe_classes()
    return {
        "dto": aggregate_selection_dto({}),
        "cases": [
            {
                "name": name,
                "features": features,
                "required": {
                    domain: dict(sorted(classes.items()))
                    for domain, classes in required_aggregate_classes(features).items()
                },
                "minimum": {
                    domain: {
                        device_class: minimum_source_count(
                            features, domain, device_class
                        )
                        for device_class in classes
                    }
                    for domain, classes in probes.items()
                },
            }
            for name, features in CASES
        ],
    }


def test_python_reference_matches_the_backend() -> None:
    """Applying the DTO rules gives the backend requirements and minimums."""
    expected = _expected()
    dto = expected["dto"]
    for case in expected["cases"]:
        features = case["features"]
        reference = apply_dto_requirements(dto, features)
        assert {
            domain: dict(sorted(classes.items()))
            for domain, classes in reference.items()
        } == case["required"], case["name"]
        for domain, classes in case["minimum"].items():
            for device_class, minimum in classes.items():
                assert (
                    apply_dto_minimum(dto, features, domain, device_class) == minimum
                ), (case["name"], domain, device_class)


def test_panel_cases_fixture_matches_the_backend() -> None:
    """The recorded panel cases are the current backend results."""
    expected = json.loads(json.dumps(_expected()))
    if os.environ.get("ADAPTIVE_AREAS_WRITE_FIXTURES") == "1":
        FIXTURE.write_text(
            json.dumps(expected, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == expected
