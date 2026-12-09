"""What the clear time of a Meta Area presence sensor means (analysis, not a fix).

Observed on HAOS (round 9): "global" stayed on for about ten minutes in one run and
went off 61 s after the last motion in another. These tests pin the actual contract:

* a Meta Area follows its members; the members keep their own clear timeout (1 min);
* the Meta Area adds its own clear time (`clear_timeout`, minutes; default 0);
* after the Area was occupied for `extended_time` (5 min) it is `extended`, and then
  `extended_timeout` (default 10 min) replaces `clear_timeout`;
* a Meta Area is `off` only when every member is `off`; a member that cannot tell
  keeps it `unknown`.
"""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import floor_registry as fr
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from tests.test_global_entry_lifecycle import (
    BRIGHT_LUX,
    _area_config,
    _devices,
    _global_entry,
    _lux,
    _meta_config,
    _motion,
    _reload,
    _setup,
)
from tests.test_meta_area_management import _presence

META = "ground"


async def _house(
    hass: HomeAssistant,
    *,
    meta_timeout: int,
    den_source: bool,
    den_floor: str | None = META,
):
    await _lux(hass, BRIGHT_LUX)
    fr.async_get(hass).async_create("Ground")
    areas = ar.async_get(hass)
    hall = areas.async_create("Hall", floor_id=META)
    den = areas.async_create("Den", floor_id=den_floor)
    (lamp_h, lamp_d), (motion_h, motion_d) = await _devices(
        hass,
        ["hall", "den"],
        {"hall": hall.id, **({"den": den.id} if den_source else {})},
    )
    meta = {**_meta_config(META, "Ground"), "clear_timeout": meta_timeout}
    entry = _global_entry(
        {
            hall.id: _area_config(hall.id, "Hall", lamp_h, motion_h),
            # Without a source the member cannot tell (HAOS: Areas C and D).
            den.id: _area_config(
                den.id,
                "Den",
                lamp_d,
                motion_d,
                **({} if den_source else {"include_entities": []}),
            ),
            META: meta,
        }
    )
    await _setup(hass, entry)
    return entry, motion_h, motion_d


async def _advance(hass: HomeAssistant, freezer, seconds: float) -> None:
    """Move the clock in steps: a timer that fires sets the next one from "now"."""
    remaining = seconds
    while remaining > 0:
        step = min(5.0, remaining)
        freezer.tick(timedelta(seconds=step))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        remaining -= step


def _state(hass: HomeAssistant) -> str:
    return hass.states.get(_presence(META)).state


def _hall(hass: HomeAssistant) -> str:
    return hass.states.get(_presence("hall")).state


async def _wait_for(hass, freezer, entity_state, *, limit: int = 1500) -> int:
    """Step the clock until the Meta Area shows `entity_state`; return the seconds."""
    for elapsed in range(0, limit, 5):
        if _state(hass) == entity_state:
            return elapsed
        await _advance(hass, freezer, 5)
    raise AssertionError(f"Meta Area never became {entity_state}: {_state(hass)}")


async def _occupy(hass, freezer, motion: str, seconds: int) -> None:
    """Keep an Area occupied like a real sensor: it keeps retriggering."""
    for _ in range(0, seconds, 20):
        await _motion(hass, motion, STATE_OFF)
        await _motion(hass, motion, STATE_ON)
        await _advance(hass, freezer, 20)


async def _trail(hass, freezer, motion: str) -> tuple[int, int]:
    """Motion ends now; return (seconds until the member is off, until the Meta is off)."""
    await _motion(hass, motion, STATE_OFF)
    member = None
    for elapsed in range(0, 2000, 5):
        if member is None and _hall(hass) == STATE_OFF:
            member = elapsed
        if _state(hass) == STATE_OFF:
            assert member is not None, "the Meta Area never leads its member"
            return member, elapsed
        await _advance(hass, freezer, 5)
    raise AssertionError("Meta Area did not clear")


@pytest.mark.parametrize("meta_timeout", [0, 3, 10])
async def test_the_meta_clear_time_follows_the_member_clear(
    hass: HomeAssistant, freezer, meta_timeout: int
) -> None:
    """Short use: Meta off = member clear + the Meta Area's own `clear_timeout`.

    With the default of 0 this is the 61 s seen on HAOS (member timeout 1 min).
    """
    _entry, motion_h, _motion_d = await _house(
        hass, meta_timeout=meta_timeout, den_source=True
    )
    await _motion(hass, motion_h, STATE_ON)
    await _occupy(hass, freezer, motion_h, 60)  # below `extended_time` (5 min)
    assert "extended" not in hass.states.get(_presence(META)).attributes["states"]
    member, meta = await _trail(hass, freezer, motion_h)
    assert meta - member == meta_timeout * 60


