"""Typed, read-only accessors for the per-entry runtime state.

The state lives in ``ConfigEntry.runtime_data``. These tests pin the accessor contract:
what a reader sees for a loaded, missing, half-built, shared or failed-to-unload entry,
and that reading never changes anything.
"""

from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_ID,
    DOMAIN,
)
from custom_components.adaptive_areas.helpers.area import (
    get_runtime,
    get_runtime_area,
    get_runtime_areas_for_entry,
    iter_runtime_areas,
)
from tests.const import MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    global_config_entry,
    init_integration,
)
from custom_components.adaptive_areas.runtime_data import (
    AdaptiveAreasRuntime,
    clear_runtime,
)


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
    assert get_runtime_areas_for_entry(hass, entry) == []
    assert get_runtime_area(hass, entry, {CONF_ID: "kitchen"}) is None
    assert list(iter_runtime_areas(hass)) == []
    assert not hasattr(entry, "runtime_data")


def test_uninitialised_runtime_has_empty_defaults(hass: HomeAssistant) -> None:
    """An entry whose runtime exists but is empty reads as an empty runtime."""
    entry = _entry(hass)
    entry.runtime_data = AdaptiveAreasRuntime()

    runtime = get_runtime(hass, entry)

    assert runtime == AdaptiveAreasRuntime(areas={}, tracked_listeners=[])
    assert get_runtime_areas_for_entry(hass, entry) == []


def test_setup_in_progress_exposes_areas_without_listeners(hass: HomeAssistant) -> None:
    """The early map (Areas only) is visible, so Meta Areas can find their children."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    entry.runtime_data = AdaptiveAreasRuntime(areas={"kitchen": kitchen})

    runtime = get_runtime(hass, entry)

    assert runtime is not None
    assert runtime.areas == {"kitchen": kitchen}
    assert runtime.tracked_listeners == []
    assert list(iter_runtime_areas(hass)) == [kitchen]


def test_several_entries_are_kept_apart(hass: HomeAssistant) -> None:
    """Each entry sees only its own Areas; the iterator lists all of them."""
    one, two = _entry(hass), _entry(hass)
    a, b, c = _area("a"), _area("b"), _area("c")
    one.runtime_data = AdaptiveAreasRuntime(areas={"a": a, "b": b})
    two.runtime_data = AdaptiveAreasRuntime(areas={"c": c})

    assert get_runtime_areas_for_entry(hass, one) == [a, b]
    assert get_runtime_areas_for_entry(hass, two) == [c]
    assert list(iter_runtime_areas(hass)) == [a, b, c]


def test_snapshot_is_read_only_and_reading_has_no_side_effect(
    hass: HomeAssistant,
) -> None:
    """Changing a returned runtime never changes the stored one."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    listener = lambda: None  # noqa: E731
    stored = AdaptiveAreasRuntime(
        areas={"kitchen": kitchen}, tracked_listeners=[listener]
    )
    entry.runtime_data = stored

    runtime = get_runtime(hass, entry)
    runtime.areas.clear()
    runtime.tracked_listeners.append(lambda: None)
    list(iter_runtime_areas(hass))
    get_runtime_areas_for_entry(hass, entry)

    assert entry.runtime_data is stored
    assert stored.areas == {"kitchen": kitchen}
    assert stored.tracked_listeners == [listener]


async def test_loaded_global_entry_matches_the_runtime_map(
    hass: HomeAssistant,
) -> None:
    """A real GlobalEntry: every configured Area is visible through the accessors."""
    area_ids = [MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    entry = global_config_entry(*(get_basic_config_entry_data(a) for a in area_ids))
    await init_integration(hass, [entry], areas=area_ids)

    runtime = get_runtime(hass, entry)
    assert sorted(runtime.areas) == sorted(a.value for a in area_ids)
    assert runtime.tracked_listeners
    assert [a.id for a in get_runtime_areas_for_entry(hass, entry)] == sorted(
        a.value for a in area_ids
    )
    for area in runtime.areas.values():
        assert get_runtime_area(hass, entry, {CONF_ID: area.id}) is area

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert get_runtime(hass, entry) is None
    assert list(iter_runtime_areas(hass)) == []


def test_container_entry_reports_all_areas_in_order(hass: HomeAssistant) -> None:
    """A GlobalEntry runtime lists its Areas in stored order."""
    entry = _entry(hass)
    first, second = _area("a"), _area("b")
    listener = lambda: None  # noqa: E731
    entry.runtime_data = AdaptiveAreasRuntime(
        areas={"a": first, "b": second}, tracked_listeners=[listener]
    )

    runtime = get_runtime(hass, entry)

    assert runtime.tracked_listeners == [listener]
    assert get_runtime_areas_for_entry(hass, entry) == [first, second]
    assert get_runtime_area(hass, entry, {CONF_ID: "b"}) is second
    assert get_runtime_area(hass, entry, {CONF_ID: "unknown"}) is None
    assert get_runtime_area(hass, entry, {}) is None
    # Malformed IDs find nothing; an unhashable one used to raise TypeError.
    for bad in (None, 5, ["b"], {"id": "b"}):
        assert get_runtime_area(hass, entry, {CONF_ID: bad}) is None


def test_entry_that_failed_to_unload_stays_visible(hass: HomeAssistant) -> None:
    """Home Assistant keeps the runtime of a FAILED_UNLOAD entry; so do the accessors."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    entry.runtime_data = AdaptiveAreasRuntime(areas={"kitchen": kitchen})
    entry.mock_state(hass, ConfigEntryState.FAILED_UNLOAD)

    assert get_runtime_areas_for_entry(hass, entry) == [kitchen]
    assert list(iter_runtime_areas(hass)) == [kitchen]


def test_iterator_tolerates_removal_while_iterating(hass: HomeAssistant) -> None:
    """An entry removed during iteration neither raises nor repeats another entry."""
    one, two = _entry(hass), _entry(hass)
    a, b = _area("a"), _area("b")
    one.runtime_data = AdaptiveAreasRuntime(areas={"a": a})
    two.runtime_data = AdaptiveAreasRuntime(areas={"b": b})
    seen = []
    for area in iter_runtime_areas(hass):
        seen.append(area)
        clear_runtime(two)

    assert seen == [a]


def test_snapshot_shares_area_objects_but_not_containers(hass: HomeAssistant) -> None:
    """Containers are copies; the Area objects inside are the very same instances."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    stored_areas = {"kitchen": kitchen}
    entry.runtime_data = AdaptiveAreasRuntime(areas=stored_areas)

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
