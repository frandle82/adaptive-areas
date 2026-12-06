"""Tests for the persistent adaptive Cleaning Tracker."""

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
import voluptuous as vol

from homeassistant.const import ATTR_AREA_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity_registry import async_get as async_get_entity_registry
from homeassistant.util import dt as dt_util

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
    AdaptiveAreasEvents,
)

from tests.const import MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)


def _entry(area_id: MockAreaIds, threshold_minutes: float) -> MockConfigEntry:
    """Create a current-version Cleaning Tracker config entry."""
    data = get_basic_config_entry_data(area_id)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_ROOM_USAGE: {CONF_PRESENCE_MINUTES_TO_DUE: threshold_minutes}
    }
    return MockConfigEntry(domain=DOMAIN, data=data, version=2, minor_version=8)


def _due_entity(area_id: MockAreaIds) -> str:
    return f"binary_sensor.adaptive_areas_room_usage_{area_id}_cleaning_due"


async def test_two_areas_accumulate_independently_and_services_support_multiple(
    hass: HomeAssistant,
    freezer,
) -> None:
    """Parallel Areas do not share counters and services accept Area lists."""
    kitchen_entry = _entry(MockAreaIds.KITCHEN, 2)
    living_entry = _entry(MockAreaIds.LIVING_ROOM, 2)
    entries = [kitchen_entry, living_entry]
    await init_integration(
        hass,
        entries,
        areas=[MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM],
    )
    kitchen = hass.data[MODULE_DATA][kitchen_entry.entry_id][DATA_AREA_OBJECT]
    living = hass.data[MODULE_DATA][living_entry.entry_id][DATA_AREA_OBJECT]
    assert kitchen.room_usage is not None
    assert living.room_usage is not None

    kitchen.states = ["occupied"]
    async_dispatcher_send(
        hass, AdaptiveAreasEvents.AREA_STATE_CHANGED, kitchen.id, ([], [])
    )
    freezer.tick(40)
    kitchen.room_usage._publish(dt_util.utcnow())
    assert kitchen.room_usage._effective_presence_seconds(dt_util.utcnow()) == 40
    assert living.room_usage.assessment["cumulative_presence_seconds"] == 0

    freezer.tick(80)
    kitchen.room_usage._publish(dt_util.utcnow())
    assert kitchen.room_usage.assessment["score"] == 100
    assert hass.states.get(_due_entity(MockAreaIds.KITCHEN)).state == STATE_ON
    assert hass.states.get(_due_entity(MockAreaIds.LIVING_ROOM)).state == STATE_OFF

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_SCORE,
        {ATTR_AREA_ID: [kitchen.id, living.id], ATTR_SCORE: 75},
        blocking=True,
    )
    assert (
        hass.states.get(_due_entity(MockAreaIds.KITCHEN)).attributes["cleaning_score"]
        == 75.0
    )
    assert (
        hass.states.get(_due_entity(MockAreaIds.LIVING_ROOM)).attributes[
            "cleaning_score"
        ]
        == 75.0
    )

    await hass.services.async_call(
        DOMAIN,
        SERVICE_MARK_CLEANED,
        {ATTR_AREA_ID: [kitchen.id, living.id]},
        blocking=True,
    )
    for area_id in (MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM):
        state = hass.states.get(_due_entity(area_id))
        assert state is not None
        assert state.state == STATE_OFF
        assert state.attributes["cleaning_score"] == 0.0
        assert state.attributes["last_cleaned"] is not None

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_SCORE,
        {ATTR_AREA_ID: [kitchen.id, living.id], ATTR_SCORE: 100},
        blocking=True,
    )
    for area_id in (MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM):
        assert hass.states.get(_due_entity(area_id)).state == STATE_ON

    await hass.services.async_call(
        DOMAIN,
        SERVICE_RESET,
        {ATTR_AREA_ID: [kitchen.id, living.id]},
        blocking=True,
    )
    for area_id in (MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM):
        state = hass.states.get(_due_entity(area_id))
        assert state is not None
        assert state.state == STATE_OFF
        assert state.attributes["cleaning_score"] == 0.0
        assert state.attributes["last_cleaned"] is None
        assert hass.states.get(_due_entity(area_id)).state == STATE_OFF
    assert await kitchen.room_usage._store.async_load() is None
    assert await living.room_usage._store.async_load() is None

    await shutdown_integration(hass, entries)


async def test_persistence_and_clean_unload_reload(
    hass: HomeAssistant,
) -> None:
    """A reload restores state and retires the old engine's callbacks."""
    entry = _entry(MockAreaIds.KITCHEN, 10)
    await init_integration(hass, [entry])
    old_area = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
    old_engine = old_area.room_usage
    assert old_engine is not None

    await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_SCORE,
        {ATTR_AREA_ID: [old_area.id], ATTR_SCORE: 37.5},
        blocking=True,
    )
    assert old_engine.assessment["cumulative_presence_seconds"] == 225

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    new_area = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
    assert new_area is not old_area
    assert new_area.room_usage is not old_engine
    assert old_engine._remove_listener is None
    restored = hass.states.get(_due_entity(MockAreaIds.KITCHEN))
    assert restored is not None
    assert restored.state == STATE_OFF
    assert restored.attributes["cleaning_score"] == 37.5
    assert restored.attributes["cumulative_presence_seconds"] == 225
    assert hass.services.has_service(DOMAIN, SERVICE_MARK_CLEANED)

    await shutdown_integration(hass, [entry])
    # Actions are registered in async_setup and outlive the config entries.
    assert hass.services.has_service(DOMAIN, SERVICE_MARK_CLEANED)