async def test_after_extended_the_extended_timeout_replaces_the_meta_clear_time(
    hass: HomeAssistant, freezer
) -> None:
    """HAOS case A: occupied longer than `extended_time`, so 10 min apply, not 0."""
    _entry, motion_h, _motion_d = await _house(hass, meta_timeout=0, den_source=True)
    await _motion(hass, motion_h, STATE_ON)
    await _occupy(hass, freezer, motion_h, 6 * 60)
    assert "extended" in hass.states.get(_presence(META)).attributes["states"]
    member, meta = await _trail(hass, freezer, motion_h)
    assert meta - member == 600


async def test_a_member_without_a_source_keeps_the_meta_area_unknown(
    hass: HomeAssistant, freezer
) -> None:
    """HAOS case A after a reload: Hall is off, Den has no presence source at all."""
    entry, motion_h, _motion_d = await _house(hass, meta_timeout=0, den_source=False)
    assert _state(hass) == STATE_UNKNOWN
    await _motion(hass, motion_h, STATE_ON)
    assert _state(hass) == STATE_ON
    await _occupy(hass, freezer, motion_h, 60)
    await _motion(hass, motion_h, STATE_OFF)
    await _advance(hass, freezer, 120)
    assert _hall(hass) == STATE_OFF
    assert _state(hass) == STATE_UNKNOWN
    await _reload(hass, entry)
    assert _state(hass) == STATE_UNKNOWN


async def test_a_reload_during_the_meta_trail_keeps_the_deadline(
    hass: HomeAssistant, freezer
) -> None:
    """Reload inside the Meta clear time: the remainder runs on, it does not restart."""
    entry, motion_h, _motion_d = await _house(hass, meta_timeout=10, den_source=True)
    await _motion(hass, motion_h, STATE_ON)
    await _occupy(hass, freezer, motion_h, 40)
    await _motion(hass, motion_h, STATE_OFF)
    while _hall(hass) != STATE_OFF:
        await _advance(hass, freezer, 5)
    await _advance(hass, freezer, 120)
    assert _state(hass) == STATE_ON
    await _reload(hass, entry)
    assert _state(hass) == STATE_ON
    seconds = await _wait_for(hass, freezer, STATE_OFF)
    assert 440 <= seconds <= 480, seconds  # 600 s minus the 120 s already waited


async def _into_the_trail(hass, freezer, motion: str, waited: int) -> None:
    """Occupy Hall briefly, end the motion and wait `waited` s after Hall is off."""
    await _motion(hass, motion, STATE_ON)
    await _occupy(hass, freezer, motion, 40)
    await _motion(hass, motion, STATE_OFF)
    while _hall(hass) != STATE_OFF:
        await _advance(hass, freezer, 5)
    await _advance(hass, freezer, waited)
    assert _state(hass) == STATE_ON


async def test_a_member_that_becomes_active_again_restarts_the_trail(
    hass: HomeAssistant, freezer
) -> None:
    """The Meta Area is on again at once and then waits member clear + 10 min anew."""
    _entry, motion_h, _motion_d = await _house(hass, meta_timeout=10, den_source=True)
    await _into_the_trail(hass, freezer, motion_h, 200)
    await _motion(hass, motion_h, STATE_ON)
    assert _hall(hass) == STATE_ON
    await _advance(hass, freezer, 30)
    member, meta = await _trail(hass, freezer, motion_h)
    assert meta - member == 600


async def test_a_source_going_unavailable_does_not_move_the_deadline(
    hass: HomeAssistant, freezer
) -> None:
    """Unavailable is no activity and no clear: the running Meta deadline stands."""
    _entry, motion_h, _motion_d = await _house(hass, meta_timeout=10, den_source=True)
    await _into_the_trail(hass, freezer, motion_h, 100)
    await _motion(hass, motion_h, "unavailable")
    await _advance(hass, freezer, 495)
    assert _state(hass) == STATE_ON
    await _advance(hass, freezer, 20)
    assert _state(hass) == STATE_OFF


