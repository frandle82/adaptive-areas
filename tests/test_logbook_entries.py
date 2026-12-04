"""Functional entries in the native logbook (``logbook.log``), Phase M decisions D2-D4, E6."""

import asyncio
from types import SimpleNamespace

from homeassistant.core import Context, HomeAssistant

from custom_components.adaptive_areas.dashboard_texts import load_dashboard_texts
from custom_components.adaptive_areas.helpers.climate_profile import ClimateProfile
from custom_components.adaptive_areas.helpers.diagnostics import (
    LOGBOOK_TEXTS,
    async_log_functional,
)
from custom_components.adaptive_areas.switch.climate_control import (
    ClimateControlSwitch,
)


def _capture(hass: HomeAssistant) -> list:
    calls: list = []

    async def _log(call) -> None:
        calls.append(call)

    hass.services.async_register("logbook", "log", _log)
    return calls


async def test_without_logbook_nothing_is_written_and_nothing_fails(hass) -> None:
    """No logbook service: no entry, no task, no exception."""
    async_log_functional(hass, "manual_override_started", name="Kitchen")
    await hass.async_block_till_done()
    assert not hass.services.has_service("logbook", "log")


async def test_entry_uses_the_system_language_and_the_given_context(hass) -> None:
    """German text from the dashboard texts; entity and Context are passed through."""
    hass.data[LOGBOOK_TEXTS] = load_dashboard_texts("de")
    calls = _capture(hass)
    context = Context()
    async_log_functional(
        hass,
        "climate_preset_failed",
        name="Küche",
        entity_id="switch.kitchen_climate",
        context=context,
        preset="eco",
    )
    await hass.async_block_till_done()
    (call,) = calls
    assert call.data == {
        "name": "Küche",
        "message": "Klimasteuerung konnte das Preset eco nicht setzen",
        "entity_id": "switch.kitchen_climate",
    }
    assert call.context.id == context.id


async def test_climate_preset_failure_is_logged_once_per_cause(hass) -> None:
    """Same cause: one entry. A success resets it, so a later failure is logged again.

    The preset call is blocking: a missing climate service and a failing integration
    both reach the switch.
    """
    calls = _capture(hass)

    async def _set_preset(call) -> None:
        return None

    hass.states.async_set("climate.kitchen", "heat", {"preset_modes": ["comfort"]})
    switch = object.__new__(ClimateControlSwitch)
    switch.hass = hass
    switch.entity_id = "switch.kitchen_climate"
    switch.climate_entity_id = "climate.kitchen"
    switch.logger = SimpleNamespace(error=lambda *args: None)
    switch.area = SimpleNamespace(name="Kitchen", trace_decision=lambda **kwargs: None)
    switch._command_lock = asyncio.Lock()
    switch._still_wanted = lambda identity, sequence: True
    profile = ClimateProfile("preset", "comfort")

    for _ in range(2):
        await switch.apply_profile("occupied", profile)
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data["entity_id"] == "switch.kitchen_climate"
    hass.services.async_register("climate", "set_preset_mode", _set_preset)
    await switch.apply_profile("occupied", profile)
    hass.services.async_remove("climate", "set_preset_mode")
    await switch.apply_profile("occupied", profile)
    await hass.async_block_till_done()
    assert len(calls) == 2