async def test_set_score_validation(hass: HomeAssistant) -> None:
    """The service rejects scores outside the public 0..100 contract."""
    entry = _entry(MockAreaIds.KITCHEN, 100)
    await init_integration(hass, [entry])

    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_SCORE,
            {ATTR_AREA_ID: [MockAreaIds.KITCHEN], ATTR_SCORE: 101},
            blocking=True,
        )

    await shutdown_integration(hass, [entry])


async def test_cleaning_states_remaining_overdue_and_single_entity(
    hass: HomeAssistant,
) -> None:
    """Cleaning detail stays on the single due binary sensor with a capped score."""
    entry = _entry(MockAreaIds.KITCHEN, 100)
    await init_integration(hass, [entry])
    area = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
    engine = area.room_usage
    assert engine is not None

    expectations = (
        (0, "clean", 100, 0),
        (50, "used", 50, 0),
        (80, "soon_due", 20, 0),
        (100, "due", 0, 0),
        (130, "overdue", 0, 30),
    )
    for minutes, cleaning_state, remaining, overdue in expectations:
        engine._cumulative_presence_seconds = minutes * 60
        engine._publish(dt_util.utcnow())
        state = hass.states.get(_due_entity(MockAreaIds.KITCHEN))
        assert state is not None
        assert state.attributes["cleaning_state"] == cleaning_state
        assert state.attributes["remaining_minutes_to_due"] == remaining
        assert state.attributes["overdue_minutes"] == overdue
        assert state.attributes["cleaning_score"] <= 100
        assert state.state == (STATE_ON if minutes >= 100 else STATE_OFF)

    assert (
        hass.states.get(f"sensor.adaptive_areas_room_usage_{MockAreaIds.KITCHEN}")
        is None
    )
    await shutdown_integration(hass, [entry])


async def test_legacy_room_usage_registry_entity_is_cleaned_on_reload(
    hass: HomeAssistant,
) -> None:
    """An old score sensor is removed while the canonical due entity survives."""
    entry = _entry(MockAreaIds.KITCHEN, 100)
    await init_integration(hass, [entry])
    registry = async_get_entity_registry(hass)
    legacy = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "adaptive_areas_room_usage_sensor_kitchen_room_usage",
        suggested_object_id="adaptive_areas_room_usage_kitchen",
        config_entry=entry,
    )
    assert registry.async_get(legacy.entity_id) is not None

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(legacy.entity_id) is None
    assert hass.states.get(_due_entity(MockAreaIds.KITCHEN)) is not None
    await shutdown_integration(hass, [entry])


async def test_presence_sync_without_guessing_and_deadline(
    hass: HomeAssistant, freezer
) -> None:
    """Unknown presence stops the session without a guess; the deadline publishes once."""
    entry = _entry(MockAreaIds.KITCHEN, 2)
    await init_integration(hass, [entry])
    area = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
    engine = area.room_usage
    entity_id = _due_entity(MockAreaIds.KITCHEN)

    await engine.async_sync_presence_state(True)
    assert engine._occupied is True
    assert engine._remove_deadline is not None
    await engine.async_sync_presence_state(True)  # same state: no second timer

    freezer.tick(60)
    engine._publish(dt_util.utcnow())
    seconds = engine.assessment["cumulative_presence_seconds"]
    assert hass.states.get(entity_id).state == STATE_OFF

    await engine.async_sync_presence_state(None)  # sensor lost: keep what was counted
    assert engine._occupied is None
    assert engine._remove_deadline is None
    assert engine.assessment["cumulative_presence_seconds"] >= seconds

    await engine.async_sync_presence_state(False)
    assert engine._occupied is False
    await engine.async_sync_presence_state(None)  # was not occupied: nothing to commit

    # An occupied Area whose threshold is already reached publishes immediately.
    await engine.async_sync_presence_state(True)
    freezer.tick(130)
    engine._schedule_deadline()
    assert hass.states.get(entity_id).state == STATE_ON

    # The scheduled deadline callback publishes while the Area stays occupied.
    await engine.async_mark_cleaned()
    await engine.async_sync_presence_state(False)
    await engine.async_sync_presence_state(True)
    freezer.tick(130)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == STATE_ON
    await shutdown_integration(hass, [entry])


async def test_persisted_state_is_validated_when_loaded(hass: HomeAssistant) -> None:
    """Corrupt stored values fall back to zero; a valid timestamp is restored."""
    entry = _entry(MockAreaIds.KITCHEN, 10)
    await init_integration(hass, [entry])
    engine = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT].room_usage

    await engine._store.async_save(
        {
            "cumulative_presence_seconds": "garbage",
            "last_cleaned": "2026-01-02T03:04:05+00:00",
        }
    )
    await engine._async_load()
    assert engine._cumulative_presence_seconds == 0.0
    assert engine._last_cleaned is not None
    assert engine._last_cleaned.year == 2026

    await engine._store.async_save(
        {"cumulative_presence_seconds": -5, "last_cleaned": "x"}
    )
    await engine._async_load()
    assert engine._cumulative_presence_seconds == 0.0

    await engine._store.async_save(["not", "a", "dict"])
    before = engine._cumulative_presence_seconds
    await engine._async_load()
    assert engine._cumulative_presence_seconds == before
    await shutdown_integration(hass, [entry])