async def test_a_member_leaving_during_the_trail_does_not_move_the_deadline(
    hass: HomeAssistant, freezer
) -> None:
    """Membership changes (applied by a reload) keep the carried deadline."""
    entry, motion_h, _motion_d = await _house(hass, meta_timeout=10, den_source=True)
    await _into_the_trail(hass, freezer, motion_h, 100)
    hall = next(a for a in ar.async_get(hass).async_list_areas() if a.name == "Hall")
    ar.async_get(hass).async_update(hall.id, floor_id=None)
    await hass.async_block_till_done()
    await _reload(hass, entry)
    assert _state(hass) == STATE_ON
    await _advance(hass, freezer, 495)
    assert _state(hass) == STATE_ON
    await _advance(hass, freezer, 20)
    assert _state(hass) == STATE_OFF


class Timers:
    """Count the clear timers of the presence entities that are still scheduled."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Wrap `async_call_later` as the presence module uses it."""
        from custom_components.adaptive_areas.binary_sensor import presence

        self.live: dict[int, str] = {}
        self._next = 0
        original = presence.async_call_later

        def later(hass, delay, action):
            cancel = original(hass, delay, action)
            self._next += 1
            key = self._next
            owner = getattr(getattr(action, "__self__", None), "area", None)
            self.live[key] = getattr(owner, "id", "?")

            def wrapped_cancel():
                self.live.pop(key, None)
                cancel()

            return wrapped_cancel

        monkeypatch.setattr(presence, "async_call_later", later)

    def count(self, area_id: str) -> int:
        """Return the timers a Meta Area or Area still has pending."""
        return sum(1 for owner in self.live.values() if owner == area_id)


async def test_several_reloads_keep_one_deadline_and_one_timer(
    hass: HomeAssistant, freezer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every reload carries the remainder; no reload adds a timer or restarts it."""
    timers = Timers(monkeypatch)
    entry, motion_h, _motion_d = await _house(hass, meta_timeout=10, den_source=True)
    await _into_the_trail(hass, freezer, motion_h, 0)
    for _ in range(3):
        await _advance(hass, freezer, 100)
        await _reload(hass, entry)
        assert _state(hass) == STATE_ON
        assert timers.count(META) == 1
    seconds = await _wait_for(hass, freezer, STATE_OFF)
    assert 270 <= seconds <= 310, seconds  # 600 s minus the 3 x 100 s already waited
    assert timers.count(META) == 0


async def test_repeated_events_do_not_extend_the_deadline(
    hass: HomeAssistant, freezer
) -> None:
    """Inactive reports and attribute changes are no new occupation."""
    _entry, motion_h, _motion_d = await _house(hass, meta_timeout=10, den_source=True)
    await _into_the_trail(hass, freezer, motion_h, 0)
    for number in range(20):
        await _advance(hass, freezer, 25)
        hass.states.async_set(
            motion_h, STATE_OFF, {"device_class": "motion", "tick": number}
        )
        await hass.async_block_till_done()
    assert _state(hass) == STATE_ON
    seconds = await _wait_for(hass, freezer, STATE_OFF)
    # 600 s from the member's clear; 500 s of events passed, about 100 s remain.
    assert seconds <= 120, seconds


async def test_a_new_member_during_the_trail_does_not_move_the_deadline(
    hass: HomeAssistant, freezer
) -> None:
    """Den joins the floor inside the trail; the running deadline stays."""
    entry, motion_h, _motion_d = await _house(
        hass, meta_timeout=10, den_source=True, den_floor=None
    )
    await _into_the_trail(hass, freezer, motion_h, 100)
    den = next(a for a in ar.async_get(hass).async_list_areas() if a.name == "Den")
    ar.async_get(hass).async_update(den.id, floor_id=META)
    await hass.async_block_till_done()
    await _reload(hass, entry)
    assert _state(hass) == STATE_ON
    await _advance(hass, freezer, 495)
    assert _state(hass) == STATE_ON
    await _advance(hass, freezer, 20)
    assert _state(hass) == STATE_OFF


async def test_unload_leaves_no_timer_and_no_listener(
    hass: HomeAssistant, freezer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing of the Meta Area runs or reacts after the entry is unloaded."""
    timers = Timers(monkeypatch)
    entry, motion_h, _motion_d = await _house(hass, meta_timeout=10, den_source=True)
    await _into_the_trail(hass, freezer, motion_h, 50)
    assert timers.count(META) == 1
    listeners_running = hass.bus.async_listeners()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not timers.live, timers.live
    after = hass.bus.async_listeners()
    for event, count in listeners_running.items():
        assert after.get(event, 0) <= count, (event, count, after.get(event))
    await _advance(hass, freezer, 700)
    await _motion(hass, motion_h, STATE_ON)
    assert not timers.live
