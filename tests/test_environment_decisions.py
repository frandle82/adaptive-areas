"""Pure decision helpers of the Area Environment Engine."""

import dataclasses

import pytest

from custom_components.adaptive_areas.const import (
    AirCleaningRecommendation as Clean,
    AirExchangeSuitability as Exchange,
    HumidityState,
    PollutantState,
    VentilationDemand as Demand,
    VentilationStrategy as Strategy,
)
from custom_components.adaptive_areas.helpers.environment import AreaEnvironmentEngine

E = AreaEnvironmentEngine


@pytest.mark.parametrize(
    ("state", "pollutant", "exchange", "expected"),
    [
        (PollutantState.GOOD, "pm25", Exchange.FAVORABLE, Clean.NONE),
        (PollutantState.POOR, "unknown", Exchange.FAVORABLE, Clean.NONE),
        (PollutantState.UNKNOWN, "pm25", Exchange.FAVORABLE, Clean.UNKNOWN),
        (PollutantState.POOR, "pm25", Exchange.UNFAVORABLE, Clean.STRONGLY_RECOMMENDED),
        (PollutantState.POOR, "pm10", Exchange.FAVORABLE, Clean.RECOMMENDED),
        (PollutantState.POOR, "co2", Exchange.FAVORABLE, Clean.NOT_EFFECTIVE),
        (PollutantState.POOR, "radon", Exchange.FAVORABLE, Clean.UNKNOWN),
    ],
)
def test_air_cleaning_recommendation(state, pollutant, exchange, expected) -> None:
    """Recirculating cleaning helps particles only; unknown data stays unknown."""
    assert E._air_cleaning_recommendation(state, pollutant, exchange) == expected


@pytest.mark.parametrize(
    (
        "demand",
        "pollutant",
        "exchange",
        "humidity",
        "moisture",
        "mitigation",
        "expected",
    ),
    [
        (Demand.UNKNOWN, "co2", Exchange.FAVORABLE, False, "", False, Strategy.UNKNOWN),
        (
            Demand.NOT_REQUIRED,
            "co2",
            Exchange.FAVORABLE,
            False,
            "",
            False,
            Strategy.NONE,
        ),
        (
            Demand.URGENT,
            "co2",
            Exchange.FAVORABLE,
            True,
            "unfavorable",
            False,
            Strategy.AVOID_OUTDOOR_AIR,
        ),
        (Demand.URGENT, "co2", Exchange.ACCEPTABLE, False, "", False, Strategy.PASSIVE),
        (
            Demand.URGENT,
            "pm25",
            Exchange.HAZARDOUS,
            False,
            "",
            False,
            Strategy.AVOID_OUTDOOR_AIR,
        ),
        (
            Demand.URGENT,
            "voc",
            Exchange.UNFAVORABLE,
            False,
            "",
            False,
            Strategy.FILTERED_MECHANICAL,
        ),
        (Demand.URGENT, "co2", Exchange.UNKNOWN, False, "", False, Strategy.MECHANICAL),
        (Demand.URGENT, "voc", Exchange.UNKNOWN, False, "", False, Strategy.UNKNOWN),
    ],
)
def test_ventilation_strategy(
    demand, pollutant, exchange, humidity, moisture, mitigation, expected
) -> None:
    """The mitigation strategy never invents a demand and avoids bad outdoor air."""
    assert (
        E._ventilation_strategy(
            demand, pollutant, exchange, humidity, moisture, mitigation
        )
        == expected
    )


@pytest.mark.parametrize(
    ("indoor", "outdoor", "expected", "comparison"),
    [
        ({"pm25": 10.0}, {"pm25": 500.0}, Exchange.HAZARDOUS, "hazardous"),
        ({}, {"pm25": 20.0}, None, None),
        ({"pm25": 10.0}, {"pm25": 20.0}, Exchange.UNFAVORABLE, "worse"),
        ({"pm25": 20.0}, {"pm25": 10.0}, Exchange.FAVORABLE, "cleaner"),
        ({"pm25": 10.0}, {"pm25": 10.2}, Exchange.ACCEPTABLE, "comparable"),
    ],
)
def test_air_exchange_suitability(indoor, outdoor, expected, comparison) -> None:
    """Indoor and outdoor pollutants are compared conservatively."""
    result, comparisons, _reasons = E._air_exchange_suitability(indoor, outdoor)
    if expected is not None:
        assert result == expected
        assert comparisons["pm25"] == comparison
    else:
        assert comparisons["pm25"] in {"worse", "comparable"}


