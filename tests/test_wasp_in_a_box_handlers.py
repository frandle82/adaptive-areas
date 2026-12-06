"""Wasp in a Box event handlers: no-op events, delayed box changes and the wasp timeout."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.binary_sensor.wasp_in_a_box import (
    ATTR_BOX,
    ATTR_WASP,
    AreaWaspInABoxBinarySensor,
)

from tests.test_environment import _area


def _sensor(hass: HomeAssistant, *, delay: int = 0) -> AreaWaspInABoxBinarySensor:
    sensor = AreaWaspInABoxBinarySensor(_area(hass))
    sensor.hass = hass
    sensor._delay = delay
    sensor.schedule_update_ha_state = MagicMock()  # type: ignore[method-assign]
    return sensor


def _event(old: str | None, new: str | None) -> SimpleNamespace:
    def state(value):
        return None if value is None else SimpleNamespace(state=value)

    return SimpleNamespace(data={"old_state": state(old), "new_state": state(new)})


async def test_wasp_events_without_a_real_change_are_ignored(
    hass: HomeAssistant,
) -> None:
    """Initial reports and repeated states never run the logic."""
    sensor = _sensor(hass)
    sensor.wasp_in_a_box = MagicMock()  # type: ignore[method-assign]
    await sensor._async_wasp_sensor_state_change(_event(None, "on"))
    await sensor._async_wasp_sensor_state_change(_event("on", None))
    await sensor._async_wasp_sensor_state_change(_event("on", "on"))
    sensor.wasp_in_a_box.assert_not_called()
    await sensor._async_wasp_sensor_state_change(_event("off", "on"))
    sensor.wasp_in_a_box.assert_called_once_with(wasp_state="on")


async def test_box_events_without_a_real_change_are_ignored(
    hass: HomeAssistant,
) -> None:
    """The same filter applies to box sensors."""
    sensor = _sensor(hass)
    sensor.wasp_in_a_box = MagicMock()  # type: ignore[method-assign]
    await sensor._async_box_sensor_state_change(_event(None, "on"))
    await sensor._async_box_sensor_state_change(_event("on", None))
    await sensor._async_box_sensor_state_change(_event("off", "off"))
    sensor.wasp_in_a_box.assert_not_called()
    await sensor._async_box_sensor_state_change(_event("off", "on"))
    sensor.wasp_in_a_box.assert_called_once_with(box_state="on")


async def test_box_change_with_delay_clears_wasp_and_schedules_logic(
    hass: HomeAssistant,
) -> None:
    """With a delay the wasp is cleared first and the logic runs later."""
    sensor = _sensor(hass, delay=5)
    sensor.wasp = True
    sensor._wasp_timer = MagicMock()
    scheduled: list[tuple] = []
    sensor.hass = SimpleNamespace(
        loop=SimpleNamespace(call_later=lambda *a: scheduled.append(a))
    )
    await sensor._async_box_sensor_state_change(_event("off", "on"))

    assert sensor.wasp is False
    assert sensor._attr_is_on is False
    assert sensor._attr_extra_state_attributes[ATTR_BOX] == "on"
    assert sensor._attr_extra_state_attributes[ATTR_WASP] == "off"
    sensor._wasp_timer.cancel.assert_called_once()
    assert scheduled[0][0] == 5
    assert scheduled[0][2:] == (None, "on")


async def test_logic_reads_current_sensor_states_and_starts_timeout(
    hass: HomeAssistant,
) -> None:
    """A wasp that left an empty box is forgotten after the timeout; a box stops it."""
    sensor = _sensor(hass)
    sensor._wasp_timer = MagicMock()
    sensor._wasp_sensors = ["binary_sensor.wasp", "binary_sensor.gone"]
    sensor._box_sensors = ["binary_sensor.box", "binary_sensor.gone"]
    hass.states.async_set("binary_sensor.wasp", "on")
    hass.states.async_set("binary_sensor.box", "off")

    sensor.wasp_in_a_box()
    assert sensor.wasp is True
    sensor._wasp_timer.cancel.assert_called_once()

    hass.states.async_set("binary_sensor.wasp", "off")
    sensor.wasp_in_a_box()
    sensor._wasp_timer.start.assert_called_once()
    assert sensor._attr_is_on is True

    hass.states.async_set("binary_sensor.box", "on")
    sensor.wasp_in_a_box()
    assert sensor.wasp is False
    assert sensor._attr_extra_state_attributes[ATTR_BOX] == "on"
