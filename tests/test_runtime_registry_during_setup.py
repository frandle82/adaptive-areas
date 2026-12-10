"""Registry changes while a setup is running (T12).

A real entity, device and Area registry change is made at named points of the setup
of an entry: before the first Area initialises (runtime already assigned), right
before the platform forward (listeners registered) and right after it. Each point is
run once with a setup that succeeds and once with a setup that fails afterwards.
Nothing is mocked except the injection wrapper itself.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.util import dt as dt_util

from tests.runtime_helpers import runtime_area
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import SIGNAL_AREAS_CHANGED
from custom_components.adaptive_areas.runtime_data import iter_runtime_areas
from tests.const import MockAreaIds
from tests.test_runtime_data_lifecycle import (
    _legacy,
    _listeners,
    _record_signals,
    _register,
)

POINTS = ("before_initialize", "before_forward", "after_forward")
KINDS = ("entity", "device", "area")


def _make_change(hass: HomeAssistant, kind: str, counter: list[int]):
    """Return a callable that makes one real registry change that concerns the kitchen."""
    other = MockConfigEntry(domain="t12_other")
    other.add_to_hass(hass)

    def change() -> None:
        counter[0] += 1
        n = counter[0]
        if kind == "entity":
            registry = er.async_get(hass)
            entry = registry.async_get_or_create(
                "sensor", "t12_other", f"probe_{n}", config_entry=other
            )
            registry.async_update_entity(entry.entity_id, area_id="kitchen")
        elif kind == "device":
            registry = dr.async_get(hass)
            device = registry.async_get_or_create(
                config_entry_id=other.entry_id, identifiers={("t12_other", f"d{n}")}
            )
            registry.async_update_device(device.id, area_id="kitchen")
        else:
            ar.async_get(hass).async_update("kitchen", name=f"Kitchen {n}")

    return change


def _inject(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    point: str,
    change,
    *,
    fail: bool,
) -> list[str]:
    """Run ``change`` once at ``point`` of the next setup, then optionally fail there."""
    log: list[str] = []

    def hit() -> None:
        log.append(point)
        change()
        if fail:
            raise RuntimeError("injected failure after the registry change")

    if point == "before_initialize":
        real_initialize = AdaptiveArea.initialize

        async def initialize(self, *args, **kwargs):
            if not log:
                hit()
            return await real_initialize(self, *args, **kwargs)

        monkeypatch.setattr(AdaptiveArea, "initialize", initialize)
    else:
        real_forward = hass.config_entries.async_forward_entry_setups

        async def forward(entry, platforms):
            if point == "before_forward" and not log:
                hit()
            await real_forward(entry, platforms)
            if point == "after_forward" and not log:
                hit()

        monkeypatch.setattr(hass.config_entries, "async_forward_entry_setups", forward)
    return log


async def _reloads_after_next_burst(
    hass: HomeAssistant, entry: MockConfigEntry, kind: str, change
) -> int:
    """Make one more registry change on a settled entry; return the scheduled reloads."""
    scheduled = MagicMock()
    real = hass.config_entries.async_schedule_reload
    hass.config_entries.async_schedule_reload = lambda entry_id: scheduled(entry_id)
    try:
        change()
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
        await hass.async_block_till_done()
    finally:
        hass.config_entries.async_schedule_reload = real
    assert all(call.args == (entry.entry_id,) for call in scheduled.call_args_list)
    return scheduled.call_count


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("point", POINTS)
async def test_registry_change_during_a_successful_setup(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, point: str, kind: str
) -> None:
    """One runtime, no leaked listener, and the next registry event reloads once."""
    entry = _legacy(MockAreaIds.KITCHEN)
    counter = [0]
    entry.add_to_hass(hass)
    _register(hass, MockAreaIds.KITCHEN)
    baseline = _listeners(hass)
    change = _make_change(hass, kind, counter)
    log = _inject(hass, monkeypatch, point, change, fail=False)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert log == [point] and entry.state is ConfigEntryState.LOADED

    assert [a.id for a in iter_runtime_areas(hass)] == ["kitchen"]
    assert runtime_area(hass, entry) is entry.runtime_data.areas["kitchen"]
    monkeypatch.undo()

    # A later event is handled exactly once, whatever happened during the setup.
    # Drain what the injected change may have scheduled first.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
    await hass.async_block_till_done()
    if entry.state is not ConfigEntryState.LOADED:
        pytest.fail(f"entry is {entry.state} after the burst of the injected change")
    assert await _reloads_after_next_burst(hass, entry, kind, change) == 1

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _listeners(hass) == baseline, "no listener outlives the entry"
    assert list(iter_runtime_areas(hass)) == []


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("point", POINTS)
async def test_registry_change_before_a_failing_setup_leaves_nothing_behind(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, point: str, kind: str
) -> None:
    """Rollback after the event: no runtime, listener or timer, and a retry works."""
    entry = _legacy(MockAreaIds.KITCHEN)
    counter = [0]
    entry.add_to_hass(hass)
    _register(hass, MockAreaIds.KITCHEN)
    baseline = _listeners(hass)
    seen = _record_signals(hass)
    change = _make_change(hass, kind, counter)
    log = _inject(hass, monkeypatch, point, change, fail=True)

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    monkeypatch.undo()

    assert log == [point]
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert not hasattr(entry, "runtime_data")
    assert list(iter_runtime_areas(hass)) == []
    assert _listeners(hass) == baseline
    assert seen and seen[-1] == []

    # The rolled-back setup left no debounce timer: nothing reloads a dead entry.
    scheduled: list[str] = []
    real = hass.config_entries.async_schedule_reload
    hass.config_entries.async_schedule_reload = scheduled.append
    try:
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=10))
        await hass.async_block_till_done()
    finally:
        hass.config_entries.async_schedule_reload = real
    assert scheduled == []

    # A retry succeeds with one Area, and the next event is handled once.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert [a.id for a in iter_runtime_areas(hass)] == ["kitchen"]
    assert await _reloads_after_next_burst(hass, entry, kind, change) == 1
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _listeners(hass) == baseline


async def test_the_change_signal_never_lists_a_rolled_back_area(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Meta aggregation reads the signal: it must not see the failed Area."""
    entry = _legacy(MockAreaIds.KITCHEN)
    entry.add_to_hass(hass)
    _register(hass, MockAreaIds.KITCHEN)
    seen: list[list[str]] = []
    from homeassistant.helpers.dispatcher import async_dispatcher_connect

    async_dispatcher_connect(
        hass,
        SIGNAL_AREAS_CHANGED,
        lambda: seen.append([a.id for a in iter_runtime_areas(hass)]),
    )
    _inject(
        hass,
        monkeypatch,
        "after_forward",
        _make_change(hass, "entity", [0]),
        fail=True,
    )
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert seen and all(ids == [] for ids in seen)