def test_humidity_bands_and_unknown() -> None:
    """Humidity is classified from the policy and unknown stays unknown."""
    assert E._humidity(None) == HumidityState.UNKNOWN
    assert E._humidity(5) == HumidityState.VERY_DRY
    assert E._humidity(35) in {HumidityState.DRY, HumidityState.NORMAL}
    assert E._humidity(100) == HumidityState.VERY_HIGH


def _engine(hass):
    from tests.test_environment import _area

    return AreaEnvironmentEngine(_area(hass), activate=False)


def test_unload_releases_timer_outdoor_listener_and_listeners(hass) -> None:
    """Unloading calls every remover once and clears all bounded state."""
    engine = _engine(hass)
    calls: list[str] = []
    engine._remove_evaluation_timer = lambda: calls.append("timer")
    engine._remove_outdoor_listener = lambda: calls.append("outdoor")
    engine._listeners.append(lambda: calls.append("listener"))
    engine.unload()
    assert calls == ["timer", "outdoor", "listener"]
    assert engine._remove_evaluation_timer is None
    assert engine._remove_outdoor_listener is None
    assert engine._listeners == []


def test_comfort_without_temperature_or_relevance(hass) -> None:
    """A missing temperature is unknown; irrelevant rooms are not applicable."""
    from custom_components.adaptive_areas.const import ComfortState

    engine = _engine(hass)
    assert engine._comfort(None, 50)[0] == ComfortState.UNKNOWN
    engine.thermal_profile = dataclasses.replace(
        engine.thermal_profile, comfort_relevant=False
    )
    assert engine._comfort(20, 50)[0] == ComfortState.NOT_APPLICABLE
    assert (
        engine._cooling_recommendation(
            30, ComfortState.HOT, 20, None, None, Exchange.FAVORABLE
        )[0].value
        == "not_required"
    )


def test_cooling_recommendation_paths(hass) -> None:
    """Cooling advice never recommends unavailable options and flags moist outdoor air."""
    from custom_components.adaptive_areas.const import ComfortState, CoolingState

    engine = _engine(hass)
    ok = Exchange.FAVORABLE
    assert (
        engine._cooling_recommendation(None, ComfortState.HOT, 20, None, None, ok)[0]
        == CoolingState.UNKNOWN
    )
    assert (
        engine._cooling_recommendation(
            25, ComfortState.COMFORTABLE, 20, None, None, ok
        )[0]
        == CoolingState.NOT_REQUIRED
    )
    assert engine._cooling_recommendation(
        30, ComfortState.HOT, None, None, None, ok
    ) == (
        CoolingState.UNKNOWN,
        ["room_too_warm"],
    )
    # without windows: active cooling only
    state, reasons = engine._cooling_recommendation(
        30, ComfortState.HOT, 20, None, None, ok
    )
    assert state == CoolingState.ACTIVE_RECOMMENDED
    # with a window and cooler, drier air: passive
    engine._window_ids = ["binary_sensor.window"]
    state, reasons = engine._cooling_recommendation(
        30, ComfortState.HOT, 20, 60.0, 40.0, ok
    )
    assert state == CoolingState.PASSIVE_RECOMMENDED
    # outdoor enthalpy not lower than indoor: moisture penalty, active cooling
    state, reasons = engine._cooling_recommendation(
        30, ComfortState.HOT, 20, 50.0, 55.0, ok
    )
    assert state == CoolingState.ACTIVE_RECOMMENDED
    assert "outdoor_air_moisture_penalty" in reasons
    # polluted outdoor air: pollution penalty
    state, reasons = engine._cooling_recommendation(
        30, ComfortState.HOT, 20, None, None, Exchange.UNFAVORABLE
    )
    assert "air_exchange_unfavorable" in reasons


def test_manual_reference_only_applies_to_manual_rooms(hass) -> None:
    """The restored manual reference is ignored for non-manual room categories."""
    engine = _engine(hass)
    before = engine.comfort_min
    engine.set_manual_reference_temperature(30.0)
    assert engine.comfort_min == before


def test_humidity_very_high_band() -> None:
    """Values above the very-high threshold are very high, below are high."""
    assert E._humidity(85) in {HumidityState.HIGH, HumidityState.VERY_HIGH}
    assert E._humidity(99) == HumidityState.VERY_HIGH
    assert E._humidity(70) in {HumidityState.ELEVATED, HumidityState.HIGH}
