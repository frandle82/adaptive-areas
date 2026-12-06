"""Quality Scale rule action-setup: services exist from async_setup on."""

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_AREA_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.setup import async_setup_component

from custom_components.adaptive_areas import CONFIG_SCHEMA
from custom_components.adaptive_areas.const import (
    ATTR_SCORE,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_ROOM_USAGE,
    CONF_PRESENCE_MINUTES_TO_DUE,
    DATA_AREA_OBJECT,
    DOMAIN,
    MODULE_DATA,
    SERVICE_MARK_CLEANED,
    SERVICE_RESET,
    SERVICE_SET_SCORE,
)

from tests.const import MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)

SERVICES = (SERVICE_MARK_CLEANED, SERVICE_RESET, SERVICE_SET_SCORE)


def _entry(area_id: MockAreaIds) -> MockConfigEntry:
    data = get_basic_config_entry_data(area_id)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_ROOM_USAGE: {CONF_PRESENCE_MINUTES_TO_DUE: 10}
    }
    return MockConfigEntry(domain=DOMAIN, data=data, version=2, minor_version=8)


def _plain_entry(area_id: MockAreaIds) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data=get_basic_config_entry_data(area_id),
        version=2,
        minor_version=8,
    )


async def test_services_registered_in_async_setup_without_entries(
    hass: HomeAssistant,
) -> None:
    """No config entry is needed for the service definitions to exist."""
    assert await async_setup_component(hass, DOMAIN, {})
    for service in SERVICES:
        assert hass.services.has_service(DOMAIN, service)


async def test_call_without_loaded_entry_raises_validation_error(
    hass: HomeAssistant,
) -> None:
    """A call with nothing loaded fails in a controlled way."""
    assert await async_setup_component(hass, DOMAIN, {})
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_MARK_CLEANED,
            {ATTR_AREA_ID: [MockAreaIds.KITCHEN.value]},
            blocking=True,
        )
    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "cleaning_tracker_unavailable"


async def test_call_for_unloaded_entry_reports_not_loaded(
    hass: HomeAssistant,
) -> None:
    """An existing but unloaded entry gets its own error."""
    loaded = _entry(MockAreaIds.KITCHEN)
    other = _entry(MockAreaIds.LIVING_ROOM)
    await init_integration(
        hass, [loaded, other], areas=[MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    )
    assert await hass.config_entries.async_unload(other.entry_id)
    await hass.async_block_till_done()
    assert other.state is ConfigEntryState.NOT_LOADED

    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RESET,
            {ATTR_AREA_ID: [MockAreaIds.LIVING_ROOM.value]},
            blocking=True,
        )
    assert err.value.translation_key == "area_not_loaded"
    await shutdown_integration(hass, [loaded])


async def test_call_for_area_without_cleaning_tracker(hass: HomeAssistant) -> None:
    """A loaded Area without the Cleaning Tracker is rejected, nothing changes."""
    plain = _plain_entry(MockAreaIds.KITCHEN)
    await init_integration(hass, [plain])
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_SCORE,
            {ATTR_AREA_ID: [MockAreaIds.KITCHEN.value], ATTR_SCORE: 10},
            blocking=True,
        )
    assert err.value.translation_key == "cleaning_tracker_unavailable"
    await shutdown_integration(hass, [plain])


async def test_unloading_one_area_keeps_services_and_other_area_works(
    hass: HomeAssistant,
) -> None:
    """Unloading an entry never removes the global services."""
    kitchen = _entry(MockAreaIds.KITCHEN)
    living = _entry(MockAreaIds.LIVING_ROOM)
    await init_integration(
        hass, [kitchen, living], areas=[MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    )
    living_area = hass.data[MODULE_DATA][living.entry_id][DATA_AREA_OBJECT]

    assert await hass.config_entries.async_unload(kitchen.entry_id)
    await hass.async_block_till_done()
    for service in SERVICES:
        assert hass.services.has_service(DOMAIN, service)

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_SCORE,
        {ATTR_AREA_ID: [living_area.id], ATTR_SCORE: 40},
        blocking=True,
    )
    assert living_area.room_usage.assessment["score"] == 40
    await shutdown_integration(hass, [living])


async def test_services_survive_last_unload_and_reload_without_duplicates(
    hass: HomeAssistant,
) -> None:
    """Services stay after the last entry unloads and re-setup registers nothing twice."""
    entry = _entry(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    handlers = {
        s: hass.services.async_services_for_domain(DOMAIN)[s].job for s in SERVICES
    }

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    for service in SERVICES:
        assert hass.services.has_service(DOMAIN, service)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    for service in SERVICES:
        assert (
            hass.services.async_services_for_domain(DOMAIN)[service].job
            is handlers[service]
        )
    area = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
    await hass.services.async_call(
        DOMAIN, SERVICE_MARK_CLEANED, {ATTR_AREA_ID: [area.id]}, blocking=True
    )
    await shutdown_integration(hass, [entry])


async def test_service_schemas_are_unchanged(hass: HomeAssistant) -> None:
    """Names and public schemas stay stable."""
    assert SERVICES == ("mark_cleaned", "reset", "set_score")
    entry = _entry(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(DOMAIN, SERVICE_MARK_CLEANED, {}, blocking=True)
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_SCORE,
            {ATTR_AREA_ID: [MockAreaIds.KITCHEN.value]},
            blocking=True,
        )
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_SCORE,
            {ATTR_AREA_ID: [MockAreaIds.KITCHEN.value], ATTR_SCORE: -1},
            blocking=True,
        )
    await shutdown_integration(hass, [entry])


def test_config_schema_is_config_entry_only(caplog: pytest.LogCaptureFixture) -> None:
    """The integration has no YAML configuration; YAML is reported, not accepted."""
    assert CONFIG_SCHEMA({}) == {}
    CONFIG_SCHEMA({DOMAIN: {"anything": 1}})
    assert "does not support YAML setup" in caplog.text