def _registry_snapshot(hass: HomeAssistant) -> dict:
    """Return the registry content that a failed setup must not change."""
    return {
        "areas": sorted((a.id, a.name) for a in ar.async_get(hass).async_list_areas()),
        "devices": sorted(
            (d.id, d.area_id, tuple(sorted(d.identifiers)))
            for d in dr.async_get(hass).devices
        ),
        "entities": sorted(
            (e.entity_id, e.area_id, e.unique_id)
            for e in er.async_get(hass).entities.values()
        ),
    }


async def test_assign_area_slugs_changes_no_persistent_state_before_a_failed_setup(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The slug assignment runs before the runtime exists; it only sets Area objects.

    The three registries are unchanged. (The stored entry data may be normalised by the
    existing migration step at the start of setup; that is unrelated to the runtime.)
    """
    entry = _legacy(MockAreaIds.KITCHEN)
    entry.add_to_hass(hass)
    _register(hass, MockAreaIds.KITCHEN)
    before = _registry_snapshot(hass)
    _inject(hass, monkeypatch, "before_initialize", lambda: None, fail=True)

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _registry_snapshot(hass) == before
    assert not hasattr(entry, "runtime_data")


async def test_a_partial_platform_forward_is_rolled_back_and_keeps_the_original_error(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Forward the first platform only, fail, and let the cleanup fail as well."""
    entry = _legacy(MockAreaIds.KITCHEN)
    entry.add_to_hass(hass)
    _register(hass, MockAreaIds.KITCHEN)
    baseline = _listeners(hass)
    unloaded: list[list[str]] = []
    real_forward = hass.config_entries.async_forward_entry_setups
    real_unload = hass.config_entries.async_unload_platforms

    async def partial_forward(config_entry, platforms):
        assert len(platforms) > 1
        await real_forward(config_entry, platforms[:1])
        raise RuntimeError("original setup error")

    async def failing_unload(config_entry, platforms):
        unloaded.append(list(platforms))
        await real_unload(config_entry, platforms)
        raise OSError("secondary cleanup error")

    monkeypatch.setattr(
        hass.config_entries, "async_forward_entry_setups", partial_forward
    )
    monkeypatch.setattr(hass.config_entries, "async_unload_platforms", failing_unload)

    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    monkeypatch.undo()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert "original setup error" in caplog.text
    assert len(unloaded) == 1, "platforms are unloaded once, never twice"
    assert not hasattr(entry, "runtime_data")
    assert list(iter_runtime_areas(hass)) == []
    assert _listeners(hass) == baseline
    assert not [
        state
        for state in hass.states.async_all()
        if state.attributes.get("restored") is not True
        and state.entity_id.split(".")[1].startswith("adaptive_areas")
    ]
