"""Lifecycle and ordering risks around a Meta Area that learns its sources late.

`test_meta_energy_late_source.py` reproduces the defect itself (a re-added Area whose
first energy save is slow). The tests here protect what the fix touches: each valid
source counts exactly once, nothing is invented from a failed initialisation, and the
listeners of the fix end with their config entry.

Gates are `asyncio.Event`s: a test releases a save when the situation it wants is
reached, it does not wait for a time to pass.
"""

import asyncio
from typing import Any

from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
import pytest

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_delete_area,
    async_update_area,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from tests.test_area_lifecycle import _house, _record
from tests.test_global_entry_lifecycle import _reload
from tests.test_meta_energy_late_source import (
    FEATURES,
    META,
    _enable,
    _meter,
    _slow_first_save,
    _two_areas,
)


class Gate:
    """Hold the first energy save of chosen Areas until the test releases it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, fail: bool = False) -> None:
        """Patch the save; `fail` drops the data instead of writing it."""
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.fail = fail
        self.calls = 0
        original = Store.async_save

        async def save(store: Store, data: Any) -> None:
            if not str(store.key).startswith("energy_aggregate."):
                await original(store, data)
                return
            self.calls += 1
            self.entered.set()
            await self.release.wait()
            if not self.fail:
                await original(store, data)

        monkeypatch.setattr(Store, "async_save", save)


def _meta(hass: HomeAssistant):
    return next(area for area in iter_runtime_areas(hass) if area.id == "global")


def _listeners(hass: HomeAssistant) -> int:
    return len(_meta(hass)._source_listeners)


async def _readings(hass: HomeAssistant, *meters: str, value: float) -> None:
    for meter in meters:
        _meter(hass, meter, value)
    await hass.async_block_till_done()


def _total(hass: HomeAssistant) -> float:
    return float(hass.states.get(META).state)


async def _pending(hass: HomeAssistant, coro) -> asyncio.Task:
    """Start an action without waiting for it, as the platform setup is gated."""
    return hass.async_create_task(coro)


async def test_two_new_sources_at_once_each_count_once(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both re-added Areas are late; the total is the sum, neither twice."""
    _entry, area_a, _lamp = await _house(hass)
    area_c = await _two_areas(hass, area_a)
    third = ar.async_get(hass).async_create("Attic")
    assert (await async_create_area(hass, third.id, {}))[0]
    await _enable(hass, third.id, "sensor.meter_d")
    await _readings(hass, "sensor.meter_a", "sensor.meter_c", "sensor.meter_d", value=0)
    for area in (area_c, third.id):
        assert not await async_delete_area(hass, area)
    await hass.async_block_till_done()
    _slow_first_save(monkeypatch, 0.2)
    for area, meter in ((area_c, "sensor.meter_c"), (third.id, "sensor.meter_d")):
        assert (await async_create_area(hass, area, {}))[0]
        await _enable(hass, area, meter)
    await hass.async_block_till_done()
    await _readings(hass, "sensor.meter_a", "sensor.meter_c", "sensor.meter_d", value=4)
    assert _total(hass) == 12


