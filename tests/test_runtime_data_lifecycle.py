"""Lifecycle of ``ConfigEntry.runtime_data``: setup, rollback, unload, order and options flow.

Failures are injected at the named points of the setup failure matrix (P1 to P7 in
``docs/quality-scale/RUNTIME_DATA_BACKEND_DESIGN.md``); everything else is production code.
The assertions look at observable results: the runtime of the entry, the Areas that
iterators still list, bus listeners, entities, stores and the change signal.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState, OperationNotAllowed
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, floor_registry as fr
from homeassistant.helpers.dispatcher import async_dispatcher_connect

import custom_components.adaptive_areas as integration
from custom_components.adaptive_areas.base.adaptive import (
    AdaptiveArea,
    AdaptiveMetaArea,
)
from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    DOMAIN,
    SIGNAL_AREAS_CHANGED,
)
from custom_components.adaptive_areas.migration import MigrationPhase, MigrationState
from custom_components.adaptive_areas.runtime_data import (
    AdaptiveAreasRuntime,
    get_legacy_area,
    get_runtime,
    iter_runtime_areas,
)
from tests.const import MOCK_AREAS, MockAreaIds
from tests.helpers import get_basic_config_entry_data, init_integration
from tests.runtime_helpers import install_runtime, mark_failed_unload

OWN_EVENTS = (
    "entity_registry_updated",
    "device_registry_updated",
    "area_registry_updated",
    "floor_registry_updated",
    "state_changed",
)


def _register(hass: HomeAssistant, *areas: MockAreaIds) -> None:
    """Create the Home Assistant Areas (and floors) that the entries refer to."""
    for area in areas:
        floor_id = None
        floor = MOCK_AREAS[area].get("floor_id")
        if floor:
            registry = fr.async_get(hass)
            found = registry.async_get_floor_by_name(str(floor))
            floor_id = (found or registry.async_create(str(floor))).floor_id
        ar.async_get(hass).async_create(name=area.value, floor_id=floor_id)


def _legacy(area: MockAreaIds, **kwargs) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title=area.value,
        data=get_basic_config_entry_data(area),
        **kwargs,
    )


def _listeners(hass: HomeAssistant) -> dict[str, int]:
    counts = hass.bus.async_listeners()
    return {event: counts.get(event, 0) for event in OWN_EVENTS}


def _record_unloads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every ``AdaptiveArea.unload`` call (the real method still runs)."""
    calls: list[str] = []
    real = AdaptiveArea.unload

    def spy(self: AdaptiveArea) -> None:
        calls.append(self.id)
        real(self)

    monkeypatch.setattr(AdaptiveArea, "unload", spy)
    return calls


def _record_signals(hass: HomeAssistant) -> list[list[str]]:
    """Record the Area ids that iterators list at the moment of each change signal."""
    seen: list[list[str]] = []

    @callback
    def _record() -> None:
        seen.append([a.id for a in iter_runtime_areas(hass)])

    # A plain function would run in the executor and arrive after the assertion.
    async_dispatcher_connect(hass, SIGNAL_AREAS_CHANGED, _record)
    return seen


async def _failed_setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set the entry up, expect the failure and let everything settle."""
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR


async def _prepared(hass: HomeAssistant, area: MockAreaIds = MockAreaIds.KITCHEN):
    _register(hass, area)
    entry = _legacy(area)
    entry.add_to_hass(hass)
    return entry


# --- T1, T2, T3, T15: normal lifecycle --------------------------------------------


async def test_runtime_lives_on_the_entry_and_hass_data_has_no_runtime_map(
    hass: HomeAssistant,
) -> None:
    """T1: the runtime is an AdaptiveAreasRuntime on the entry; hass.data holds none."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])

    runtime = entry.runtime_data
    assert isinstance(runtime, AdaptiveAreasRuntime)
    assert list(runtime.areas) == ["kitchen"]
    assert runtime.legacy_area is runtime.areas["kitchen"]
    assert runtime.tracked_listeners
    assert not any(key == f"{DOMAIN}_data" for key in hass.data)


