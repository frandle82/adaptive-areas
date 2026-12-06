"""Test for the logic on automatically reloading areas."""

from datetime import datetime
import logging
from typing import Any

import pytest

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers.device_registry import EVENT_DEVICE_REGISTRY_UPDATED
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
)
from homeassistant.helpers.entity_registry import (
    EVENT_ENTITY_REGISTRY_UPDATED,
    _EventEntityRegistryUpdatedData_CreateRemove,
    _EventEntityRegistryUpdatedData_Update,
)

from custom_components.adaptive_areas.base.adaptive import (
    AdaptiveArea,
    AdaptiveMetaArea,
)
from custom_components.adaptive_areas.const import (
    DOMAIN,
    AdaptiveAreasEvents,
)

from custom_components.adaptive_areas.helpers.area import get_legacy_area
from tests.runtime_helpers import clear_runtimes
from tests.const import MockAreaIds
from tests.helpers import init_integration, shutdown_integration
from tests.mocks import MockBinarySensor

_LOGGER = logging.getLogger(__name__)

# Constants

NORMAL_AREAS = [
    MockAreaIds.KITCHEN.value,
    MockAreaIds.BACKYARD.value,
    MockAreaIds.MASTER_BEDROOM.value,
]
REGULAR_META_AREAS = [
    MockAreaIds.GLOBAL.value,
    MockAreaIds.INTERIOR.value,
    MockAreaIds.EXTERIOR.value,
]
FLOOR_META_AREAS = [
    MockAreaIds.GROUND_LEVEL.value,
    MockAreaIds.FIRST_FLOOR.value,
    MockAreaIds.SECOND_FLOOR.value,
]
ALL_AREAS = NORMAL_AREAS + REGULAR_META_AREAS + FLOOR_META_AREAS


class DebounceTimers:
    """Capture async_call_later callbacks for deterministic debounce tests."""

    def __init__(self) -> None:
        """Initialize the timer capture."""
        self._timers: list[dict[str, Any]] = []

    def __call__(self, _hass, delay, callback):
        """Store a cancellable callback."""
        timer = {"delay": delay, "callback": callback, "cancelled": False}
        self._timers.append(timer)

        def cancel() -> None:
            timer["cancelled"] = True

        return cancel

    @property
    def active_count(self) -> int:
        """Return pending, non-cancelled timer count."""
        return sum(not timer["cancelled"] for timer in self._timers)

    async def fire_active(self, hass: HomeAssistant) -> None:
        """Run all currently pending callbacks once."""
        timers = list(self._timers)
        for timer in timers:
            if timer["cancelled"]:
                continue
            timer["cancelled"] = True
            timer["callback"](None)
        await hass.async_block_till_done()


