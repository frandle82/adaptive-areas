"""Typed, read-only accessors for the per-entry runtime state.

The state still lives in ``hass.data[MODULE_DATA]``. These tests pin the accessor
contract so that the storage can move to ``ConfigEntry.runtime_data`` later: what a
reader sees for a loaded, missing, half-built, shared or failed-to-unload entry, and
that reading never changes anything.
"""

from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_ID,
    DATA_AREA_OBJECT,
    DATA_AREAS,
    DATA_TRACKED_LISTENERS,
    DOMAIN,
    MODULE_DATA,
)
from custom_components.adaptive_areas.helpers.area import (
    get_legacy_area,
    get_runtime,
    get_runtime_area,
    get_runtime_areas_for_entry,
    iter_legacy_areas,
    iter_runtime_areas,
    require_legacy_area,
)
from custom_components.adaptive_areas.runtime_data import AdaptiveAreasRuntime

from tests.const import MockAreaIds
from tests.helpers import get_basic_config_entry_data, init_integration


def _entry(hass: HomeAssistant, **kwargs) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={}, **kwargs)
    entry.add_to_hass(hass)
    return entry


def _area(area_id: str) -> SimpleNamespace:
    return SimpleNamespace(id=area_id)


def test_missing_runtime_yields_nothing_and_creates_nothing(
    hass: HomeAssistant,
) -> None:
    """Reading before any setup returns empty results and writes nothing."""
    entry = _entry(hass)

    assert get_runtime(hass, entry) is None
    assert get_legacy_area(hass, entry) is None
    assert get_runtime_areas_for_entry(hass, entry) == []
    assert get_runtime_area(hass, entry, {CONF_ID: "kitchen"}) is None
    assert list(iter_runtime_areas(hass)) == []
    assert list(iter_legacy_areas(hass)) == []
    assert MODULE_DATA not in hass.data


def test_require_legacy_area_raises_key_error_for_unloaded_entry(
    hass: HomeAssistant,
) -> None:
    """The options flow of an entry that is not loaded fails as before: KeyError."""
    entry = _entry(hass)
    with pytest.raises(KeyError):
        require_legacy_area(hass, entry)

    hass.data[MODULE_DATA] = {entry.entry_id: {DATA_AREAS: {"a": _area("a")}}}
    with pytest.raises(KeyError):
        require_legacy_area(hass, entry)


def test_uninitialised_runtime_has_empty_defaults(hass: HomeAssistant) -> None:
    """An entry whose runtime map exists but is empty reads as an empty runtime."""
    entry = _entry(hass)
    hass.data[MODULE_DATA] = {entry.entry_id: {}}

    runtime = get_runtime(hass, entry)

    assert runtime == AdaptiveAreasRuntime(
        areas={}, tracked_listeners=[], legacy_area=None
    )
    assert get_runtime_areas_for_entry(hass, entry) == []


def test_setup_in_progress_exposes_areas_without_listeners(hass: HomeAssistant) -> None:
    """The early map (Areas only) is visible, so Meta Areas can find their children."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    hass.data[MODULE_DATA] = {entry.entry_id: {DATA_AREAS: {"kitchen": kitchen}}}

    runtime = get_runtime(hass, entry)

    assert runtime is not None
    assert runtime.areas == {"kitchen": kitchen}
    assert runtime.tracked_listeners == []
    assert runtime.legacy_area is None
    assert list(iter_runtime_areas(hass)) == [kitchen]


def test_container_entry_reports_all_areas_in_order(hass: HomeAssistant) -> None:
    """A GlobalEntry runtime lists its Areas in stored order and has no legacy Area."""
    entry = _entry(hass)
    first, second = _area("a"), _area("b")
    listener = lambda: None  # noqa: E731
    hass.data[MODULE_DATA] = {
        entry.entry_id: {
            DATA_AREAS: {"a": first, "b": second},
            DATA_TRACKED_LISTENERS: [listener],
        }
    }

    runtime = get_runtime(hass, entry)

    assert runtime.tracked_listeners == [listener]
    assert get_runtime_areas_for_entry(hass, entry) == [first, second]
    assert get_legacy_area(hass, entry) is None
    assert get_runtime_area(hass, entry, {CONF_ID: "b"}) is second
    assert get_runtime_area(hass, entry, {CONF_ID: "unknown"}) is None
    assert get_runtime_area(hass, entry, {}) is None


def test_legacy_entry_reports_its_single_area(hass: HomeAssistant) -> None:
    """A legacy entry has one Area; it wins for any configuration lookup."""
    entry = _entry(hass)
    only = _area("only")
    hass.data[MODULE_DATA] = {entry.entry_id: {DATA_AREA_OBJECT: only}}

    assert get_legacy_area(hass, entry) is only
    assert require_legacy_area(hass, entry) is only
    assert get_runtime_areas_for_entry(hass, entry) == [only]
    assert get_runtime_area(hass, entry, {CONF_ID: "anything"}) is only
    assert list(iter_legacy_areas(hass)) == [only]


def test_container_areas_win_over_a_legacy_area(hass: HomeAssistant) -> None:
    """Mirrors setup: a runtime with Areas lists them, not the legacy Area."""
    entry = _entry(hass)
    legacy, member = _area("legacy"), _area("member")
    hass.data[MODULE_DATA] = {
        entry.entry_id: {DATA_AREAS: {"member": member}, DATA_AREA_OBJECT: legacy}
    }

    assert get_runtime_areas_for_entry(hass, entry) == [member]
    assert list(iter_runtime_areas(hass)) == [member]
    assert list(iter_legacy_areas(hass)) == [legacy]


def test_several_entries_are_kept_apart(hass: HomeAssistant) -> None:
    """Each entry sees only its own Areas; the iterator lists all of them."""
    one, two = _entry(hass), _entry(hass)
    a, b, c = _area("a"), _area("b"), _area("c")
    hass.data[MODULE_DATA] = {
        one.entry_id: {DATA_AREAS: {"a": a, "b": b}},
        two.entry_id: {DATA_AREA_OBJECT: c},
    }

    assert get_runtime_areas_for_entry(hass, one) == [a, b]
    assert get_runtime_areas_for_entry(hass, two) == [c]
    assert list(iter_runtime_areas(hass)) == [a, b, c]
    assert list(iter_legacy_areas(hass)) == [c]


def test_entry_that_failed_to_unload_stays_visible(hass: HomeAssistant) -> None:
    """Home Assistant keeps the runtime of a FAILED_UNLOAD entry; so do the accessors."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    hass.data[MODULE_DATA] = {entry.entry_id: {DATA_AREAS: {"kitchen": kitchen}}}
    entry.mock_state(hass, ConfigEntryState.FAILED_UNLOAD)

    assert get_runtime_areas_for_entry(hass, entry) == [kitchen]
    assert list(iter_runtime_areas(hass)) == [kitchen]