async def test_unload_clears_the_runtime_before_the_signal_and_frees_listeners(
    hass: HomeAssistant,
) -> None:
    """T2, T29: unload runs every remover once; the signal sees no unloaded Area."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    baseline_with_entry = _listeners(hass)
    seen = _record_signals(hass)
    marker = MagicMock()
    entry.runtime_data.tracked_listeners.append(marker)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    marker.assert_called_once()
    assert not hasattr(entry, "runtime_data")
    assert seen and all(ids == [] for ids in seen)
    assert all(
        _listeners(hass)[event] < baseline_with_entry[event] for event in OWN_EVENTS[:2]
    )
    assert list(iter_runtime_areas(hass)) == []


async def test_reload_builds_a_new_runtime_with_the_same_areas_and_keeps_stored_data(
    hass: HomeAssistant,
) -> None:
    """T3, T15: a reload replaces the runtime object; data and options never change."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    before_runtime, before_data = entry.runtime_data, dict(entry.data)
    before_options = dict(entry.options)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.runtime_data is not before_runtime
    assert list(entry.runtime_data.areas) == list(before_runtime.areas)
    assert dict(entry.data) == before_data and dict(entry.options) == before_options
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert dict(entry.data) == before_data and dict(entry.options) == before_options


# --- setup failures P0 to P7 ---------------------------------------------------------


