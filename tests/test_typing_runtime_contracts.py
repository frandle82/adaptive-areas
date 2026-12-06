"""Runtime contracts that the strict typing relies on (no behaviour is asserted twice).

1. `context.origin_event` is set for every state change event a light group receives.
2. `AdaptiveArea.brightness_tracker` is created lazily by `area_brightness`; it is only
   declared on the class, never assumed to exist.
3. `is_meta()` and `isinstance(area, AdaptiveMetaArea)` agree for every Area that the
   production factory builds.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, STATE_ON
from homeassistant.core import Context, Event, HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import floor_registry as fr

from custom_components.adaptive_areas.base.adaptive import (
    AdaptiveArea,
    AdaptiveMetaArea,
)
from custom_components.adaptive_areas.helpers.area import (
    get_runtime_areas_for_entry,
    iter_runtime_areas,
)
from custom_components.adaptive_areas.helpers.brightness import (
    BrightnessTracker,
    area_brightness,
)
from custom_components.adaptive_areas.light import AreaLightGroup
from tests.helpers import shutdown_integration
from tests.test_dashboard_presence_state import multi_area  # noqa: F401
from tests.test_global_entry_lifecycle import (
    _area_config,
    _devices,
    _global_entry,
    _meta_config,
    _motion,
    _setup,
)
from tests.test_light_manual_override_origin import (
    GROUP,
    _occupy,
    _override,
    _setup as _setup_group,
    LAMP,
)
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import (  # noqa: F401
    probe_devices,
)

# --- 1. origin_event -------------------------------------------------------------


@pytest.mark.usefixtures("probe_devices")
async def test_every_group_state_event_carries_its_origin_event(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Automatic, user, bare-context and context-less changes all reach the handler."""
    seen: list[tuple[bool, str | None]] = []
    failures: list[BaseException] = []
    real = AreaLightGroup.group_state_changed

    @callback
    def spy(self: AreaLightGroup, event: Event[Any]) -> bool:
        seen.append((event.context.origin_event is not None, event.context.user_id))
        try:
            return real(self, event)
        except BaseException as err:  # noqa: BLE001 - record, then fail the test below
            failures.append(err)
            raise

    monkeypatch.setattr(AreaLightGroup, "group_state_changed", spy)
    await _setup_group(hass, activation="occupied")
    try:
        await _occupy(hass)  # automatic ON
        user = await hass.auth.async_create_user("ctx-user", group_ids=["system-admin"])
        await hass.services.async_call(  # user context
            LIGHT_DOMAIN,
            "turn_off",
            {ATTR_ENTITY_ID: GROUP},
            blocking=True,
            context=Context(user_id=user.id),
        )
        await hass.async_block_till_done()
        assert _override(hass) is True
        # A state write with a bare context and one without any context.
        hass.states.async_set(GROUP, STATE_ON, {}, context=Context())
        await hass.async_block_till_done()
        hass.states.async_set(GROUP, "off", {})
        await hass.async_block_till_done()
    finally:
        await shutdown_integration(hass, [])

    assert len(seen) >= 3
    assert all(has_origin for has_origin, _ in seen)
    assert any(user_id for _, user_id in seen)
    assert failures == []
    assert LAMP  # the fixture lamp exists


async def test_a_new_event_always_gets_an_origin_event(hass: HomeAssistant) -> None:
    """The Home Assistant contract the assertion relies on, without our code."""
    for context in (None, Context(), Context(user_id="someone")):
        event = Event("state_changed", {}, context=context)
        assert event.context.origin_event is event


# --- 2. brightness_tracker -------------------------------------------------------


async def test_the_tracker_is_created_once_and_never_assumed(
    hass: HomeAssistant,
) -> None:
    """A fresh Area has no tracker; the first evaluation creates one, later ones reuse it."""
    ar.async_get(hass).async_create("Hall")
    hall = next(iter(ar.async_get(hass).areas.values()))
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    entry = _global_entry({hall.id: _area_config(hall.id, "Hall", lamp, motion)})
    await _setup(hass, entry)
    (area,) = get_runtime_areas_for_entry(hass, entry)

    # The class only declares the name; nothing is stored on the instance by default.
    assert "brightness_tracker" in AdaptiveArea.__annotations__
    assert not hasattr(AdaptiveArea, "brightness_tracker")
    area.__dict__.pop("brightness_tracker", None)
    assert getattr(area, "brightness_tracker", None) is None

    first = area_brightness(hass, area)
    tracker = area.brightness_tracker
    assert isinstance(tracker, BrightnessTracker)
    second = area_brightness(hass, area)
    assert area.brightness_tracker is tracker
    assert first.state == second.state


