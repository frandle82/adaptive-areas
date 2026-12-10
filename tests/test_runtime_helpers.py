"""The shared runtime test helpers behave deterministically and without hidden effects."""

from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import DOMAIN
from custom_components.adaptive_areas.runtime_data import get_runtime

from tests.runtime_helpers import (
    by_id,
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
    """Missing runtimes read as empty and never create a runtime."""
    entry = _entry(hass)

    assert not has_runtime(hass, entry)
    assert runtime_areas(hass) == []
    assert runtime_areas(hass, entry) == []
    assert areas_by_id(hass) == {}
    with pytest.raises(KeyError):
        runtime_area(hass, entry)
    with pytest.raises(LookupError):
        runtime_area_by_id(hass, "kitchen")
    assert not hasattr(entry, "runtime_data")


def test_legacy_runtime_round_trip(hass: HomeAssistant) -> None:
    """A legacy runtime is found by entry and by Area id, with the same instance."""
    entry = _entry(hass)
    kitchen = _area("kitchen")
    install_runtime(hass, entry, areas=by_id(kitchen))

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
    install_runtime(hass, legacy, areas=by_id(solo))

    assert runtime_areas(hass, glob) == [a, b]
    assert runtime_areas(hass, legacy) == [solo]
    assert runtime_areas(hass) == [a, b, solo]
    assert list(areas_by_id(hass)) == ["a", "b", "solo"]


def test_installed_runtime_has_its_own_listener_list(hass: HomeAssistant) -> None:
    """Each installed runtime owns a separate listener list that starts empty."""
    first, second = _entry(hass), _entry(hass)
    install_runtime(hass, first, areas={"a": _area("a")})
    install_runtime(hass, second, areas={"b": _area("b")})

    assert get_runtime(hass, first).tracked_listeners == []
    assert (
        first.runtime_data.tracked_listeners
        is not second.runtime_data.tracked_listeners
    )
    assert [a.id for a in runtime_areas(hass, first)] == ["a"]


def test_failed_unload_keeps_runtime_visible(hass: HomeAssistant) -> None:
    """Home Assistant keeps the runtime of a FAILED_UNLOAD entry; the helpers see it."""
    entry = _entry(hass)
    install_runtime(hass, entry, areas=by_id(_area("kitchen")))
    mark_failed_unload(hass, entry)

    assert has_runtime(hass, entry)
    assert runtime_area(hass, entry).id == "kitchen"


def test_install_is_deterministic_and_clear_empties_everything(
    hass: HomeAssistant,
) -> None:
    """Installing twice replaces, clearing leaves no runtime and no Area loaded."""
    listener = lambda: None  # noqa: E731
    install_runtime(
        hass, "key", areas=by_id(_area("one")), tracked_listeners=[listener]
    )
    entry = install_runtime(hass, "key", areas=by_id(_area("two")))

    assert entry.entry_id == "key"
    assert [a.id for a in runtime_areas(hass)] == ["two"]
    assert entry.runtime_data.tracked_listeners == []

    clear_runtimes(hass)
    assert not hasattr(entry, "runtime_data")
    assert runtime_areas(hass) == []