async def test_a_new_lifecycle_replaces_the_source_without_double_counting(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Removing and adding Area C again twice never counts its meter more than once."""
    entry, area_a, _lamp = await _house(hass)
    area_c = await _two_areas(hass, area_a)
    ids = set()
    _slow_first_save(monkeypatch, 0.05)
    for _ in range(2):
        assert not await async_delete_area(hass, area_c)
        await hass.async_block_till_done()
        assert (await async_create_area(hass, area_c, {}))[0]
        await _enable(hass, area_c, "sensor.meter_c")
        ids.add(_record(entry, area_c)["id"])
    assert len(ids) == 2
    await _readings(hass, "sensor.meter_a", "sensor.meter_c", value=6)
    assert _total(hass) == 12


async def test_a_failed_first_save_makes_no_phantom_source_and_a_reload_recovers(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing is counted for a total that was never stored; a good retry counts once."""
    entry, area_a, _lamp = await _house(hass)
    area_c = await _two_areas(hass, area_a)
    assert not await async_delete_area(hass, area_c)
    await hass.async_block_till_done()
    gate = Gate(monkeypatch, fail=True)
    gate.release.set()
    assert (await async_create_area(hass, area_c, {}))[0]
    await _enable(hass, area_c, "sensor.meter_c")
    await _readings(hass, "sensor.meter_a", "sensor.meter_c", value=9)
    assert gate.calls
    assert _total(hass) == 9
    calls = gate.calls
    await _readings(hass, "sensor.meter_c", value=10)
    await hass.async_block_till_done()
    assert gate.calls == calls  # no retry loop
    assert _total(hass) == 9

    monkeypatch.undo()
    await _reload(hass, entry)
    await _readings(hass, "sensor.meter_a", "sensor.meter_c", value=11)
    # A counts 0 -> 11; C starts at its reading of 10 after the reload: +1, not 11.
    assert _total(hass) == 12


@pytest.mark.parametrize("action", ["delete", "disable"])
async def test_a_source_removed_while_it_initialises_is_not_kept(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """The Area goes (or loses its energy feature) while its first save is held."""
    _entry, area_a, _lamp = await _house(hass)
    area_c = await _two_areas(hass, area_a)
    assert not await async_delete_area(hass, area_c)
    await hass.async_block_till_done()
    gate = Gate(monkeypatch)
    task = await _pending(
        hass,
        async_create_area(hass, area_c, {"include_entities": ["sensor.meter_c"]}),
    )
    await asyncio.sleep(0)
    _meter(hass, "sensor.meter_c", 0)
    update = await _pending(
        hass,
        async_update_area(
            hass, area_c, {"include_entities": ["sensor.meter_c"], "features": FEATURES}
        ),
    )
    for _ in range(50):
        await asyncio.sleep(0)
        if gate.entered.is_set():
            break
    if action == "delete":
        removal = await _pending(hass, async_delete_area(hass, area_c))
    else:
        removal = await _pending(
            hass, async_update_area(hass, area_c, {"features": {}})
        )
    assert gate.entered.is_set()
    gate.release.set()
    await asyncio.gather(task, update, removal, return_exceptions=True)
    await hass.async_block_till_done()
    await _readings(hass, "sensor.meter_a", "sensor.meter_c", value=9)
    assert _total(hass) == 9


async def test_repeated_registry_events_and_loads_change_nothing(
    hass: HomeAssistant,
) -> None:
    """Discovery is idempotent: identical events and loads add no source and no write."""
    _entry, area_a, _lamp = await _house(hass)
    await _two_areas(hass, area_a)
    await _readings(hass, "sensor.meter_a", "sensor.meter_c", value=3)
    assert _total(hass) == 6
    meta = _meta(hass)
    registry = er.async_get(hass)
    entity = registry.async_get(
        "sensor.adaptive_areas_aggregates_hall_aggregate_energy"
    )
    saves: list[str] = []
    original = Store.async_save

    async def watch(store: Store, data: Any) -> None:
        saves.append(str(store.key))
        await original(store, data)

    Store.async_save = watch  # type: ignore[method-assign]
    try:
        for _ in range(5):
            hass.bus.async_fire(
                "entity_registry_updated",
                {"action": "update", "entity_id": entity.entity_id, "changes": {}},
            )
            await meta.load_entities()
            meta.async_refresh_sources()
        await hass.async_block_till_done()
    finally:
        Store.async_save = original  # type: ignore[method-assign]
    assert not saves
    assert _total(hass) == 6
    await _readings(hass, "sensor.meter_a", "sensor.meter_c", value=4)
    assert _total(hass) == 8


async def test_a_reload_while_a_source_initialises_ends_clean(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reload and Home Assistant stop with a held first save leave one source each."""
    entry, area_a, _lamp = await _house(hass)
    area_c = await _two_areas(hass, area_a)
    assert not await async_delete_area(hass, area_c)
    await hass.async_block_till_done()
    gate = Gate(monkeypatch)
    task = await _pending(
        hass,
        async_create_area(hass, area_c, {"include_entities": ["sensor.meter_c"]}),
    )
    for _ in range(100):
        await asyncio.sleep(0)
    gate.release.set()
    await asyncio.gather(task, return_exceptions=True)
    await hass.async_block_till_done()
    await _reload(hass, entry)
    await _reload(hass, entry)
    assert _listeners(hass) == 1
    await _readings(hass, "sensor.meter_a", "sensor.meter_c", value=2)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()


async def test_the_source_listener_ends_with_the_entry(hass: HomeAssistant) -> None:
    """Unload leaves no listener on the Meta Area and no call to a destroyed object."""
    entry, area_a, _lamp = await _house(hass)
    await _two_areas(hass, area_a)
    meta = _meta(hass)
    assert len(meta._source_listeners) == 1
    await _reload(hass, entry)
    assert len(meta._source_listeners) == 0
    assert _listeners(hass) == 1
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not meta._source_listeners
    await meta.load_entities()
    _meter(hass, "sensor.meter_a", 5)
    await hass.async_block_till_done()
