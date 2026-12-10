"""Lifecycle of the per-area stores: reload keeps them, removal currently leaves them.

Characterization tests for the investigation in
``docs/quality-scale/ENERGY_STORAGE_LIFECYCLE_INVESTIGATION.md``. Two stores are
written below ``.storage`` and keyed by area id only:

* ``energy_aggregate.<area_id>`` (monotonic energy total, no domain prefix)
* ``adaptive_areas.cleaning_tracker.<area_id>``

Nothing deletes them when a config entry is removed. The removal tests document that
behaviour; if a deliberate cleanup is added later, they must be changed together with
the product decision (never on reload or during the legacy migration).
"""

from __future__ import annotations

from datetime import timedelta

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.dt import utcnow

from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_ROOM_USAGE,
    DOMAIN,
    SERVICE_RESET,
    SERVICE_SET_SCORE,
)
from tests.const import MockAreaIds
from tests.helpers import (
    global_config_entry,
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
)
from tests.mocks import MockSensor

AREA = MockAreaIds.KITCHEN


def _meters() -> list[MockSensor]:
    return [
        MockSensor(
            name=f"energy_meter_{index}",
            unique_id=f"energy_meter_{index}",
            native_value=10 + index,
            device_class=SensorDeviceClass.ENERGY,
            native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            extra_state_attributes={"unit_of_measurement": UnitOfEnergy.KILO_WATT_HOUR},
        )
        for index in (1, 2)
    ]


async def _stores(hass: HomeAssistant) -> tuple[dict | None, dict | None]:
    energy = await Store(hass, 1, f"energy_aggregate.{AREA.value}").async_load()
    cleaning = await Store(
        hass, 1, f"adaptive_areas.cleaning_tracker.{AREA.value}"
    ).async_load()
    return energy, cleaning


async def _setup_with_stores(hass: HomeAssistant) -> MockConfigEntry:
    await setup_mock_entities(hass, "sensor", {AREA: _meters()})
    data = get_basic_config_entry_data(AREA)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_AGGREGATION: {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["energy"],
        },
        CONF_FEATURE_ROOM_USAGE: {},
    }
    entry = global_config_entry(data)
    await init_integration(hass, [entry], areas=[AREA])
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_SCORE,
        {"area_id": [AREA.value], "score": 42},
        blocking=True,
    )
    async_fire_time_changed(hass, utcnow() + timedelta(seconds=2))
    await hass.async_block_till_done()
    return entry


async def test_reload_keeps_both_stores(hass: HomeAssistant) -> None:
    """A regular reload must keep the persistent data untouched."""
    entry = await _setup_with_stores(hass)
    before = await _stores(hass)
    assert before[0] and before[1]

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert await _stores(hass) == before


async def test_entry_removal_currently_leaves_both_stores(
    hass: HomeAssistant,
) -> None:
    """Characterization: removing the entry does not delete the area-keyed stores."""
    entry = await _setup_with_stores(hass)
    before = await _stores(hass)
    assert before[0] and before[1]

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert not hass.config_entries.async_entries(DOMAIN)
    assert await _stores(hass) == before


async def test_reset_action_removes_only_the_cleaning_tracker_store(
    hass: HomeAssistant,
) -> None:
    """The reset action is the only deletion path, and it covers one store."""
    await _setup_with_stores(hass)
    energy_before, cleaning_before = await _stores(hass)
    assert energy_before and cleaning_before

    await hass.services.async_call(
        DOMAIN, SERVICE_RESET, {"area_id": [AREA.value]}, blocking=True
    )
    await hass.async_block_till_done()

    energy, cleaning = await _stores(hass)
    assert energy == energy_before
    assert cleaning is None
