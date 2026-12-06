"""Behaviour that the strict type fixes must keep (narrowing helpers and guards)."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.adaptive_areas.base.adaptive import _registry_changes
from custom_components.adaptive_areas.binary_sensor.presence import (
    AreaStateBinarySensor,
)
from custom_components.adaptive_areas.dashboard import _unseen
from custom_components.adaptive_areas.helpers.environment import (
    AreaEnvironmentEngine,
)


def test_registry_changes_reads_only_a_mapping() -> None:
    """A create or remove event has no changes; anything else than a mapping is empty."""
    assert _registry_changes({"action": "create"}) == {}
    assert _registry_changes({"changes": None}) == {}
    assert _registry_changes({"changes": ["area_id"]}) == {}
    assert _registry_changes({"changes": {"area_id": "kitchen"}}) == {
        "area_id": "kitchen"
    }


def test_unseen_remembers_the_first_occurrence_only() -> None:
    """The dashboard lists a control once, in the first group that contains it."""
    seen: set[str] = set()
    assert _unseen(seen, "light.a") is True
    assert _unseen(seen, "light.a") is False
    assert seen == {"light.a"}


def test_a_regular_area_has_no_meta_children() -> None:
    """The child lookup of a Meta sensor is empty for a regular Area."""
    sensor = SimpleNamespace(area=SimpleNamespace(), hass=None)
    assert AreaStateBinarySensor._meta_children(sensor) == []


def test_environment_listener_may_return_a_task() -> None:
    """A listener that returns something is still an ordinary assessment listener."""
    engine = SimpleNamespace(_subscribers=[])
    remove = AreaEnvironmentEngine.register_listener(engine, lambda: object())
    assert len(engine._subscribers) == 1
    remove()
    assert engine._subscribers == []
