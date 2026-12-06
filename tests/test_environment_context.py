"""Decision context of the Area Environment Engine for synthetic assessments."""

from __future__ import annotations

import pytest

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    AirExchangeSuitability,
    AirQualityState,
    ComfortState,
    CoolingState,
    MouldRiskState,
    VentilationActivity,
    VentilationDemand,
    WindowRecommendation,
)
from custom_components.adaptive_areas.helpers.environment import AreaEnvironmentEngine

from tests.test_environment import _area


def _base() -> dict:
    return {
        "air_quality": AirQualityState.GOOD,
        "ventilation_demand": VentilationDemand.NOT_REQUIRED,
        "ventilation_activity": VentilationActivity.INACTIVE,
        "health_alert": False,
        "window_recommendation": WindowRecommendation.NONE,
        "air_exchange_suitability": AirExchangeSuitability.UNKNOWN,
        "mould_risk": MouldRiskState.LOW,
        "comfort": ComfortState.COMFORTABLE,
        "cooling": CoolingState.UNKNOWN,
        "capabilities": {"temperature": True, "humidity": True, "air_quality": True},
        "indoor_reason_codes": [],
        "mitigation_reason_codes": [],
        "reason_codes": [],
        "window_open": False,
    }


CASES = [
    ({"health_alert": True}, "health_alert"),
    (
        {
            "air_quality": AirQualityState.CRITICAL,
            "indoor_reason_codes": ["very_high_co2"],
        },
        "air_quality_critical",
    ),
    (
        {
            "air_quality": AirQualityState.CRITICAL,
            "indoor_reason_codes": ["very_high_co2"],
            "ventilation_activity": VentilationActivity.VENTILATING,
        },
        "ventilation_continue_urgent",
    ),
    (
        {"air_quality": AirQualityState.CRITICAL, "indoor_reason_codes": ["high_pm25"]},
        "air_quality_critical",
    ),
    (
        {"air_quality": AirQualityState.POOR, "indoor_reason_codes": ["high_co2"]},
        "air_quality_poor",
    ),
    (
        {
            "air_quality": AirQualityState.POOR,
            "indoor_reason_codes": ["high_co2"],
            "ventilation_activity": VentilationActivity.VENTILATING,
        },
        "ventilation_continue",
    ),
    (
        {"air_quality": AirQualityState.POOR, "indoor_reason_codes": ["high_pm10"]},
        "air_quality_poor",
    ),
    ({"ventilation_demand": VentilationDemand.URGENT}, "ventilation_urgent"),
    (
        {
            "ventilation_demand": VentilationDemand.URGENT,
            "ventilation_activity": VentilationActivity.VENTILATING,
        },
        "ventilation_continue_urgent",
    ),
    ({"ventilation_demand": VentilationDemand.REQUIRED}, "ventilation_required"),
    (
        {
            "ventilation_demand": VentilationDemand.REQUIRED,
            "ventilation_activity": VentilationActivity.VENTILATING,
        },
        "ventilation_continue",
    ),
    ({"mould_risk": MouldRiskState.HIGH}, "mould_risk_high"),
    ({"ventilation_demand": VentilationDemand.RECOMMENDED}, "ventilation_recommended"),
    (
        {
            "ventilation_demand": VentilationDemand.RECOMMENDED,
            "ventilation_activity": VentilationActivity.VENTILATING,
        },
        "ventilation_continue",
    ),
    ({"indoor_reason_codes": ["high_co_current"]}, "air_quality_provisional"),
    (
        {
            "indoor_reason_codes": [
                "primary_temperature_sensor_unavailable",
                "primary_humidity_sensor_unavailable",
            ]
        },
        "primary_climate_sources_missing",
    ),
    (
        {"indoor_reason_codes": ["primary_temperature_sensor_not_configured"]},
        "primary_temperature_sensor_not_configured",
    ),
    (
        {"indoor_reason_codes": ["primary_temperature_sensor_unavailable"]},
        "primary_temperature_sensor_unavailable",
    ),
    (
        {"indoor_reason_codes": ["primary_humidity_sensor_not_configured"]},
        "primary_humidity_sensor_not_configured",
    ),
    (
        {"indoor_reason_codes": ["primary_humidity_sensor_unavailable"]},
        "primary_humidity_sensor_unavailable",
    ),
    ({"indoor_reason_codes": ["prolonged_high_humidity"]}, "humidity_persistent"),
    ({"window_recommendation": WindowRecommendation.OPEN}, "window_open"),
    (
        {"comfort": ComfortState.HOT, "cooling": CoolingState.PASSIVE_RECOMMENDED},
        "thermal_discomfort",
    ),
    (
        {"comfort": ComfortState.VERY_HOT, "cooling": CoolingState.ACTIVE_RECOMMENDED},
        "thermal_discomfort",
    ),
    ({"comfort": ComfortState.HOT}, "thermal_discomfort"),
    ({}, "environment_good"),
    ({"capabilities": {"temperature": True}}, "environment_partial"),
    (
        {
            "window_recommendation": WindowRecommendation.KEEP_CLOSED,
            "mitigation_reason_codes": ["outdoor_air_polluted"],
        },
        "window_keep_closed_pollution",
    ),
    (
        {
            "window_recommendation": WindowRecommendation.KEEP_CLOSED,
            "mitigation_reason_codes": ["outdoor_air_more_humid"],
        },
        "window_keep_closed_humidity",
    ),
    (
        {
            "window_recommendation": WindowRecommendation.KEEP_CLOSED,
            "mitigation_reason_codes": ["outdoor_air_warmer"],
        },
        "window_keep_closed_temperature",
    ),
    (
        {
            "window_recommendation": WindowRecommendation.KEEP_CLOSED,
            "air_exchange_suitability": AirExchangeSuitability.HAZARDOUS,
        },
        "window_keep_closed_hazardous",
    ),
    ({"window_recommendation": WindowRecommendation.KEEP_CLOSED}, "window_keep_closed"),
]


@pytest.mark.parametrize("language", ["en", "de"])
@pytest.mark.parametrize(("overrides", "expected"), CASES)
def test_context_decision(
    hass: HomeAssistant, language: str, overrides: dict, expected: str
) -> None:
    """Each assessment shape yields one deterministic decision key and text."""
    hass.config.language = language
    engine = AreaEnvironmentEngine(_area(hass), activate=False)
    assessment = {**_base(), **overrides}

    decision, message = engine._context(assessment)

    assert decision == expected
    assert message
