"""Energy aggregate: unreadable sources are skipped, resets and restores never guess."""

from types import SimpleNamespace

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant

from custom_components.adaptive_areas.sensor.base import AreaEnergyAggregateSensor

from tests.test_environment import _area


def _sensor(hass: HomeAssistant, entity_ids: list[str]) -> AreaEnergyAggregateSensor:
    sensor = AreaEnergyAggregateSensor(_area(hass), "energy", entity_ids, "kWh")
    sensor.hass = hass
    return sensor


def _state(value: str, unit: str | None = "kWh"):
    attributes = {"unit_of_measurement": unit} if unit else {}
    return SimpleNamespace(state=value, attributes=attributes)


def test_normalize_state_rejects_unreadable_sources(hass: HomeAssistant) -> None:
    """Missing, unavailable, non-numeric, infinite and unit-less values are ignored."""
    sensor = _sensor(hass, ["sensor.a"])
    assert sensor._normalize_state(None) is None
    assert sensor._normalize_state(_state(STATE_UNKNOWN)) is None
    assert sensor._normalize_state(_state(STATE_UNAVAILABLE)) is None
    assert sensor._normalize_state(_state("abc")) is None
    assert sensor._normalize_state(_state("inf")) is None
    assert sensor._normalize_state(_state("5", None)) is None
    assert sensor._normalize_state(_state("5", "bogus")) is None
    assert sensor._normalize_state(_state("2", "Wh")) == 0.002
    assert sensor._normalize_state(_state("2", "kWh")) == 2.0


def test_source_changes_before_init_or_for_foreign_entities_are_ignored(
    hass: HomeAssistant,
) -> None:
    """Events only count once initialised and only for configured sources."""
    sensor = _sensor(hass, ["sensor.a"])
    sensor._publish = lambda: None  # type: ignore[method-assign]
    event = Event("state_changed", {"entity_id": "sensor.a", "new_state": _state("3")})
    sensor._source_changed(event)
    assert sensor._source_values == {}

    sensor._initialized = True
    sensor._source_changed(
        Event("state_changed", {"entity_id": "sensor.other", "new_state": _state("3")})
    )
    assert sensor._source_values == {}
    # an unreadable new state publishes without changing the total
    sensor._source_changed(
        Event("state_changed", {"entity_id": "sensor.a", "new_state": _state("abc")})
    )
    assert sensor._aggregate_total == 0.0


def test_apply_value_counts_increase_reset_and_ignores_equal(
    hass: HomeAssistant,
) -> None:
    """A reset adds the new value; an equal value changes nothing."""
    sensor = _sensor(hass, ["sensor.a"])
    assert sensor._apply_value("sensor.a", 10.0) is True
    assert sensor._apply_value("sensor.a", 10.0) is False
    assert sensor._apply_value("sensor.a", 12.0) is True
    assert sensor._aggregate_total == 2.0
    assert sensor._apply_value("sensor.a", 1.0) is True
    assert sensor._reset_count == 1
    assert sensor._aggregate_total == 3.0


def test_process_current_states_skips_unreadable_sources(hass: HomeAssistant) -> None:
    """Sources without a readable state are skipped when reconciling."""
    sensor = _sensor(hass, ["sensor.a", "sensor.b"])
    hass.states.async_set("sensor.a", "4", {"unit_of_measurement": "kWh"})
    sensor._process_current_states(initializing=True)
    assert sensor._source_values == {"sensor.a": 4.0}
