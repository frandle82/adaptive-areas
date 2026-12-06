"""Edge paths of the Area Environment Engine: invalid input, repeats, ignored sources."""

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    STATE_UNAVAILABLE,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_ROOM_CATEGORY,
    DEFAULT_ROOM_CATEGORY,
    RoomCategory,
)
from custom_components.adaptive_areas.helpers.environment import AreaEnvironmentEngine

from tests.test_environment import _area, _sensor


def test_invalid_room_category_falls_back_to_default(hass: HomeAssistant) -> None:
    """An unknown stored room category never raises; the default applies."""
    area = _area(hass, {CONF_ROOM_CATEGORY: "not-a-category"})
    engine = AreaEnvironmentEngine(area)
    assert engine.room_category == RoomCategory(DEFAULT_ROOM_CATEGORY)


def test_activate_is_idempotent(hass: HomeAssistant) -> None:
    """A second activation does not register listeners again."""
    area = _area(hass)
    engine = AreaEnvironmentEngine(area, activate=False)
    engine.async_activate()
    listeners = (
        list(engine._unsubscribers) if hasattr(engine, "_unsubscribers") else None
    )
    engine.async_activate()
    if listeners is not None:
        assert len(engine._unsubscribers) == len(listeners)
    assert engine._activated is True


def test_area_state_change_of_other_area_is_ignored(hass: HomeAssistant) -> None:
    """Only state changes of the engine's own Area trigger an evaluation."""
    area = _area(hass)
    engine = AreaEnvironmentEngine(area, activate=False)
    called: list[bool] = []
    engine._schedule_evaluation = lambda *a, **k: called.append(True)  # type: ignore[method-assign]
    engine._area_state_changed("other-area", ([], []))
    assert called == []
    engine._area_state_changed(area.id, ([], []))
    assert called == [True]


def test_non_exterior_area_type_change_does_not_refresh(hass: HomeAssistant) -> None:
    """Loading a non-exterior Area leaves the outdoor listener untouched."""
    area = _area(hass)
    engine = AreaEnvironmentEngine(area, activate=False)
    refreshed: list[bool] = []
    engine._refresh_outdoor_listener = lambda: refreshed.append(True)  # type: ignore[method-assign]
    engine._schedule_evaluation = lambda *a, **k: None  # type: ignore[method-assign]
    engine._area_loaded("interior", None, "x")
    assert refreshed == []


def test_refresh_outdoor_listener_replaces_previous(hass: HomeAssistant) -> None:
    """Refreshing removes the previous outdoor listener exactly once."""
    area = _area(hass)
    engine = AreaEnvironmentEngine(area, activate=False)
    removed: list[bool] = []
    engine._remove_outdoor_listener = lambda: removed.append(True)
    engine._refresh_outdoor_listener()
    assert removed == [True]


def test_pollutant_value_rejects_unavailable_and_wrong_class(
    hass: HomeAssistant,
) -> None:
    """Unavailable, misclassified and non-numeric pollutant states are ignored with a reason."""
    area = _area(hass)
    engine = AreaEnvironmentEngine(area, activate=False)

    assert engine._pollutant_value("sensor.missing", SensorDeviceClass.PM25) == (
        None,
        "unavailable",
    )
    hass.states.async_set("sensor.pm", STATE_UNAVAILABLE)
    assert engine._pollutant_value("sensor.pm", SensorDeviceClass.PM25) == (
        None,
        "unavailable",
    )
    hass.states.async_set("sensor.pm", "5", {ATTR_DEVICE_CLASS: SensorDeviceClass.PM10})
    assert engine._pollutant_value("sensor.pm", SensorDeviceClass.PM25) == (
        None,
        "invalid_device_class",
    )
    hass.states.async_set(
        "sensor.pm", "abc", {ATTR_DEVICE_CLASS: SensorDeviceClass.PM25}
    )
    assert engine._pollutant_value("sensor.pm", SensorDeviceClass.PM25) == (
        None,
        "invalid_value",
    )


def test_unreadable_temperature_source_stays_unknown(hass: HomeAssistant) -> None:
    """A non-numeric primary temperature is never guessed."""
    area = _area(hass)
    _sensor(
        hass,
        area,
        "sensor.room_temperature",
        "warm",
        SensorDeviceClass.TEMPERATURE,
        UnitOfTemperature.CELSIUS,
    )
    engine = AreaEnvironmentEngine(area)
    assert engine.assessment.get("temperature") is None
