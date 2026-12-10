"""Presence control gate semantics for the dashboard.

A closed gate does not confirm occupancy. The dashboard may still show `clear`
when the Area is reliably not occupied, and `unknown` when no source is evaluable.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
import pytest

from custom_components.adaptive_areas.const import (
    CONF_INCLUDE_ENTITIES,
    CONF_PRESENCE_CONTROL_ENTITIES,
)
from tests.test_dashboard_explicit_presence_sources import (
    AREA,
    PROBE,
    _apply,
    _presence,
    _isolate,
)

pytest_plugins = ["tests.test_dashboard_presence_state"]

GATE = "binary_sensor.probe_gate"


async def _configure(hass: HomeAssistant, multi_area, gate: str, source: str):
    """Set gate and source states before reload, then apply the configuration."""
    _isolate(hass, AREA, multi_area[AREA])
    hass.states.async_set(GATE, gate)
    hass.states.async_set(PROBE, "off")
    await _apply(
        hass,
        AREA,
        **{CONF_INCLUDE_ENTITIES: [PROBE], CONF_PRESENCE_CONTROL_ENTITIES: [GATE]},
    )
    if source != "off":
        hass.states.async_set(PROBE, source)
    await hass.async_block_till_done()


async def test_closed_gate_with_active_source_is_not_confirmed(
    hass, multi_area
) -> None:
    """Gate closed, raw source on: not occupied, raw signal kept visible."""
    await _configure(hass, multi_area, gate="off", source="on")
    presence = await _presence(hass)
    assert presence["state"] == "clear"


async def test_open_gate_with_active_source_is_occupied(hass, multi_area) -> None:
    """Gate open, source on: confirmed occupied."""
    await _configure(hass, multi_area, gate="on", source="on")
    presence = await _presence(hass)
    assert presence["state"] == "occupied"


async def test_closed_gate_with_inactive_source_is_clear(hass, multi_area) -> None:
    """Gate closed, source off: reliably not occupied, so clear."""
    await _configure(hass, multi_area, gate="off", source="off")
    presence = await _presence(hass)
    assert presence["state"] == "clear"


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
async def test_only_non_evaluable_sources_are_unknown(hass, multi_area, state) -> None:
    """Only unavailable or unknown sources: unknown, never clear."""
    await _configure(hass, multi_area, gate="on", source=state)
    presence = await _presence(hass)
    assert presence["state"] == "unknown"
