"""Quality Scale rule parallel-updates: every platform states its limit explicitly."""

import importlib

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_platform

from custom_components.adaptive_areas.const import DOMAIN

from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)

PLATFORM_MODULES = (
    "binary_sensor",
    "cover",
    "fan",
    "light",
    "media_player",
    "number",
    "sensor",
    "switch",
)


@pytest.mark.parametrize("platform", PLATFORM_MODULES)
def test_platform_declares_unlimited_parallel_updates(platform: str) -> None:
    """Each platform sets 0.

    The platforms are event driven. An explicit 0 also prevents Home Assistant's default
    limit of 1 should an entity ever gain a synchronous update method.
    """
    module = importlib.import_module(f"custom_components.adaptive_areas.{platform}")
    assert module.PARALLEL_UPDATES == 0


async def test_loaded_platforms_apply_no_semaphore(hass: HomeAssistant) -> None:
    """Home Assistant derives no update semaphore for any loaded platform."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=data)
    await init_integration(hass, [entry])

    platforms = entity_platform.async_get_platforms(hass, DOMAIN)
    assert {p.domain for p in platforms} >= {
        "binary_sensor",
        "light",
        "sensor",
        "switch",
    }
    for platform in platforms:
        assert platform.parallel_updates is None, platform.domain
    await shutdown_integration(hass, [entry])