@pytest.fixture(autouse=True)
def immediate_meta_reload(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run coalesced meta-area reload callbacks on the next loop iteration."""

    def _call_later(_hass, _delay, callback):
        handle = hass.loop.call_soon(callback, None)
        return handle.cancel

    monkeypatch.setattr(
        "custom_components.adaptive_areas.base.adaptive.async_call_later", _call_later
    )
    monkeypatch.setattr(
        "custom_components.adaptive_areas.async_call_later", _call_later
    )


# Helpers


def get_config_entry_by_area_name(hass: HomeAssistant, area_name: str) -> str | None:
    """Fetch config_entry_id from an area's name."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        area = get_legacy_area(hass, entry)
        if area is not None and area.id == area_name.lower():
            return entry.entry_id

    return None


def get_entry_by_area_name(hass: HomeAssistant, area_name: str) -> AdaptiveArea | None:
    """Fetch AdaptiveArea object from an area's name."""
    config_entry_id = get_config_entry_by_area_name(hass, area_name)
    if not config_entry_id:
        return None

    entry = hass.config_entries.async_get_entry(config_entry_id)
    return get_legacy_area(hass, entry) if entry is not None else None


# Tests


async def test_reload_on_entity_area_change(
    hass: HomeAssistant,
    entities_binary_sensor_motion_all_areas_with_meta: dict[
        MockAreaIds, list[MockBinarySensor]
    ],
    _setup_integration_all_areas_with_meta,
) -> None:
    """Test that only corresponding areas reload when an entity changes state."""

    # Check all areas' timestamp
    area_timestamp_map: dict[str, datetime] = {}
    for area in NORMAL_AREAS:
        area_object = get_entry_by_area_name(hass, area)
        assert area_object
        area_timestamp_map[area] = area_object.timestamp

    # Simulate entity changing area_id (this triggers "all areas reload" logic in AdaptiveArea)
    event_data: _EventEntityRegistryUpdatedData_Update = {
        "action": "update",
        "entity_id": "sensor.test",
        "changes": {"area_id": MockAreaIds.KITCHEN.value},
    }
    hass.bus.async_fire(EVENT_ENTITY_REGISTRY_UPDATED, event_data)
    await hass.async_block_till_done()

    await hass.async_block_till_done()

    # Check all areas' timestamp against the previous map
    for area in NORMAL_AREAS:
        area_object = get_entry_by_area_name(hass, area)
        assert area_object
        if area == MockAreaIds.KITCHEN.value:
            assert area_timestamp_map[area] != area_object.timestamp
        else:
            assert area_timestamp_map[area] == area_object.timestamp


async def test_meta_reload_from_single_reload(
    hass: HomeAssistant,
    entities_binary_sensor_motion_all_areas_with_meta: dict[
        MockAreaIds, list[MockBinarySensor]
    ],
    _setup_integration_all_areas_with_meta,
) -> None:
    """Test that the corresponding meta-areas reload when a child area reloads."""

    # Check all areas' timestamp
    area_timestamp_map: dict[str, datetime] = {}
    for area in ALL_AREAS:
        area_object = get_entry_by_area_name(hass, area)
        assert area_object
        area_timestamp_map[area] = area_object.timestamp

    # Simulate entity changing area_id (this triggers "all areas reload" logic in AdaptiveArea)
    kitchen_motion_sensor_id = entities_binary_sensor_motion_all_areas_with_meta[
        MockAreaIds.KITCHEN
    ][0].entity_id

    event_data: _EventEntityRegistryUpdatedData_CreateRemove = {
        "action": "remove",
        "entity_id": kitchen_motion_sensor_id,
    }
    hass.bus.async_fire(EVENT_ENTITY_REGISTRY_UPDATED, event_data)
    await hass.async_block_till_done()

    def _assert_has_reloaded(area_name: str):
        area_object = get_entry_by_area_name(hass, area_name)
        assert area_object
        assert area_object.timestamp != area_timestamp_map[area_name]

    def _assert_has_not_reloaded(area_name: str):
        area_object = get_entry_by_area_name(hass, area_name)
        assert area_object
        assert area_object.timestamp == area_timestamp_map[area_name]

    await hass.async_block_till_done()

    # Check corresponding area reloaded
    _assert_has_reloaded(MockAreaIds.KITCHEN.value)

    # Check corresponding meta-areas reloaded
    _assert_has_reloaded(MockAreaIds.INTERIOR.value)
    _assert_has_reloaded(MockAreaIds.GLOBAL.value)
    _assert_has_reloaded(MockAreaIds.FIRST_FLOOR.value)

    # Check other areas didn't reload
    _assert_has_not_reloaded(MockAreaIds.MASTER_BEDROOM.value)
    _assert_has_not_reloaded(MockAreaIds.BACKYARD.value)
    _assert_has_not_reloaded(MockAreaIds.EXTERIOR.value)
    _assert_has_not_reloaded(MockAreaIds.SECOND_FLOOR.value)
    _assert_has_not_reloaded(MockAreaIds.GROUND_LEVEL.value)


async def test_start_event_does_not_reload_regular_area(
    hass: HomeAssistant,
    basic_config_entry,
) -> None:
    """Do not perform a second full setup when Home Assistant starts."""
    hass.set_state(CoreState.starting)
    loaded: list[tuple] = []

    @callback
    def _loaded(*args) -> None:
        loaded.append(args)

    remove = async_dispatcher_connect(hass, AdaptiveAreasEvents.AREA_LOADED, _loaded)
    await init_integration(hass, [basic_config_entry])
    area = get_entry_by_area_name(hass, basic_config_entry.data["id"])
    assert area is not None
    initial_timestamp = area.timestamp

    # Exercise the deferred startup path independently of integration setup,
    # which moves the test Home Assistant instance to running.
    loaded.clear()
    hass.set_state(CoreState.not_running)
    area.finalize_init()

    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()

    current_area = get_entry_by_area_name(hass, basic_config_entry.data["id"])
    assert current_area is area
    assert current_area.timestamp == initial_timestamp
    assert len(loaded) == 1
    assert loaded[0][-1] is True

    remove()
    await shutdown_integration(hass, [basic_config_entry])


async def test_running_area_emits_area_loaded_once(
    hass: HomeAssistant, basic_config_entry
) -> None:
    """Running startup path dispatches exactly once on event loop."""
    loaded: list[tuple] = []

    @callback
    def _loaded(*args) -> None:
        loaded.append(args)

    remove = async_dispatcher_connect(hass, AdaptiveAreasEvents.AREA_LOADED, _loaded)
    await init_integration(hass, [basic_config_entry])
    await hass.async_block_till_done()

    assert len(loaded) == 1
    assert loaded[0][-1] is False

    remove()
    await shutdown_integration(hass, [basic_config_entry])


async def test_adaptive_entity_reload_is_idempotent(
    hass: HomeAssistant,
    _setup_integration_basic,
) -> None:
    """Repeated registry refreshes must not duplicate generated entities."""
    area = get_entry_by_area_name(hass, MockAreaIds.KITCHEN.value)
    assert area is not None

    area.load_adaptive_entities()
    first_load = {
        domain: list(entities) for domain, entities in area.adaptive_entities.items()
    }
    area.load_adaptive_entities()

    assert area.adaptive_entities == first_load


async def test_registry_event_burst_debounces_to_one_reload(
    hass: HomeAssistant,
    entities_binary_sensor_motion_one: list[MockBinarySensor],
    _setup_integration_basic,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Many relevant registry events schedule one config-entry reload."""
    timers = DebounceTimers()
    reloads: list[str] = []
    monkeypatch.setattr("custom_components.adaptive_areas.async_call_later", timers)
    monkeypatch.setattr(
        hass.config_entries,
        "async_schedule_reload",
        lambda entry_id: reloads.append(entry_id),
    )
    area = get_entry_by_area_name(hass, MockAreaIds.KITCHEN.value)
    assert area is not None
    area._area_devices.append("device_kitchen")  # pylint: disable=protected-access
    entity_id = entities_binary_sensor_motion_one[0].entity_id

    for _index in range(20):
        hass.bus.async_fire(
            EVENT_ENTITY_REGISTRY_UPDATED,
            {
                "action": "update",
                "entity_id": entity_id,
                "changes": {"area_id": MockAreaIds.KITCHEN.value},
            },
        )
    for _index in range(10):
        hass.bus.async_fire(
            EVENT_DEVICE_REGISTRY_UPDATED,
            {
                "action": "update",
                "device_id": "device_kitchen",
                "changes": {"area_id": MockAreaIds.KITCHEN.value},
            },
        )
    await hass.async_block_till_done()

    assert timers.active_count == 2  # reload + repair evaluation
    assert reloads == []

    await timers.fire_active(hass)

    kitchen_entry_id = get_config_entry_by_area_name(hass, MockAreaIds.KITCHEN.value)
    assert reloads == [kitchen_entry_id]


async def test_spaced_registry_events_extend_single_debounce_window(
    hass: HomeAssistant,
    entities_binary_sensor_motion_one: list[MockBinarySensor],
    _setup_integration_basic,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Slightly spaced events replace the pending timer instead of stacking."""
    timers = DebounceTimers()
    reloads: list[str] = []
    monkeypatch.setattr("custom_components.adaptive_areas.async_call_later", timers)
    monkeypatch.setattr(
        hass.config_entries,
        "async_schedule_reload",
        lambda entry_id: reloads.append(entry_id),
    )
    entity_id = entities_binary_sensor_motion_one[0].entity_id

    for _offset_ms in (0, 200, 400, 800, 1200):
        hass.bus.async_fire(
            EVENT_ENTITY_REGISTRY_UPDATED,
            {
                "action": "update",
                "entity_id": entity_id,
                "changes": {"area_id": MockAreaIds.KITCHEN.value},
            },
        )
        await hass.async_block_till_done()
        assert timers.active_count == 2

    await timers.fire_active(hass)

    kitchen_entry_id = get_config_entry_by_area_name(hass, MockAreaIds.KITCHEN.value)
    assert reloads == [kitchen_entry_id]


async def test_irrelevant_area_registry_event_does_not_reload_other_area(
    hass: HomeAssistant,
    entities_binary_sensor_motion_all_areas_with_meta: dict[
        MockAreaIds, list[MockBinarySensor]
    ],
    _setup_integration_all_areas_with_meta,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Changes in one Area do not reload unrelated regular Areas."""
    timers = DebounceTimers()
    reloads: list[str] = []
    monkeypatch.setattr("custom_components.adaptive_areas.async_call_later", timers)
    monkeypatch.setattr(
        hass.config_entries,
        "async_schedule_reload",
        lambda entry_id: reloads.append(entry_id),
    )
    entity_id = entities_binary_sensor_motion_all_areas_with_meta[MockAreaIds.KITCHEN][
        0
    ].entity_id

    hass.bus.async_fire(
        EVENT_ENTITY_REGISTRY_UPDATED,
        {
            "action": "update",
            "entity_id": entity_id,
            "changes": {"area_id": MockAreaIds.KITCHEN.value},
        },
    )
    await hass.async_block_till_done()
    await timers.fire_active(hass)

    bedroom_entry_id = get_config_entry_by_area_name(
        hass, MockAreaIds.MASTER_BEDROOM.value
    )
    assert bedroom_entry_id not in reloads


async def test_generated_adaptive_entity_registry_event_does_not_reload(
    hass: HomeAssistant,
    _setup_integration_basic,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Generated Adaptive Areas entities do not trigger self-reload loops."""
    timers = DebounceTimers()
    reloads: list[str] = []
    monkeypatch.setattr("custom_components.adaptive_areas.async_call_later", timers)
    monkeypatch.setattr(
        hass.config_entries,
        "async_schedule_reload",
        lambda entry_id: reloads.append(entry_id),
    )

    hass.bus.async_fire(
        EVENT_ENTITY_REGISTRY_UPDATED,
        {
            "action": "create",
            "entity_id": "binary_sensor.adaptive_areas_presence_tracking_kitchen_area_state",
        },
    )
    await hass.async_block_till_done()
    await timers.fire_active(hass)

    assert reloads == []


async def test_repair_evaluation_registry_burst_is_debounced(
    hass: HomeAssistant,
    entities_binary_sensor_motion_one: list[MockBinarySensor],
    _setup_integration_basic,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Registry bursts run one deferred Repair evaluation per affected entry."""
    timers = DebounceTimers()
    evaluations: list[str] = []
    monkeypatch.setattr("custom_components.adaptive_areas.async_call_later", timers)

    async def _evaluate(_hass, config_entry):
        evaluations.append(config_entry.entry_id)
        return {"missing_area": False}

    monkeypatch.setattr(
        "custom_components.adaptive_areas.async_evaluate_config_entry",
        _evaluate,
    )
    monkeypatch.setattr(hass.config_entries, "async_schedule_reload", lambda _id: None)
    entity_id = entities_binary_sensor_motion_one[0].entity_id

    for _index in range(15):
        hass.bus.async_fire(
            EVENT_ENTITY_REGISTRY_UPDATED,
            {
                "action": "update",
                "entity_id": entity_id,
                "changes": {"area_id": MockAreaIds.KITCHEN.value},
            },
        )
    await hass.async_block_till_done()
    await timers.fire_active(hass)

    kitchen_entry_id = get_config_entry_by_area_name(hass, MockAreaIds.KITCHEN.value)
    assert evaluations.count(kitchen_entry_id) == 1


async def test_unload_cancels_pending_reload_and_repair_timers(
    hass: HomeAssistant,
    entities_binary_sensor_motion_one: list[MockBinarySensor],
    basic_config_entry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pending debounce callbacks are removed during unload."""
    timers = DebounceTimers()
    reloads: list[str] = []
    monkeypatch.setattr("custom_components.adaptive_areas.async_call_later", timers)
    monkeypatch.setattr(
        hass.config_entries,
        "async_schedule_reload",
        lambda entry_id: reloads.append(entry_id),
    )
    await init_integration(hass, [basic_config_entry])
    entity_id = entities_binary_sensor_motion_one[0].entity_id

    hass.bus.async_fire(
        EVENT_ENTITY_REGISTRY_UPDATED,
        {
            "action": "update",
            "entity_id": entity_id,
            "changes": {"area_id": MockAreaIds.KITCHEN.value},
        },
    )
    await hass.async_block_till_done()
    assert timers.active_count == 2

    await shutdown_integration(hass, [basic_config_entry])
    await timers.fire_active(hass)

    assert reloads == []


async def test_shutdown_suppresses_pending_registry_reload(
    hass: HomeAssistant,
    entities_binary_sensor_motion_one: list[MockBinarySensor],
    _setup_integration_basic,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pending debounce callbacks do not reload while Home Assistant stops."""
    timers = DebounceTimers()
    reloads: list[str] = []
    monkeypatch.setattr("custom_components.adaptive_areas.async_call_later", timers)
    monkeypatch.setattr(
        hass.config_entries,
        "async_schedule_reload",
        lambda entry_id: reloads.append(entry_id),
    )
    entity_id = entities_binary_sensor_motion_one[0].entity_id

    hass.bus.async_fire(
        EVENT_ENTITY_REGISTRY_UPDATED,
        {
            "action": "update",
            "entity_id": entity_id,
            "changes": {"area_id": MockAreaIds.KITCHEN.value},
        },
    )
    await hass.async_block_till_done()
    hass.set_state(CoreState.not_running)
    await timers.fire_active(hass)

    assert reloads == []


async def test_meta_area_loaded_burst_schedules_one_reload(
    hass: HomeAssistant,
    all_areas_with_meta_config_entry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Many child AREA_LOADED signals produce one meta-area reload."""
    timers = DebounceTimers()
    reloads: list[str] = []
    monkeypatch.setattr(
        "custom_components.adaptive_areas.base.adaptive.async_call_later", timers
    )
    monkeypatch.setattr(
        hass.config_entries,
        "async_schedule_reload",
        lambda entry_id: reloads.append(entry_id),
    )
    entry = next(
        config_entry
        for config_entry in all_areas_with_meta_config_entry
        if config_entry.data["id"] == MockAreaIds.GLOBAL.value
    )
    clear_runtimes(hass)
    area = AdaptiveMetaArea(
        hass,
        type(
            "BasicArea",
            (),
            {
                "id": MockAreaIds.GLOBAL.value,
                "name": MockAreaIds.GLOBAL.value,
                "icon": None,
                "floor_id": None,
            },
        )(),
        entry,
    )

    for _index in range(20):
        area.schedule_reload(initial_load=True)

    assert timers.active_count == 1
    await timers.fire_active(hass)
    assert reloads == [entry.entry_id]