def test_snapshot_is_read_only_and_reading_has_no_side_effect(
    hass: HomeAssistant,
) -> None:
    """Changing a returned runtime never changes the stored one."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    listener = lambda: None  # noqa: E731
    stored = {DATA_AREAS: {"kitchen": kitchen}, DATA_TRACKED_LISTENERS: [listener]}
    hass.data[MODULE_DATA] = {entry.entry_id: stored}

    runtime = get_runtime(hass, entry)
    runtime.areas.clear()
    runtime.tracked_listeners.append(lambda: None)
    runtime.legacy_area = _area("x")
    list(iter_runtime_areas(hass))
    get_runtime_areas_for_entry(hass, entry)

    assert hass.data[MODULE_DATA] == {entry.entry_id: stored}
    assert stored[DATA_AREAS] == {"kitchen": kitchen}
    assert stored[DATA_TRACKED_LISTENERS] == [listener]
    assert DATA_AREA_OBJECT not in stored


def test_iterator_tolerates_removal_while_iterating(hass: HomeAssistant) -> None:
    """An entry removed during iteration neither raises nor repeats another entry."""
    one, two = _entry(hass), _entry(hass)
    a, b = _area("a"), _area("b")
    hass.data[MODULE_DATA] = {
        one.entry_id: {DATA_AREAS: {"a": a}},
        two.entry_id: {DATA_AREAS: {"b": b}},
    }
    seen = []
    for area in iter_runtime_areas(hass):
        seen.append(area)
        hass.data[MODULE_DATA].pop(two.entry_id, None)

    assert seen == [a]


async def test_loaded_legacy_entry_matches_the_runtime_map(
    hass: HomeAssistant,
) -> None:
    """A real legacy entry: accessor and stored map agree, and unload clears it."""
    entry = MockConfigEntry(
        domain=DOMAIN, data=get_basic_config_entry_data(MockAreaIds.KITCHEN)
    )
    await init_integration(hass, [entry])

    area = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
    runtime = get_runtime(hass, entry)
    assert runtime.legacy_area is area
    assert require_legacy_area(hass, entry) is area
    assert get_runtime_areas_for_entry(hass, entry) == [area]
    assert runtime.tracked_listeners

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert get_runtime(hass, entry) is None


async def test_loaded_global_entry_matches_the_runtime_map(
    hass: HomeAssistant,
) -> None:
    """A real GlobalEntry: every configured Area is visible through the accessors."""
    area_ids = [MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=get_basic_config_entry_data(MockAreaIds.GLOBAL),
        options={
            CONF_AREAS: {a.value: get_basic_config_entry_data(a) for a in area_ids}
        },
        version=2,
        minor_version=11,
    )
    await init_integration(hass, [entry], areas=area_ids)

    runtime = get_runtime(hass, entry)
    assert sorted(runtime.areas) == sorted(a.value for a in area_ids)
    assert runtime.legacy_area is None
    assert runtime.tracked_listeners
    assert get_legacy_area(hass, entry) is None
    assert [a.id for a in get_runtime_areas_for_entry(hass, entry)] == sorted(
        a.value for a in area_ids
    )
    for area in runtime.areas.values():
        assert get_runtime_area(hass, entry, {CONF_ID: area.id}) is area


def test_snapshot_shares_area_objects_but_not_containers(hass: HomeAssistant) -> None:
    """Containers are copies; the Area objects inside are the very same instances."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    stored_areas = {"kitchen": kitchen}
    hass.data[MODULE_DATA] = {entry.entry_id: {DATA_AREAS: stored_areas}}

    runtime = get_runtime(hass, entry)

    assert runtime.areas is not stored_areas
    assert runtime.areas["kitchen"] is kitchen
    assert get_runtime_areas_for_entry(hass, entry)[0] is kitchen
    kitchen.marker = "changed"
    assert get_runtime(hass, entry).areas["kitchen"].marker == "changed"


@pytest.mark.parametrize(
    "module",
    [
        "custom_components.adaptive_areas.runtime_data",
        "custom_components.adaptive_areas.helpers.area",
        "custom_components.adaptive_areas.repairs",
        "custom_components.adaptive_areas.config_flow",
        "custom_components.adaptive_areas.base.adaptive",
    ],
)
def test_modules_import_first_without_a_cycle(module: str) -> None:
    """Each module imports on its own in a fresh interpreter, in any order."""
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "-c", f"import {module}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-600:]
