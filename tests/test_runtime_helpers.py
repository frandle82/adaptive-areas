"""The shared runtime test helpers behave deterministically and without hidden effects."""

from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import DOMAIN, MODULE_DATA
from custom_components.adaptive_areas.runtime_data import get_runtime

from tests.runtime_helpers import (
    areas_by_id,
    clear_runtimes,
    has_runtime,
    install_runtime,
    mark_failed_unload,
    runtime_area,
    runtime_area_by_id,
    runtime_areas,
)


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    return entry


def _area(area_id: str) -> SimpleNamespace:
    return SimpleNamespace(id=area_id)


def test_readers_create_nothing_when_no_runtime_exists(hass: HomeAssistant) -> None:
    """Missing runtimes read as empty and never create ``MODULE_DATA``."""
    entry = _entry(hass)

    assert not has_runtime(hass, entry)
    assert runtime_areas(hass) == []
    assert runtime_areas(hass, entry) == []
    assert areas_by_id(hass) == {}
    with pytest.raises(KeyError):
        runtime_area(hass, entry)
    with pytest.raises(LookupError):
        runtime_area_by_id(hass, "kitchen")
    assert MODULE_DATA not in hass.data


def test_legacy_runtime_round_trip(hass: HomeAssistant) -> None:
    """A legacy runtime is found by entry and by Area id, with the same instance."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    install_runtime(hass, entry, legacy_area=kitchen)

    assert has_runtime(hass, entry)
    assert runtime_area(hass, entry) is kitchen
    assert runtime_area_by_id(hass, "kitchen") is kitchen
    assert runtime_areas(hass, entry) == [kitchen]
    assert areas_by_id(hass) == {"kitchen": kitchen}


def test_container_and_several_entries_stay_separate(hass: HomeAssistant) -> None:
    """A GlobalEntry lists its Areas in order; another entry is not mixed in."""
    glob, legacy = _entry(hass), _entry(hass)
    a, b, solo = _area("a"), _area("b"), _area("solo")
    install_runtime(hass, glob, areas={"a": a, "b": b})
    install_runtime(hass, legacy, legacy_area=solo)

    assert runtime_areas(hass, glob) == [a, b]
    assert runtime_areas(hass, legacy) == [solo]
    assert runtime_areas(hass) == [a, b, solo]
    assert list(areas_by_id(hass)) == ["a", "b", "solo"]


def test_in_progress_runtime_has_no_listener_list(hass: HomeAssistant) -> None:
    """``in_progress`` reproduces the early map: Areas visible, no listeners yet."""
    entry = _entry(hass)
    install_runtime(hass, entry, areas={"a": _area("a")}, in_progress=True)
    complete = _entry(hass)
    install_runtime(hass, complete, areas={"b": _area("b")})

    assert get_runtime(hass, entry).tracked_listeners == []
    assert "tracked_listeners" not in hass.data[MODULE_DATA][entry.entry_id]
    assert "tracked_listeners" in hass.data[MODULE_DATA][complete.entry_id]
    assert [a.id for a in runtime_areas(hass, entry)] == ["a"]


def test_failed_unload_keeps_runtime_visible(hass: HomeAssistant) -> None:
    """Home Assistant keeps the runtime of a FAILED_UNLOAD entry; the helpers see it."""
    entry = _entry(hass)
    install_runtime(hass, entry, legacy_area=_area("kitchen"))
    mark_failed_unload(hass, entry)

    assert has_runtime(hass, entry)
    assert runtime_area(hass, entry).id == "kitchen"


def test_install_is_deterministic_and_clear_empties_everything(
    hass: HomeAssistant,
) -> None:
    """Installing twice replaces, clearing leaves an empty map and no Area loaded."""
    listener = lambda: None  # noqa: E731
    install_runtime(hass, "key", legacy_area=_area("one"), tracked_listeners=[listener])
    install_runtime(hass, "key", legacy_area=_area("two"))

    assert list(hass.data[MODULE_DATA]) == ["key"]
    assert [a.id for a in runtime_areas(hass)] == ["two"]
    assert hass.data[MODULE_DATA]["key"]["tracked_listeners"] == []

    clear_runtimes(hass)
    assert hass.data[MODULE_DATA] == {}
    assert runtime_areas(hass) == []
