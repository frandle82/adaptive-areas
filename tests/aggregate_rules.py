"""Reference of how the panel applies the aggregate DTO rules to edited features.

The panel (`_aggRequired`, `_aggMinimum` in frontend/adaptive-areas-panel.js) evaluates
the requirement and minimum rules of `aggregate_selection_dto` for the configuration
being edited. This module does the same in Python so tests can compare it with the
backend functions; tests/frontend/run.mjs checks the panel against the cases these
tests record (tests/frontend/fixtures/aggregate_requirement_cases.json).
"""

from __future__ import annotations

from typing import Any


def _class_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(str(item) for item in value if item))


def _positive(value: Any) -> bool:
    try:
        return float(value or 0) > 0
    except TypeError, ValueError:
        return False


def apply_dto_requirements(
    dto: dict[str, Any], features: dict[str, Any]
) -> dict[str, dict[str, list[str]]]:
    """Return {domain: {device_class: [requiring sources]}} for edited features."""
    required: dict[str, dict[str, list[str]]] = {"sensor": {}, "binary_sensor": {}}
    if "aggregates" not in features:
        return required
    for rule in dto["requirements"]:
        if rule["feature"] not in features:
            continue
        config = features[rule["feature"]]
        config = config if isinstance(config, dict) else {}
        if "positive" in rule and not _positive(config.get(rule["positive"])):
            continue
        classes = (
            rule["classes"]
            if "classes" in rule
            else _class_list(config.get(rule["option"], rule["default"]))
        )
        for device_class in classes:
            sources = required[rule["domain"]].setdefault(str(device_class), [])
            if rule["source"] not in sources:
                sources.append(rule["source"])
    return required


def apply_dto_minimum(
    dto: dict[str, Any], features: dict[str, Any], domain: str, device_class: str
) -> int:
    """Return the minimum number of sources for edited features."""
    minimum = dto["minimum"]
    if device_class in apply_dto_requirements(dto, features)[domain]:
        return minimum["required"]
    aggregates = features.get("aggregates")
    value = aggregates.get(minimum["option"]) if isinstance(aggregates, dict) else None
    try:
        return max(int(value), 0) if value is not None else minimum["fallback"][domain]
    except TypeError, ValueError:
        return minimum["fallback"][domain]