async def test_failed_setup_and_reload_leave_no_tracker_behind(
    hass: HomeAssistant,
) -> None:
    """Rollback drops the Areas with their tracker; a reload starts a fresh one."""
    ar.async_get(hass).async_create("Hall")
    hall = next(iter(ar.async_get(hass).areas.values()))
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    entry = _global_entry({hall.id: _area_config(hall.id, "Hall", lamp, motion)})
    entry.add_to_hass(hass)

    from homeassistant.setup import async_setup_component

    from custom_components.adaptive_areas.const import DOMAIN

    with patch.object(AdaptiveArea, "initialize", side_effect=RuntimeError("boom")):
        assert await async_setup_component(hass, DOMAIN, {}) is True
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_ERROR
    assert not hasattr(entry, "runtime_data")
    assert list(iter_runtime_areas(hass)) == []

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    (area,) = get_runtime_areas_for_entry(hass, entry)
    area_brightness(hass, area)
    first = area.brightness_tracker

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    (reloaded,) = get_runtime_areas_for_entry(hass, entry)
    assert reloaded is not area
    assert getattr(reloaded, "brightness_tracker", None) is not first
    area_brightness(hass, reloaded)
    assert isinstance(reloaded.brightness_tracker, BrightnessTracker)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert list(iter_runtime_areas(hass)) == []


async def test_a_meta_area_gets_a_tracker_with_no_value(hass: HomeAssistant) -> None:
    """Meta Areas evaluate to the unknown brightness and still own a tracker."""
    floors = fr.async_get(hass)
    og = floors.async_create("OG")
    hall = ar.async_get(hass).async_create("Hall", floor_id=og.floor_id)
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    entry = _global_entry(
        {
            hall.id: _area_config(hall.id, "Hall", lamp, motion),
            og.floor_id: _meta_config(og.floor_id, "OG"),
        }
    )
    await _setup(hass, entry)
    (meta,) = [a for a in get_runtime_areas_for_entry(hass, entry) if a.is_meta()]
    result = area_brightness(hass, meta)
    assert isinstance(meta.brightness_tracker, BrightnessTracker)
    assert str(result.state).lower().endswith("unknown")


# --- 3. Meta Area detection ------------------------------------------------------


async def test_meta_detection_agrees_for_a_global_entry(hass: HomeAssistant) -> None:
    """Floor Meta Areas and regular Areas of a GlobalEntry are told apart the same way."""
    og = fr.async_get(hass).async_create("OG")
    hall = ar.async_get(hass).async_create("Hall", floor_id=og.floor_id)
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    entry = _global_entry(
        {
            hall.id: _area_config(hall.id, "Hall", lamp, motion),
            og.floor_id: _meta_config(og.floor_id, "OG"),
        }
    )
    await _setup(hass, entry)
    await _motion(hass, motion, STATE_ON)
    areas = get_runtime_areas_for_entry(hass, entry)
    assert {type(a) for a in areas} == {AdaptiveArea, AdaptiveMetaArea}
    for area in areas:
        assert area.is_meta() is isinstance(area, AdaptiveMetaArea), area.id
    metas = [a for a in areas if a.is_meta()]
    assert [m.child_areas for m in metas] == [["hall"]]


async def test_meta_detection_agrees_for_legacy_entries(
    hass: HomeAssistant, multi_area: dict[str, list[str]]  # noqa: F811
) -> None:
    """Legacy entries: every Meta Area is an AdaptiveMetaArea and no other Area is."""
    areas = list(iter_runtime_areas(hass))
    assert any(a.is_meta() for a in areas) and any(not a.is_meta() for a in areas)
    for area in areas:
        assert area.is_meta() is isinstance(area, AdaptiveMetaArea), area.id
    assert [a.id for a in areas if a.is_meta()]
    # The runtime order is deterministic: Areas of an entry keep their stored order.
    assert [a.id for a in iter_runtime_areas(hass)] == [a.id for a in areas]
