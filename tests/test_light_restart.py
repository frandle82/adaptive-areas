"""Light control after a Home Assistant restart.

A real cold start (Home Assistant not running, restored states, native group and template
light, see tests/test_light_template_helper.py). Every case runs with both brightness
sources: the global sensor and the Area's own `area_illuminance_sensor`, which has
priority. A change of either source must re-evaluate the Area without any other event.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import Context, HomeAssistant, State

from custom_components.adaptive_areas.const import CONF_AREA_ILLUMINANCE_SENSOR
from tests import test_light_template_helper as th
from tests.test_meta_light_hierarchy import _META_CONTROL, _reload, make_scene

AREA_LUX = "sensor.area_lux"
SOURCES = pytest.mark.parametrize("source", ["global", "area"])


class Restart:
    """A cold start with one brightness source, and the calls it causes."""

    def __init__(self, hass: HomeAssistant, source: str) -> None:
        """Choose the brightness source."""
        self.hass = hass
        self.entity_id = AREA_LUX if source == "area" else th.LUX
        self.calls: th.Calls | None = None
        self.entry: Any = None

    async def start(
        self,
        hass_storage: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
        *,
        lux: str,
        motion: str = STATE_ON,
        lamp: str = STATE_OFF,
    ) -> None:
        """Start with a retained lamp state and a matching stored occupancy."""
        original = th._area_config
        global_lux = lux
        if self.entity_id == AREA_LUX:

            def _with_area_sensor(source_motion: str, source_lamp: str) -> Any:
                return {
                    **original(source_motion, source_lamp),
                    CONF_AREA_ILLUMINANCE_SENSOR: AREA_LUX,
                }

            monkeypatch.setattr(th, "_area_config", _with_area_sensor)
            self.hass.states.async_set(AREA_LUX, lux, {"unit_of_measurement": "lx"})
            # The global sensor says the opposite: it must not be used at all.
            global_lux = th.DARK if lux == th.BRIGHT else th.BRIGHT

        async def _record() -> None:
            """Record the calls from before the start on."""
            self.calls = th.Calls(self.hass)

        occupied = motion == STATE_ON
        self.entry = await th._setup(
            self.hass,
            hass_storage,
            motion=motion,
            lux=global_lux,
            restore=[
                State(th.BOOL, lamp),
                State(
                    th.PRESENCE,
                    STATE_ON if occupied else STATE_OFF,
                    {"states": ["occupied"] if occupied else ["clear"]},
                ),
            ],
            before_start=_record,
        )

    async def lux(self, value: str) -> None:
        """Report a reading of the source in use; nothing else happens."""
        self.hass.states.async_set(self.entity_id, value, {"unit_of_measurement": "lx"})
        await self.hass.async_block_till_done()

    async def motion(self, value: str) -> None:
        """Report the motion sensor."""
        self.hass.states.async_set(th.MOTION, value, {"device_class": "motion"})
        await self.hass.async_block_till_done()

    @property
    def sent(self) -> list[str]:
        """Return the switching calls since the start."""
        assert self.calls is not None
        return self.calls.booleans()

    async def stop(self) -> None:
        """Unload the entry."""
        await self.hass.config_entries.async_unload(self.entry.entry_id)


@SOURCES
@pytest.mark.parametrize(
    ("lux", "motion", "lamp", "expected"),
    [
        (th.BRIGHT, STATE_ON, STATE_OFF, []),
        (th.BRIGHT, STATE_ON, STATE_ON, ["input_boolean.turn_off"]),
        (th.BRIGHT, STATE_OFF, STATE_OFF, []),
        (th.BRIGHT, STATE_OFF, STATE_ON, ["input_boolean.turn_off"]),
        (th.DARK, STATE_ON, STATE_OFF, ["input_boolean.turn_on"]),
        (th.DARK, STATE_ON, STATE_ON, []),
        (STATE_UNAVAILABLE, STATE_ON, STATE_OFF, []),
        (STATE_UNAVAILABLE, STATE_ON, STATE_ON, []),
    ],
    ids=[
        "bright-occupied",
        "bright-occupied-lit",
        "bright-free",
        "bright-free-lit",
        "dark-occupied",
        "dark-occupied-lit",
        "unknown-occupied",
        "unknown-occupied-lit",
    ],
)
async def test_the_state_after_a_restart_decides_once(
    hass, hass_storage, monkeypatch, source, lux, motion, lamp, expected
) -> None:
    """One decision from the current state; an unknown brightness switches nothing."""
    run = Restart(hass, source)
    await run.start(hass_storage, monkeypatch, lux=lux, motion=motion, lamp=lamp)
    try:
        assert run.sent == expected
        await run.lux(lux)  # the same reading again sends nothing further
        assert run.sent == expected
    finally:
        await run.stop()


@SOURCES
@pytest.mark.parametrize(
    ("reading", "lamp", "expected"),
    [
        (th.DARK, STATE_OFF, ["input_boolean.turn_on"]),
        (th.BRIGHT, STATE_OFF, []),
        (th.BRIGHT, STATE_ON, ["input_boolean.turn_off"]),
        (th.BAND, STATE_OFF, []),
    ],
    ids=["dark", "bright", "bright-lit", "band"],
)
async def test_a_late_brightness_sensor_completes_the_decision(
    hass, hass_storage, monkeypatch, source, reading, lamp, expected
) -> None:
    """The sensor is not there at the start; its first reading is enough."""
    run = Restart(hass, source)
    await run.start(hass_storage, monkeypatch, lux=STATE_UNAVAILABLE, lamp=lamp)
    try:
        assert run.sent == []
        await run.lux(reading)
        assert run.sent == expected
    finally:
        await run.stop()


@SOURCES
async def test_brightness_changes_after_the_start_are_followed(
    hass, hass_storage, monkeypatch, source
) -> None:
    """Dark, bright, dark again: one call each, without any motion in between."""
    run = Restart(hass, source)
    await run.start(hass_storage, monkeypatch, lux=th.DARK)
    try:
        await run.lux(th.BRIGHT)
        assert th._area(hass).has_state("bright")
        await run.lux(th.DARK)
        assert th._area(hass).has_state("dark")
        assert run.sent == [
            "input_boolean.turn_on",
            "input_boolean.turn_off",
            "input_boolean.turn_on",
        ]
    finally:
        await run.stop()


@SOURCES
async def test_a_late_presence_sensor_meets_the_current_brightness(
    hass, hass_storage, monkeypatch, source
) -> None:
    """Presence unknown at the start: nothing happens until it is measured."""
    run = Restart(hass, source)
    await run.start(hass_storage, monkeypatch, lux=th.BRIGHT, motion=STATE_UNAVAILABLE)
    try:
        await run.motion(STATE_ON)
        assert run.sent == []
        await run.lux(th.DARK)
        assert run.sent == ["input_boolean.turn_on"]
    finally:
        await run.stop()


@SOURCES
async def test_a_manual_choice_after_the_start_survives_brightness_changes(
    hass, hass_storage, monkeypatch, source
) -> None:
    """A manual OFF holds although the Area gets bright and dark again."""
    run = Restart(hass, source)
    await run.start(hass_storage, monkeypatch, lux=th.DARK)
    try:
        user = await hass.auth.async_create_user("restart", group_ids=["system-admin"])
        await hass.services.async_call(
            "light",
            "turn_off",
            {"entity_id": th.LAMP},
            blocking=True,
            context=Context(user_id=user.id),
        )
        await hass.async_block_till_done()
        assert th._override(hass, th.GROUP)
        before = run.sent
        await run.lux(th.BRIGHT)
        await run.lux(th.DARK)
        assert th._override(hass, th.GROUP)
        assert run.sent == before
        assert hass.states.get(th.LAMP).state == STATE_OFF
    finally:
        await run.stop()


async def test_a_meta_claim_still_wins_over_a_new_area_reading(
    hass, monkeypatch
) -> None:
    """The Area sensor re-evaluates the Area, but a Meta Area OFF claim stays in force."""
    from tests import test_meta_light_hierarchy as meta

    original = meta._area_config
    sensors = {"Hall": "sensor.hall_lux"}

    def _with_area_sensor(area_id: str, name: str, *args: Any, **kwargs: Any) -> Any:
        config = original(area_id, name, *args, **kwargs)
        if name in sensors:
            config[CONF_AREA_ILLUMINANCE_SENSOR] = sensors[name]
        return config

    monkeypatch.setattr(meta, "_area_config", _with_area_sensor)
    hass.states.async_set("sensor.hall_lux", th.DARK, {"unit_of_measurement": "lx"})
    scene = await make_scene(hass, floor_off=["sleep"])
    await scene.sleep("hall")
    await meta._motion(hass, scene.motion["hall"], STATE_ON)
    await _reload(hass, scene.entry)
    scene.calls.clear()
    for reading in (th.BRIGHT, th.DARK):
        hass.states.async_set("sensor.hall_lux", reading, {"unit_of_measurement": "lx"})
        await hass.async_block_till_done()
    assert hass.data[_META_CONTROL].holders()
    assert not scene.on("hall")
    assert scene.sent("turn_on", "hall") == 0
    await hass.config_entries.async_unload(scene.entry.entry_id)
