"""Small pure helpers of the dashboard DTO builder."""

import pytest

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State

from custom_components.adaptive_areas import dashboard


def test_source_status_classes() -> None:
    """A source is missing, unavailable, unknown or available; nothing is guessed."""
    assert dashboard._source_status(None) == "missing"
    assert (
        dashboard._source_status(State("sensor.a", STATE_UNAVAILABLE)) == "unavailable"
    )
    assert dashboard._source_status(State("sensor.a", STATE_UNKNOWN)) == "unknown"
    assert dashboard._source_status(State("sensor.a", "5")) == "available"


def test_status_of_falls_back_to_availability() -> None:
    """Sources without an explicit status use their availability flag."""
    assert dashboard._status_of({"status": "missing"}) == "missing"
    assert dashboard._status_of({"available": True}) == "available"
    assert dashboard._status_of({}) == "unavailable"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (None, "not_configured"),
        ({"status": "missing"}, "source_missing"),
        ({"status": "unavailable", "available": False}, "source_unavailable"),
        ({"status": "available", "available": True}, "configured_source"),
    ],
)
def test_brightness_reason(source, expected) -> None:
    """The brightness reason names the real source state and invents no source."""
    assert dashboard._brightness_reason(source) == expected


def test_trace_timestamp_accepts_only_iso_strings() -> None:
    """Non-strings and malformed values are dropped, valid UTC values are kept."""
    assert dashboard._trace_timestamp(5) is None
    assert dashboard._trace_timestamp("yesterday") is None
    assert dashboard._trace_timestamp("2026-12-06T10:00:00Z") == "2026-12-06T10:00:00Z"


def test_aggregate_without_entities_exposes_counts_only() -> None:
    """Non-administrators receive source counts and no entity IDs."""
    result = dashboard._aggregate_without_entities(
        {
            "entity_id": "sensor.secret",
            "name": "Temperature",
            "sources": [{"available": True, "entity_id": "x"}, {"available": False}],
        }
    )
    assert result == {"name": "Temperature", "sources": {"total": 2, "available": 1}}