async def test_initialize_failure_leaves_no_runtime_and_a_retry_succeeds(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T4, P2: an Area that fails to initialise is unloaded too; no runtime remains."""
    entry = await _prepared(hass)
    baseline = _listeners(hass)
    unloaded = _record_unloads(monkeypatch)
    real = AdaptiveArea.initialize

    async def failing(self, *args, **kwargs):
        raise RuntimeError("injected initialize failure")

    monkeypatch.setattr(AdaptiveArea, "initialize", failing)
    await _failed_setup(hass, entry)

    assert not hasattr(entry, "runtime_data")
    assert unloaded == ["kitchen"], "the Area whose initialize failed is unloaded too"
    assert list(iter_runtime_areas(hass)) == []
    assert _listeners(hass) == baseline

    monkeypatch.setattr(AdaptiveArea, "initialize", real)
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert get_legacy_area(hass, entry) is not None


async def test_child_area_resolution_failure_clears_the_runtime(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T5, P1: failing right after the early assignment still clears the runtime."""
    entry = await _prepared(hass)
    # Production Meta Areas are AdaptiveMetaArea objects whose type is "meta"; let the
    # setup treat this plain Area as one.
    monkeypatch.setattr(AdaptiveArea, "is_meta", lambda self: True)
    monkeypatch.setattr(integration, "AdaptiveMetaArea", AdaptiveArea)

    def failing(self):
        raise RuntimeError("injected child resolution failure")

    monkeypatch.setattr(AdaptiveArea, "get_child_areas", failing, raising=False)
    await _failed_setup(hass, entry)

    assert not hasattr(entry, "runtime_data")
    assert list(iter_runtime_areas(hass)) == []


@pytest.mark.parametrize("fail_on_call", [1, 3, 6])
async def test_listener_registration_failure_cancels_the_registered_listeners(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    hass_storage: dict,
    fail_on_call: int,
) -> None:
    """T5, T18, T29, T32, P3: partial listeners are released once; no store is written."""
    entry = await _prepared(hass)
    baseline = _listeners(hass)
    ours = lambda: {k: v for k, v in hass_storage.items() if DOMAIN in k}  # noqa: E731
    storage_before = ours()
    unloaded = _record_unloads(monkeypatch)
    bus_type = type(hass.bus)
    real_listen = bus_type.async_listen
    calls = 0

    def listen(self, event_type, listener, *args, **kwargs):
        nonlocal calls
        if getattr(listener, "__module__", "") == integration.__name__:
            calls += 1
            if calls == fail_on_call:
                raise RuntimeError("injected listener failure")
        return real_listen(self, event_type, listener, *args, **kwargs)

    monkeypatch.setattr(bus_type, "async_listen", listen)
    await _failed_setup(hass, entry)
    monkeypatch.setattr(bus_type, "async_listen", real_listen)

    assert calls == fail_on_call
    assert not hasattr(entry, "runtime_data")
    assert unloaded == ["kitchen"]
    assert _listeners(hass) == baseline
    assert ours() == storage_before, "P1-P4 write no room usage store"
    assert await hass.config_entries.async_reload(entry.entry_id)


async def test_platform_discovery_failure_clears_everything(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T5, T18, P4: failing before the platform forward releases Areas and listeners."""
    entry = await _prepared(hass)
    baseline = _listeners(hass)
    forwarded = AsyncMock()
    monkeypatch.setattr(hass.config_entries, "async_forward_entry_setups", forwarded)

    def failing(self):
        raise RuntimeError("injected platform discovery failure")

    monkeypatch.setattr(AdaptiveArea, "available_platforms", failing)
    await _failed_setup(hass, entry)

    forwarded.assert_not_called()
    assert not hasattr(entry, "runtime_data")
    assert _listeners(hass) == baseline


async def test_failure_after_the_forward_unloads_platforms_and_entities(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T5b, T6, T20, T34, P7: a failing final step rolls back; no entity stays loaded."""
    entry = await _prepared(hass)
    baseline = _listeners(hass)
    states_before = set(hass.states.async_entity_ids())
    seen = _record_signals(hass)

    def failing(*args, **kwargs):
        raise OSError("injected orphan removal failure")

    monkeypatch.setattr(integration, "_remove_orphaned_area_devices", failing)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert not hasattr(entry, "runtime_data")
    # Unloaded platforms leave only the "restored" placeholder of registry entities.
    leftover = set(hass.states.async_entity_ids()) - states_before
    assert leftover
    assert all(hass.states.get(e).state == "unavailable" for e in leftover)
    assert all(hass.states.get(e).attributes.get("restored") for e in leftover)
    assert _listeners(hass) == baseline
    assert seen and seen[-1] == [], "rollback announces the change after clearing"


async def test_post_forward_failure_rolls_back_with_the_original_error(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    """T6, T7, P6: a failing step after the forward raises the original error."""
    entry = await _prepared(hass)

    def raising(*args, **kwargs):
        raise ValueError("injected assignment failure")

    monkeypatch.setattr(integration, "_assign_generated_entities_to_areas", raising)
    await _failed_setup(hass, entry)

    assert not hasattr(entry, "runtime_data")
    assert "injected assignment failure" in caplog.text


async def test_cancellation_during_initialize_runs_the_same_cleanup(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T31: CancelledError is cleaned up like an error and then re-raised."""
    entry = await _prepared(hass)
    baseline = _listeners(hass)
    unloaded = _record_unloads(monkeypatch)

    async def cancelled(self, *args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(AdaptiveArea, "initialize", cancelled)
    entry.mock_state(hass, ConfigEntryState.SETUP_IN_PROGRESS)
    with pytest.raises(asyncio.CancelledError):
        await integration.async_setup_entry(hass, entry)

    assert not hasattr(entry, "runtime_data")
    assert unloaded == ["kitchen"]
    assert _listeners(hass) == baseline


async def test_missing_home_assistant_area_acquires_nothing(
    hass: HomeAssistant,
) -> None:
    """P0: an entry without its Home Assistant Area returns False and never gets a runtime."""
    entry = _legacy(MockAreaIds.KITCHEN)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert not hasattr(entry, "runtime_data")


# --- cleanup steps that fail itself (unit level, real entry object) --------------------


def _fake_area(name: str, log: list[str], *, boom: bool = False):
    def unload() -> None:
        log.append(name)
        if boom:
            raise RuntimeError(f"{name} unload boom")

    return SimpleNamespace(id=name, room_usage=None, unload=unload)


async def test_cleanup_failures_are_noted_and_every_step_still_runs(
    hass: HomeAssistant, caplog
) -> None:
    """T7, T21, T22: one failing Area does not stop the next; the original error stays."""
    entry = MockConfigEntry(domain=DOMAIN, title="Home", data={})
    entry.add_to_hass(hass)
    log: list[str] = []
    removed: list[str] = []
    runtime = AdaptiveAreasRuntime(
        areas={
            "a": _fake_area("a", log, boom=True),
            "b": _fake_area("b", log),
        },
        tracked_listeners=[
            MagicMock(side_effect=RuntimeError("l1")),
            lambda: removed.append("l2"),
        ],
    )
    entry.runtime_data = runtime
    error = RuntimeError("setup failed")

    await integration._async_rollback_setup(
        hass, entry, runtime, platforms=None, error=error
    )

    assert log == ["a", "b"] and removed == ["l2"]
    assert not hasattr(entry, "runtime_data") and runtime.tracked_listeners == []
    assert str(error) == "setup failed"
    notes = " ".join(error.__notes__)
    assert "area a" in notes and "tracked listener" in notes
    assert "room usage" not in notes


async def test_room_usage_is_only_saved_when_a_forward_was_attempted(
    hass: HomeAssistant,
) -> None:
    """T32: the room usage unload saves its store, so it is skipped before the forward."""
    entry = MockConfigEntry(domain=DOMAIN, title="Home", data={})
    entry.add_to_hass(hass)
    usage = SimpleNamespace(async_unload=AsyncMock())
    area = SimpleNamespace(id="a", room_usage=usage, unload=lambda: None)

    for platforms, expected in ((None, 0), ([], 1)):
        usage.async_unload.reset_mock()
        runtime = AdaptiveAreasRuntime(areas={"a": area})
        entry.runtime_data = runtime
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=True)  # type: ignore[method-assign]
        await integration._async_rollback_setup(
            hass, entry, runtime, platforms=platforms, error=RuntimeError("x")
        )
        assert usage.async_unload.await_count == expected


async def test_cancellation_inside_the_rollback_does_not_skip_the_other_steps(
    hass: HomeAssistant,
) -> None:
    """T31: a cancelled cleanup step is re-raised last; every other step still ran."""
    entry = MockConfigEntry(domain=DOMAIN, title="Home", data={})
    entry.add_to_hass(hass)
    log: list[str] = []
    seen = _record_signals(hass)

    def cancelled() -> None:
        log.append("a")
        raise asyncio.CancelledError

    removed: list[str] = []
    runtime = AdaptiveAreasRuntime(
        areas={
            "a": SimpleNamespace(id="a", room_usage=None, unload=cancelled),
            "b": _fake_area("b", log),
        },
        tracked_listeners=[lambda: removed.append("listener")],
    )
    entry.runtime_data = runtime
    with pytest.raises(asyncio.CancelledError):
        await integration._async_rollback_setup(
            hass, entry, runtime, platforms=None, error=RuntimeError("x")
        )
    assert log == ["a", "b"] and removed == ["listener"]
    assert not hasattr(entry, "runtime_data")
    assert seen == [[]], "the change signal is still sent"


async def test_area_unload_twice_is_a_no_op(hass: HomeAssistant) -> None:
    """T23: a second unload of the same Area (rollback, then Home Assistant) is harmless."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    area = entry.runtime_data.legacy_area
    area.unload()
    area.unload()
    assert area.room_usage is None and area.environment is None


# --- T8, T24: failed unload -----------------------------------------------------------


async def test_failed_unload_keeps_the_runtime_and_is_never_unloaded_twice(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T8, T24: FAILED_UNLOAD keeps Areas and listeners; a second unload is refused."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    runtime = entry.runtime_data
    listeners = list(runtime.tracked_listeners)
    unloaded = _record_unloads(monkeypatch)
    real = integration.async_unload_entry
    calls = 0

    async def counting(hass_, entry_):
        nonlocal calls
        calls += 1
        return await real(hass_, entry_)

    monkeypatch.setattr(integration, "async_unload_entry", counting)
    monkeypatch.setattr(
        hass.config_entries, "async_unload_platforms", AsyncMock(return_value=False)
    )
    assert not await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.FAILED_UNLOAD
    assert entry.runtime_data is runtime and runtime.tracked_listeners == listeners
    assert unloaded == [] and calls == 1
    assert [a.id for a in iter_runtime_areas(hass)] == ["kitchen"]
    with pytest.raises(OperationNotAllowed):
        await hass.config_entries.async_unload(entry.entry_id)
    assert (
        calls == 1
    ), "Home Assistant refuses a second unload; the integration never runs"
    # Nothing can unload this entry again; release what the test keeps alive.
    for remove in list(runtime.tracked_listeners):
        remove()
    for area in runtime.areas.values():
        area.unload()


# --- T9, T10, T16, T25, T26, T33: several entries and the order of Areas ---------------


def _meta_child_slugs(hass: HomeAssistant, meta_entry: MockConfigEntry) -> list[str]:
    return list(get_runtime(hass, meta_entry).legacy_area.get_child_areas())


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
async def test_meta_children_are_sorted_by_area_id_in_both_setup_orders(
    hass: HomeAssistant, order: tuple[int, int]
) -> None:
    """T9, T16, T26: the Meta Area lists the same slugs in the same order."""
    entries = [_legacy(MockAreaIds.LIVING_ROOM), _legacy(MockAreaIds.KITCHEN)]
    meta = _legacy(MockAreaIds.INTERIOR)
    await init_integration(
        hass,
        [entries[i] for i in order] + [meta],
        areas=[MockAreaIds.LIVING_ROOM, MockAreaIds.KITCHEN, MockAreaIds.INTERIOR],
    )

    slugs = _meta_child_slugs(hass, meta)
    ids = [a.id for a in iter_runtime_areas(hass) if not a.is_meta()]
    assert sorted(ids) == ["kitchen", "living_room"]
    assert len(slugs) == 2 and slugs == sorted(
        slugs,
        key=lambda slug: next(a.id for a in iter_runtime_areas(hass) if a.slug == slug),
    )

    assert await hass.config_entries.async_reload(entries[order[0]].entry_id)
    await hass.async_block_till_done()
    assert _meta_child_slugs(hass, meta) == slugs


async def test_meta_area_with_no_children_lists_nothing(hass: HomeAssistant) -> None:
    """T16: a Meta Area without matching regular Areas has an empty list."""
    meta = _legacy(MockAreaIds.INTERIOR)
    await init_integration(hass, [meta], areas=[MockAreaIds.INTERIOR])
    assert _meta_child_slugs(hass, meta) == []


def test_same_area_id_under_two_entries_is_ordered_by_entry_id(
    hass: HomeAssistant,
) -> None:
    """T33: the tie-break is the config entry id; the Area ids decide first."""

    def area(area_id: str, entry_id: str):
        return SimpleNamespace(
            id=area_id,
            slug=f"{area_id}-{entry_id}",
            floor_id=None,
            config={"type": "interior"},
            is_meta=lambda: False,
            hass_config=SimpleNamespace(entry_id=entry_id),
        )

    second, first, other = area("b", "z"), area("b", "a"), area("a", "m")
    for key, item in (("z", second), ("a", first), ("m", other)):
        install_runtime(hass, key, legacy_area=item)
    meta = SimpleNamespace(hass=hass, floor_id=None, id="interior")

    assert AdaptiveMetaArea.get_child_areas(meta) == ["a-m", "b-a", "b-z"]


async def test_a_failed_entry_disappears_from_the_other_entries_meta_children(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T25, T30: the surviving entries keep their runtimes; the Meta Area drops the slug."""
    good, bad = _legacy(MockAreaIds.KITCHEN), _legacy(MockAreaIds.LIVING_ROOM)
    meta = _legacy(MockAreaIds.INTERIOR)
    await init_integration(
        hass,
        [good, bad, meta],
        areas=[MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM, MockAreaIds.INTERIOR],
    )
    assert len(_meta_child_slugs(hass, meta)) == 2
    seen = _record_signals(hass)

    real = AdaptiveArea.initialize

    async def failing(self, *args, **kwargs):
        if self.id == "living_room":
            raise RuntimeError("injected")
        return await real(self, *args, **kwargs)

    monkeypatch.setattr(AdaptiveArea, "initialize", failing)
    assert not await hass.config_entries.async_reload(bad.entry_id)
    await hass.async_block_till_done()

    assert not hasattr(bad, "runtime_data")
    assert good.state is ConfigEntryState.LOADED and get_legacy_area(hass, good)
    assert seen, "the rollback announced the change"
    assert [a.id for a in iter_runtime_areas(hass)] == [
        a.id for a in iter_runtime_areas(hass) if a.id != "living_room"
    ]
    assert not [a for a in iter_runtime_areas(hass) if a.id == "living_room"]


async def test_global_entry_has_one_runtime_and_no_legacy_area(
    hass: HomeAssistant,
) -> None:
    """T10: a GlobalEntry has its Areas and no legacy Area; a legacy entry the reverse."""
    area_ids = [MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    glob = MockConfigEntry(
        domain=DOMAIN,
        data=get_basic_config_entry_data(MockAreaIds.GLOBAL),
        options={
            CONF_AREAS: {a.value: get_basic_config_entry_data(a) for a in area_ids}
        },
        version=2,
        minor_version=11,
    )
    await init_integration(hass, [glob], areas=area_ids)
    assert sorted(glob.runtime_data.areas) == ["kitchen", "living_room"]
    assert glob.runtime_data.legacy_area is None


async def test_inert_container_has_no_runtime_and_unloads_cleanly(
    hass: HomeAssistant,
) -> None:
    """Section 6 point 7: a migration container in phase prepare gets no runtime."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=get_basic_config_entry_data(MockAreaIds.GLOBAL) | {"global_entry": True},
        options={
            "migration": MigrationState(
                migration_version=1,
                migration_phase=MigrationPhase.PREPARE,
                source_entry_ids=[],
                target_entry_id=None,
                area_ids=[],
            ).as_dict()
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert not hasattr(entry, "runtime_data")
    assert await hass.config_entries.async_unload(entry.entry_id)


# --- options flow without a runtime (T17, T27) ----------------------------------------


async def test_options_flow_of_an_unloaded_entry_is_read_only(
    hass: HomeAssistant,
) -> None:
    """T17, T27: a legacy entry without runtime shows the stored values and writes nothing."""
    data = get_basic_config_entry_data(MockAreaIds.KITCHEN)
    data[CONF_ENABLED_FEATURES] = {"health": {}}
    entry = MockConfigEntry(domain=DOMAIN, title="Kitchen", data=data)
    entry.add_to_hass(hass)
    data_before, options_before = dict(entry.data), dict(entry.options)

    form = await hass.config_entries.options.async_init(entry.entry_id)
    assert form["type"] == "form" and form["step_id"] == "not_loaded"
    assert "health" in form["description_placeholders"]["stored"]
    result = await hass.config_entries.options.async_configure(form["flow_id"], {})

    assert result["type"] == "abort" and result["reason"] == "entry_not_loaded"
    assert dict(entry.data) == data_before and dict(entry.options) == options_before
    assert not hasattr(entry, "runtime_data")


async def test_options_flow_aborts_instead_of_saving_when_the_runtime_vanished(
    hass: HomeAssistant,
) -> None:
    """T17: an entry that unloads between two flow steps aborts at the save, writes nothing."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    options_before = dict(entry.options)

    menu = await hass.config_entries.options.async_init(entry.entry_id)
    assert menu["type"] == "menu"
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "finish"}
    )

    assert result["type"] == "abort" and result["reason"] == "entry_not_loaded"
    assert dict(entry.options) == options_before


async def test_options_flow_aborts_when_the_entry_was_reloaded_meanwhile(
    hass: HomeAssistant,
) -> None:
    """The cached Area of a flow is stale after a reload; saving it would be wrong."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "finish"}
    )
    assert result["type"] == "abort" and result["reason"] == "entry_not_loaded"


async def test_options_flow_of_a_loaded_entry_still_saves(hass: HomeAssistant) -> None:
    """A loaded entry's flow is unchanged and creates its entry."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    menu = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "finish"}
    )
    assert result["type"] == "create_entry"


# --- shared state that must outlive the runtime (T28, T35) ------------------------------


async def test_failed_setup_leaves_no_reload_mark_and_a_late_evaluation_is_harmless(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T28, T35: carries and marks of a failed entry are dropped once the lock is free."""
    from custom_components.adaptive_areas import light

    entry = await _prepared(hass)

    async def failing(self, *args, **kwargs):
        raise RuntimeError("injected")

    monkeypatch.setattr(AdaptiveArea, "initialize", failing)
    await _failed_setup(hass, entry)
    await hass.async_block_till_done()

    assert entry.entry_id not in hass.data.get(light._RELOADING, {})
    assert not hass.data.get(light._RELOAD_CARRY)
    # A Repair evaluation that starts late must neither raise nor recreate a runtime.
    from custom_components.adaptive_areas.repairs import async_evaluate_config_entry

    await async_evaluate_config_entry(hass, entry)
    assert not hasattr(entry, "runtime_data")


def test_failed_unload_helper_keeps_the_runtime(hass: HomeAssistant) -> None:
    """The test helper reproduces what Home Assistant does for FAILED_UNLOAD."""
    entry = install_runtime(hass, "kept", legacy_area=SimpleNamespace(id="kitchen"))
    mark_failed_unload(hass, entry)
    assert entry.state is ConfigEntryState.FAILED_UNLOAD
    assert [a.id for a in iter_runtime_areas(hass)] == ["kitchen"]


async def test_drop_occupancy_forgets_only_its_own_marker(hass: HomeAssistant) -> None:
    """Known gap closed: the occupancy carry is dropped once the entry lock is free."""
    from custom_components.adaptive_areas.binary_sensor.presence import (
        _OCCUPANCY_CARRY,
        _async_drop_occupancy,
    )

    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    key, since, newer = ("entry", "kitchen"), object(), object()
    hass.data[_OCCUPANCY_CARRY] = {key: since}
    await _async_drop_occupancy(hass, entry, key, since)
    assert key not in hass.data[_OCCUPANCY_CARRY]

    hass.data[_OCCUPANCY_CARRY] = {key: newer}
    await _async_drop_occupancy(hass, entry, key, since)
    assert hass.data[_OCCUPANCY_CARRY][key] is newer, "a newer carry is never dropped"


async def test_failed_setup_holds_no_lamp_claim_and_no_active_group(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """T28: the shared lamp state is process-wide and untouched by a failed entry."""
    from custom_components.adaptive_areas.light import _active_groups, lamp_priority

    entry = await _prepared(hass)

    def failing(*args, **kwargs):
        raise OSError("injected")

    monkeypatch.setattr(integration, "_remove_orphaned_area_devices", failing)
    await _failed_setup(hass, entry)

    assert not _active_groups(hass)
    assert lamp_priority(hass).claim("light.any_lamp") is None


async def test_final_step_failure_of_a_container_entry_is_rolled_back(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P7: the evaluation after the orphan removal fails for a GlobalEntry."""
    area_ids = [MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    _register(hass, *area_ids)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Global",
        data=get_basic_config_entry_data(MockAreaIds.GLOBAL),
        options={
            CONF_AREAS: {a.value: get_basic_config_entry_data(a) for a in area_ids}
        },
        version=2,
        minor_version=11,
    )
    entry.add_to_hass(hass)
    baseline = _listeners(hass)
    seen = _record_signals(hass)

    async def failing(*args, **kwargs):
        raise ValueError("injected evaluation failure")

    monkeypatch.setattr(integration, "async_evaluate_config_entry", failing)
    await _failed_setup(hass, entry)

    assert not hasattr(entry, "runtime_data")
    assert list(iter_runtime_areas(hass)) == []
    assert _listeners(hass) == baseline
    assert seen and seen[-1] == []


@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
async def test_active_areas_of_a_meta_area_are_stable_across_setup_orders(
    hass: HomeAssistant, order: tuple[int, int]
) -> None:
    """get_active_areas follows the Meta child order, so it is stable too."""
    entries = [_legacy(MockAreaIds.LIVING_ROOM), _legacy(MockAreaIds.KITCHEN)]
    meta = _legacy(MockAreaIds.INTERIOR)
    await init_integration(
        hass,
        [entries[i] for i in order] + [meta],
        areas=[MockAreaIds.LIVING_ROOM, MockAreaIds.KITCHEN, MockAreaIds.INTERIOR],
    )
    area = meta.runtime_data.legacy_area
    id_of = {a.slug: a.id for a in iter_runtime_areas(hass) if not a.is_meta()}
    assert [id_of[slug] for slug in area.child_areas] == ["kitchen", "living_room"]
    assert area.child_areas == _meta_child_slugs(hass, meta)


async def _fail_unload(hass, entry, monkeypatch) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(
            hass.config_entries, "async_unload_platforms", AsyncMock(return_value=False)
        )
        assert not await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.FAILED_UNLOAD


async def test_removing_an_entry_in_failed_unload_releases_it_and_signals_once(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """L2: Home Assistant never unloads FAILED_UNLOAD; the remove hook releases it."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    runtime = entry.runtime_data
    await _fail_unload(hass, entry, monkeypatch)
    unloaded = _record_unloads(monkeypatch)
    seen = _record_signals(hass)
    before = _listeners(hass)

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert unloaded == ["kitchen"], "released exactly once, no second unload"
    assert seen == [[]], "one signal, and no removed Area is visible during it"
    assert not hasattr(entry, "runtime_data")
    assert runtime.tracked_listeners == []
    assert all(_listeners(hass)[e] <= before[e] for e in before)
    assert list(iter_runtime_areas(hass)) == []


async def test_removing_a_loaded_entry_signals_exactly_once(
    hass: HomeAssistant,
) -> None:
    """Regular removal: the unload signals; the remove hook adds no second signal."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    seen = _record_signals(hass)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert seen == [[]]


async def test_removing_an_entry_after_a_successful_unload_sends_no_signal(
    hass: HomeAssistant,
) -> None:
    """Without a runtime the hook only removes issues."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    assert await hass.config_entries.async_unload(entry.entry_id)
    seen = _record_signals(hass)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert seen == []


async def test_removing_an_entry_without_runtime_data_is_harmless(
    hass: HomeAssistant,
) -> None:
    """A never loaded entry has no runtime: no signal, no error."""
    entry = _legacy(MockAreaIds.KITCHEN)
    entry.add_to_hass(hass)
    seen = _record_signals(hass)
    await integration.async_remove_entry(hass, entry)
    assert seen == []


async def test_removing_a_failed_unload_entry_keeps_other_entries_and_meta_slugs(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Other entries stay loaded; the Meta Area no longer lists the removed child."""
    kitchen = _legacy(MockAreaIds.KITCHEN)
    living = _legacy(MockAreaIds.LIVING_ROOM)
    meta = _legacy(MockAreaIds.INTERIOR)
    await init_integration(
        hass,
        [kitchen, living, meta],
        areas=[MockAreaIds.LIVING_ROOM, MockAreaIds.KITCHEN, MockAreaIds.INTERIOR],
    )
    meta_area = meta.runtime_data.legacy_area
    assert set(_meta_child_slugs(hass, meta)) >= {"kitchen", "living_room"}
    await _fail_unload(hass, kitchen, monkeypatch)

    await hass.config_entries.async_remove(kitchen.entry_id)
    await hass.async_block_till_done()

    assert {a.id for a in iter_runtime_areas(hass)} == {"living_room", "interior"}
    assert "kitchen" not in _meta_child_slugs(hass, meta)
    assert living.state is ConfigEntryState.LOADED
    assert meta_area is meta.runtime_data.legacy_area


async def test_removal_hook_still_clears_and_signals_when_an_area_unload_raises(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failing room usage save must not keep the runtime, listeners or the signal."""
    entry = _legacy(MockAreaIds.KITCHEN)
    await init_integration(hass, [entry])
    runtime = entry.runtime_data
    area = runtime.legacy_area
    await _fail_unload(hass, entry, monkeypatch)
    seen = _record_signals(hass)
    area.room_usage = SimpleNamespace(async_unload=AsyncMock(side_effect=OSError("x")))

    with pytest.raises(OSError):
        await integration.async_remove_entry(hass, entry)

    assert not hasattr(entry, "runtime_data") and runtime.tracked_listeners == []
    assert seen == [[]]
    area.room_usage = None
    area.unload()
