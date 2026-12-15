"""Capability-aware, deterministic Area Environment evaluation."""

from collections import deque
from collections.abc import Callable, Collection
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import math
from statistics import mean
from typing import TYPE_CHECKING, Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfDensity,
    UnitOfRatio,
    UnitOfTemperature,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_registry import async_get as async_get_entity_registry
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util.unit_conversion import (
    MassVolumeConcentrationConverter,
    TemperatureConverter,
    UnitlessRatioConverter,
)

from custom_components.adaptive_areas.helpers.entity_identity import (
    registered_generated_entity_id,
)
from custom_components.adaptive_areas.const import (
    AdaptiveAreasFeatureInfoHealth,
    AREA_TYPE_EXTERIOR,
    CONF_AREA_HUMIDITY_SENSOR,
    CONF_AREA_TEMPERATURE_SENSOR,
    CONF_ENABLED_FEATURES,
    CONF_ENVIRONMENT_HUMIDITY_DURATION,
    CONF_ENVIRONMENT_OUTDOOR_HUMIDITY,
    CONF_ENVIRONMENT_OUTDOOR_TEMPERATURE,
    CONF_ENVIRONMENT_PASSIVE_COOLING_DELTA,
    CONF_ENVIRONMENT_SURFACE_TEMPERATURE,
    CONF_ENVIRONMENT_WINDOWS,
    CONF_FEATURE_HEALTH,
    CONF_FEATURE_ENVIRONMENT,
    CONF_EXCLUDE_ENTITIES,
    CONF_ROOM_CATEGORY,
    DEFAULT_ENVIRONMENT_HUMIDITY_DURATION,
    DEFAULT_ENVIRONMENT_PASSIVE_COOLING_DELTA,
    DEFAULT_ROOM_CATEGORY,
    DOMAIN,
    AdaptiveAreasEvents,
    AirCleaningRecommendation,
    AirExchangeSuitability,
    AirQualityState,
    CirculationFanRequest,
    CombinedComfortState,
    ComfortState,
    CoolingState,
    EnvironmentState,
    HumidityState,
    MouldRiskState,
    PollutantState,
    RoomCategory,
    VentilationActivity,
    VentilationDemand,
    VentilationFanRequest,
    VentilationStrategy,
    WindowRecommendation,
)
from custom_components.adaptive_areas.helpers.sources import (
    area_absence_unconfirmed,
    area_entity_ids,
    current_area_entity_ids,
    entity_device_class,
)

if TYPE_CHECKING:
    from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
MICROGRAMS_PER_CUBIC_METER = UnitOfDensity.MICROGRAMS_PER_CUBIC_METER
MILLIGRAMS_PER_CUBIC_METER = UnitOfDensity.MILLIGRAMS_PER_CUBIC_METER
PARTS_PER_MILLION = "ppm"
POLLUTANT_UNIT_ALIASES = {
    "ppm": UnitOfRatio.PARTS_PER_MILLION,
    "ppb": UnitOfRatio.PARTS_PER_BILLION,
    "μg/m3": UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
    "ug/m3": UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
    "mg/m3": UnitOfDensity.MILLIGRAMS_PER_CUBIC_METER,
    "g/m3": UnitOfDensity.GRAMS_PER_CUBIC_METER,
}
POLLUTANT_SUPPORTED_UNITS: dict[SensorDeviceClass, tuple[str | None, ...]] = {
    SensorDeviceClass.AQI: (None,),
    SensorDeviceClass.CO2: (UnitOfRatio.PARTS_PER_MILLION,),
    SensorDeviceClass.CO: (
        UnitOfRatio.PARTS_PER_BILLION,
        UnitOfRatio.PARTS_PER_MILLION,
        UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
        UnitOfDensity.MILLIGRAMS_PER_CUBIC_METER,
    ),
    SensorDeviceClass.NITROGEN_DIOXIDE: (
        UnitOfRatio.PARTS_PER_BILLION,
        UnitOfRatio.PARTS_PER_MILLION,
        UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
    ),
    SensorDeviceClass.OZONE: (
        UnitOfRatio.PARTS_PER_BILLION,
        UnitOfRatio.PARTS_PER_MILLION,
        UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
    ),
    SensorDeviceClass.PM1: (UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,),
    SensorDeviceClass.PM25: (UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,),
    SensorDeviceClass.PM10: (UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,),
    SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS: (
        UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
        UnitOfDensity.MILLIGRAMS_PER_CUBIC_METER,
    ),
    SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS_PARTS: (
        UnitOfRatio.PARTS_PER_MILLION,
        UnitOfRatio.PARTS_PER_BILLION,
    ),
}
POLLUTANT_MOLAR_MASS_G_PER_MOL = {
    SensorDeviceClass.CO: 28.01,
    SensorDeviceClass.NITROGEN_DIOXIDE: 46.0055,
    SensorDeviceClass.OZONE: 47.9982,
}
STANDARD_MOLAR_VOLUME_L_PER_MOL = 24.45


@dataclass(frozen=True)
class EvaluationBand:
    """One maintainable operational evaluation matrix row."""

    degraded: float
    poor: float
    critical: float
    unit: str | None
    basis: str


@dataclass(frozen=True)
class ComfortPolicy:
    """Category-reference offsets and anti-flap tolerance."""

    cold_offset: float = -2.0
    warm_offset: float = 2.0
    hot_offset: float = 5.0
    hysteresis: float = 0.3
    basis: str = "Adaptive Areas operational offsets around UBA room references"


@dataclass(frozen=True)
class ThermalProfile:
    """Room-category thermal reference; not a universal comfort standard."""

    reference: float | None
    comfort_relevant: bool
    activity: str
    basis: str = "UBA room-temperature references; AA operational offsets"


@dataclass(frozen=True)
class HumidityPolicy:
    """Operational indoor-moisture bands."""

    very_dry: float = 35.0
    dry: float = 40.0
    normal: float = 60.0
    warning: float = 65.0
    very_high: float = 75.0
    rapid_rise: float = 15.0
    rapid_window_seconds: int = 300
    basis: str = "UBA long-term 65–70% RH guidance; AA operational bands"


@dataclass(frozen=True)
class MouldPolicy:
    """Conservative moisture-persistence indicator policy."""

    elevated_seconds: int = 6 * 60 * 60
    high_seconds: int = 24 * 60 * 60
    surface_warning: float = 80.0
    room_warning: float = 65.0
    basis: str = "UBA 80% surface-RH / 65–70% room-RH guidance; AA persistence"


@dataclass(frozen=True)
class VentilationPolicy:
    """Indoor CO2 ventilation bands and clearing hysteresis."""

    recommended: float = 1000.0
    urgent: float = 2000.0
    clear: float = 850.0
    basis: str = "UBA indoor CO2 hygiene bands"


# Central policies keep every operational boundary and its provenance reviewable.
COMFORT_POLICY = ComfortPolicy()
HUMIDITY_POLICY = HumidityPolicy()
MOULD_POLICY = MouldPolicy()
VENTILATION_POLICY = VentilationPolicy()

THERMAL_PROFILES: dict[RoomCategory, ThermalProfile] = {
    RoomCategory.LIVING_SEDENTARY: ThermalProfile(
        20.0, True, "sedentary", "UBA living-room reference"
    ),
    RoomCategory.SLEEPING_REST: ThermalProfile(
        17.0, True, "resting", "UBA bedroom reference"
    ),
    RoomCategory.HYGIENE_WET: ThermalProfile(
        23.0, True, "hygiene_wet", "Adaptive Areas operational reference"
    ),
    RoomCategory.ACTIVE_DOMESTIC: ThermalProfile(
        18.0,
        True,
        "active_domestic",
        "UBA kitchen reference; Adaptive Areas operational category mapping",
    ),
    RoomCategory.CIRCULATION_TRANSIENT: ThermalProfile(
        15.0, True, "transient", "UBA hallway reference"
    ),
    RoomCategory.SERVICE_STORAGE: ThermalProfile(
        None, False, "service_storage", "Adaptive Areas operational reference"
    ),
    RoomCategory.UNCONDITIONED: ThermalProfile(
        None, False, "unconditioned", "Adaptive Areas operational reference"
    ),
    RoomCategory.MANUAL: ThermalProfile(
        20.0, True, "manual", "User-configured operational reference"
    ),
}


# The first PM, CO, NO2, and ozone boundary uses the scientific averaging period
# named in ``basis``. The higher boundaries are Adaptive Areas operational policy;
# in particular, CO's 10 mg/m3 boundary is not presented as the separate WHO 8-hour
# guideline even though it has the same numerical value.
AIR_QUALITY_MATRIX: dict[SensorDeviceClass, EvaluationBand] = {
    SensorDeviceClass.CO2: EvaluationBand(1000, 2000, 2000, PARTS_PER_MILLION, "UBA"),
    SensorDeviceClass.PM25: EvaluationBand(
        15, 37.5, 75, MICROGRAMS_PER_CUBIC_METER, "WHO-24h"
    ),
    SensorDeviceClass.PM10: EvaluationBand(
        45, 75, 150, MICROGRAMS_PER_CUBIC_METER, "WHO-24h"
    ),
    SensorDeviceClass.CO: EvaluationBand(
        4, 7, 10, MILLIGRAMS_PER_CUBIC_METER, "WHO-24h"
    ),
    SensorDeviceClass.NITROGEN_DIOXIDE: EvaluationBand(
        25, 50, 100, MICROGRAMS_PER_CUBIC_METER, "WHO-24h"
    ),
    SensorDeviceClass.OZONE: EvaluationBand(
        100, 160, 240, MICROGRAMS_PER_CUBIC_METER, "WHO-8h"
    ),
    SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS: EvaluationBand(
        950, 950, 950, MICROGRAMS_PER_CUBIC_METER, "UBA-TVOC-precaution"
    ),
}

ROLLING_DEVICE_CLASSES = (
    SensorDeviceClass.PM25,
    SensorDeviceClass.PM10,
    SensorDeviceClass.CO,
    SensorDeviceClass.NITROGEN_DIOXIDE,
    SensorDeviceClass.OZONE,
)
ROLLING_WINDOW = timedelta(hours=24)
ROLLING_MIN_COVERAGE = timedelta(hours=18)
OZONE_ROLLING_WINDOW = timedelta(hours=8)
OZONE_MIN_COVERAGE = timedelta(hours=6)

POLLUTANT_NAMES = {
    SensorDeviceClass.CO2: "co2",
    SensorDeviceClass.PM25: "pm25",
    SensorDeviceClass.PM10: "pm10",
    SensorDeviceClass.CO: "co",
    SensorDeviceClass.NITROGEN_DIOXIDE: "no2",
    SensorDeviceClass.OZONE: "ozone",
    SensorDeviceClass.PM1: "pm1",
    SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS: "voc",
    SensorDeviceClass.AQI: "aqi",
    SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS_PARTS: "voc_parts",
}


def get_environment_source_capabilities(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    area_config: dict[str, Any] | None = None,
) -> list[str]:
    """Return stable measurement capabilities without requiring live values.

    `area_config` is one Area of a container entry; without it the entry is the Area.
    """
    config = (
        dict(area_config)
        if area_config is not None
        else {**config_entry.data, **config_entry.options}
    )
    features = config.get(CONF_ENABLED_FEATURES, {})
    feature_config = (
        features.get(CONF_FEATURE_ENVIRONMENT, {}) if isinstance(features, dict) else {}
    )
    if isinstance(feature_config, dict):
        for key, value in feature_config.items():
            config.setdefault(key, value)

    entity_registry = async_get_entity_registry(hass)

    def _existing_sensor(entity_id: Any) -> bool:
        return bool(
            isinstance(entity_id, str)
            and entity_id.startswith("sensor.")
            and (
                hass.states.get(entity_id) is not None
                or entity_registry.async_get(entity_id) is not None
            )
        )

    candidates = area_entity_ids(hass, config_entry, config, domain="sensor")
    excluded = set(config.get(CONF_EXCLUDE_ENTITIES, []))
    dedicated = {
        config.get(CONF_ENVIRONMENT_OUTDOOR_TEMPERATURE),
        config.get(CONF_ENVIRONMENT_OUTDOOR_HUMIDITY),
        config.get(CONF_ENVIRONMENT_SURFACE_TEMPERATURE),
    }
    candidates -= excluded | dedicated
    device_classes: dict[str, list[str]] = {}
    for entity_id in sorted(candidates):
        device_class = entity_device_class(hass, entity_id)
        if device_class is not None:
            device_classes.setdefault(device_class, []).append(entity_id)

    capabilities: set[str] = set()
    for config_key, device_class, capability in (
        (CONF_AREA_TEMPERATURE_SENSOR, SensorDeviceClass.TEMPERATURE, "temperature"),
        (CONF_AREA_HUMIDITY_SENSOR, SensorDeviceClass.HUMIDITY, "humidity"),
    ):
        configured = config.get(config_key)
        if _existing_sensor(configured) or (
            not configured and len(device_classes.get(str(device_class), [])) == 1
        ):
            capabilities.add(capability)

    pollutants = {
        name
        for device_class, name in POLLUTANT_NAMES.items()
        if device_classes.get(str(device_class))
    }
    capabilities.update(pollutants)
    if pollutants:
        capabilities.add("air_quality")
    return sorted(capabilities)


AIR_QUALITY_RANK = {
    AirQualityState.UNKNOWN: 0,
    AirQualityState.GOOD: 1,
    AirQualityState.DEGRADED: 2,
    AirQualityState.POOR: 3,
    AirQualityState.CRITICAL: 4,
}

POLLUTANT_STATE_BY_AIR_QUALITY = {
    AirQualityState.UNKNOWN: PollutantState.UNKNOWN,
    AirQualityState.GOOD: PollutantState.GOOD,
    AirQualityState.DEGRADED: PollutantState.ELEVATED,
    AirQualityState.POOR: PollutantState.POOR,
    AirQualityState.CRITICAL: PollutantState.CRITICAL,
}

DOMINANT_POLLUTANT_ORDER = (
    "co2",
    "pm25",
    "pm10",
    "co",
    "no2",
    "ozone",
    "voc",
)

CONTEXT: dict[str, dict[str, str]] = {
    "en": {
        "air_critical": "Air quality is critical: {reason}.",
        "air_co2_critical": "Indoor CO₂ is very high. Air exchange is urgently required.",
        "air_co2_poor": "Indoor CO₂ is significantly elevated. Air exchange is required.",
        "health_alert": "An Area health sensor reports a hazard. Address that warning first.",
        "air_poor": "Air quality is poor: {reason}.",
        "air_provisional": "The current measurement indicates elevated pollution: {reason}. The time-based assessment remains provisional until enough history is available.",
        "ventilation_urgent": "{reason}. Air exchange is urgently required.",
        "ventilation_required": "{reason}. Air exchange is required.",
        "ventilation_recommended": "{reason}. Air exchange is recommended.",
        "ventilation_continue": "Continue ventilating: {reason}.",
        "ventilation_continue_urgent": "Continue ventilating immediately: {reason}.",
        "ventilation_stop": "Stop ventilating and close the window: air exchange with outdoors is currently unfavorable.",
        "ventilation_stop_pollution": "Stop ventilating and close the window: outdoor air has become more polluted than indoor air.",
        "ventilation_stop_hazardous": "Stop ventilating immediately and close the window: outdoor air is currently heavily polluted.",
        "ventilation_stop_humidity": "Stop ventilating and close the window: outdoor air is currently unfavorable for reducing moisture.",
        "ventilation_stop_temperature": "Close the window: outdoor air has become warmer and would heat the Area further.",
        "mould_high": "Mould risk is high because moisture has persisted. This is a risk indicator, not mould detection.",
        "humidity_high": "Ventilation recommended: humidity has remained high.",
        "thermal_hot": "Room feels very warm. {cooling}",
        "window_open": "Open the window: air exchange is currently advisable.",
        "window_close": "Stop ventilating and close the window: ventilation is no longer required.",
        "window_keep_closed": "Do not ventilate: air exchange with outdoors is currently unfavorable.",
        "window_keep_closed_pollution": "Keep the window closed: outdoor air is currently more polluted than indoor air.",
        "window_keep_closed_hazardous": "Keep the window closed: outdoor air is currently heavily polluted.",
        "window_keep_closed_humidity": "Do not ventilate: outdoor air is currently more humid and would not help reduce moisture.",
        "window_keep_closed_temperature": "Keep the window closed: outdoor air is warmer and would heat the Area further.",
        "clean_postpone": "Postpone cleaning: room is currently occupied.",
        "clean_preferred": "Room had high recent use and is now clear. Good time for cleaning.",
        "clean_allowed": "Room is clear; cleaning is allowed.",
        "good": "Available environmental measurements are unremarkable.",
        "partial": "Available measurements show no dominant issue; some environmental dimensions cannot be evaluated.",
        "temperature_not_configured": "No primary Area temperature sensor is configured for temperature assessment.",
        "temperature_unavailable": "Temperature assessment is limited: the configured primary Area temperature sensor is currently unavailable.",
        "humidity_not_configured": "No primary Area humidity sensor is configured for humidity assessment.",
        "humidity_unavailable": "Temperature and humidity assessment is limited: the configured primary Area humidity sensor is currently unavailable.",
        "climate_sources_missing": "Temperature and humidity assessment is unavailable: primary Area temperature and humidity sensors are missing.",
        "co2": "CO₂ concentration is elevated",
        "pm25": "PM2.5 concentration is elevated",
        "pm10": "PM10 concentration is elevated",
        "co": "carbon monoxide concentration is elevated",
        "no2": "nitrogen dioxide concentration is elevated",
        "aqi": "reported air quality index is elevated",
        "voc": "standardized VOC concentration is elevated",
        "humidity": "humidity is too high",
        "ventilation_reason_high_co2": "the CO₂ concentration is elevated",
        "ventilation_reason_very_high_co2": "the CO₂ concentration is very high",
        "ventilation_reason_very_high_co2_continue": "the CO₂ concentration remains very high",
        "ventilation_reason_co2_hysteresis": "the CO₂ concentration remains above the clearing threshold",
        "ventilation_reason_high_humidity": "humidity is very high",
        "ventilation_reason_prolonged_humidity": "humidity has remained high",
        "ventilation_reason_rapid_humidity": "humidity is rising rapidly",
        "cool_passive": "Outdoor air is cooler, so ventilation can provide passive cooling.",
        "cool_active": "Outdoor air is not cooler; active cooling may help.",
        "cool_unknown": "Outdoor temperature is unavailable, so cooling advice is limited.",
    },
    "de": {
        "air_critical": "Die Luftqualität ist kritisch: {reason}.",
        "air_co2_critical": "Die CO₂-Konzentration im Raum ist sehr hoch. Luftaustausch ist dringend erforderlich.",
        "air_co2_poor": "Die CO₂-Konzentration im Raum ist deutlich erhöht. Luftaustausch ist erforderlich.",
        "health_alert": "Ein Gesundheitswarnsensor des Bereichs meldet eine Gefahr. Diese Warnung hat Vorrang.",
        "air_poor": "Die Luftqualität ist schlecht: {reason}.",
        "air_provisional": "Der aktuelle Messwert zeigt eine erhöhte Schadstoffbelastung: {reason}. Die zeitbezogene Bewertung bleibt vorläufig, bis genügend Messhistorie vorliegt.",
        "ventilation_urgent": "{reason}. Luftaustausch ist dringend erforderlich.",
        "ventilation_required": "{reason}. Luftaustausch ist erforderlich.",
        "ventilation_recommended": "{reason}. Luftaustausch wird empfohlen.",
        "ventilation_continue": "Weiter lüften: {reason}.",
        "ventilation_continue_urgent": "Sofort weiterlüften: {reason}.",
        "ventilation_stop": "Lüften beenden und Fenster schließen: Der Luftaustausch mit draußen ist derzeit ungünstig.",
        "ventilation_stop_pollution": "Lüften beenden und Fenster schließen: Die Außenluft ist inzwischen stärker belastet als die Innenluft.",
        "ventilation_stop_hazardous": "Lüften sofort beenden und Fenster schließen: Die Außenluft ist derzeit stark belastet.",
        "ventilation_stop_humidity": "Lüften beenden und Fenster schließen: Die Außenluft ist für den Feuchteabbau derzeit ungünstig.",
        "ventilation_stop_temperature": "Fenster schließen: Die Außenluft ist inzwischen wärmer und würde den Bereich zusätzlich aufheizen.",
        "mould_high": "Das Schimmelrisiko ist wegen anhaltender Feuchtigkeit hoch. Dies ist ein Risikoindikator, keine Schimmelerkennung.",
        "humidity_high": "Lüften empfohlen: Die Luftfeuchtigkeit ist anhaltend hoch.",
        "thermal_hot": "Der Raum fühlt sich sehr warm an. {cooling}",
        "window_open": "Fenster öffnen: Ein Luftaustausch ist derzeit sinnvoll.",
        "window_close": "Lüften beenden und Fenster schließen: Die Lüftung ist nicht mehr erforderlich.",
        "window_keep_closed": "Nicht lüften: Der Luftaustausch mit draußen ist derzeit ungünstig.",
        "window_keep_closed_pollution": "Fenster geschlossen halten: Die Außenluft ist derzeit stärker belastet als die Innenluft.",
        "window_keep_closed_hazardous": "Fenster geschlossen halten: Die Außenluft ist derzeit stark belastet.",
        "window_keep_closed_humidity": "Nicht lüften: Die Außenluft ist derzeit feuchter und würde den Feuchteabbau nicht unterstützen.",
        "window_keep_closed_temperature": "Fenster geschlossen halten: Die Außenluft ist derzeit wärmer und würde den Bereich zusätzlich aufheizen.",
        "clean_postpone": "Reinigung verschieben: Der Raum wird derzeit genutzt.",
        "clean_preferred": "Der Raum wurde intensiv genutzt und ist jetzt frei. Ein guter Zeitpunkt für die Reinigung.",
        "clean_allowed": "Der Raum ist frei; eine Reinigung ist möglich.",
        "good": "Bereichsklima im verfügbaren Messumfang unauffällig.",
        "partial": "Die verfügbaren Messwerte zeigen kein vorrangiges Problem; einige Umweltbereiche sind nicht bewertbar.",
        "temperature_not_configured": "Für die Temperaturbewertung ist kein Temperatursensor des Bereichs festgelegt.",
        "temperature_unavailable": "Die Temperaturbewertung ist eingeschränkt: Der festgelegte Temperatursensor des Bereichs ist derzeit nicht verfügbar.",
        "humidity_not_configured": "Für die Feuchtebewertung ist kein Luftfeuchtigkeitssensor des Bereichs festgelegt.",
        "humidity_unavailable": "Temperatur- und Feuchtebewertung eingeschränkt: Der festgelegte Luftfeuchtigkeitssensor ist derzeit nicht verfügbar.",
        "climate_sources_missing": "Temperatur- und Feuchtebewertung nicht verfügbar: Temperatur- und Luftfeuchtigkeitssensor des Bereichs fehlen.",
        "co2": "die CO₂-Konzentration ist erhöht",
        "pm25": "die Feinstaubbelastung PM2,5 ist erhöht",
        "pm10": "die Feinstaubbelastung PM10 ist erhöht",
        "co": "die Kohlenmonoxidkonzentration ist erhöht",
        "no2": "die Stickstoffdioxidkonzentration ist erhöht",
        "aqi": "der gemeldete Luftqualitätsindex ist erhöht",
        "voc": "die standardisierte VOC-Konzentration ist erhöht",
        "humidity": "die Luftfeuchtigkeit ist zu hoch",
        "ventilation_reason_high_co2": "Die CO₂-Konzentration ist erhöht",
        "ventilation_reason_very_high_co2": "Die CO₂-Konzentration ist sehr hoch",
        "ventilation_reason_very_high_co2_continue": "Die CO₂-Konzentration ist weiterhin sehr hoch",
        "ventilation_reason_co2_hysteresis": "Die CO₂-Konzentration liegt weiterhin über der Entwarnungsschwelle",
        "ventilation_reason_high_humidity": "Die Luftfeuchtigkeit ist sehr hoch",
        "ventilation_reason_prolonged_humidity": "Die Luftfeuchtigkeit ist anhaltend hoch",
        "ventilation_reason_rapid_humidity": "Die Luftfeuchtigkeit steigt schnell",
        "cool_passive": "Draußen ist es kühler; Lüften kann passiv kühlen.",
        "cool_active": "Draußen ist es nicht kühler; aktive Kühlung kann helfen.",
        "cool_unknown": "Die Außentemperatur fehlt; die Kühlung ist nur eingeschränkt bewertbar.",
    },
}


def environment_recommendation(assessment: dict[str, Any]) -> dict[str, Any]:
    """Combine existing assessment outputs into deterministic actions."""
    actions: list[str] = []
    window = str(assessment.get("window_recommendation", "none"))
    ventilation = str(assessment.get("ventilation_demand", "unknown"))
    strategy = str(assessment.get("ventilation_strategy", "unknown"))
    air_cleaning = str(assessment.get("air_cleaning_recommendation", "unknown"))
    cooling = str(assessment.get("cooling", "unknown"))
    humidity = str(assessment.get("humidity", "unknown"))
    circulation = str(assessment.get("circulation_fan_request", "none"))
    ventilation_fan = str(assessment.get("ventilation_fan_request", "none"))
    reasons = {
        str(reason)
        for reason in (
            *assessment.get("reason_codes", []),
            *assessment.get("indoor_reason_codes", []),
        )
    }
    air_exchange = assessment.get("air_exchange_suitability")
    co2_needs_ventilation = bool(
        reasons & {"high_co2", "very_high_co2", "co2_hysteresis"}
    )
    outdoor_air_unfavourable = air_exchange in {
        AirExchangeSuitability.UNFAVORABLE,
        AirExchangeSuitability.HAZARDOUS,
    }

    if co2_needs_ventilation and outdoor_air_unfavourable:
        actions.append("short_ventilate")
    elif window == WindowRecommendation.CLOSE:
        actions.append("close_windows")
    if (
        window == WindowRecommendation.OPEN
        or ventilation_fan != VentilationFanRequest.NONE
        or (
            ventilation
            in {
                VentilationDemand.RECOMMENDED,
                VentilationDemand.REQUIRED,
                VentilationDemand.URGENT,
            }
            and strategy
            in {
                VentilationStrategy.PASSIVE,
                VentilationStrategy.MECHANICAL,
                VentilationStrategy.FILTERED_MECHANICAL,
            }
        )
    ):
        actions.append("ventilate")
    if air_cleaning in {
        AirCleaningRecommendation.RECOMMENDED,
        AirCleaningRecommendation.STRONGLY_RECOMMENDED,
    }:
        actions.append("clean_air")
    if cooling in {
        CoolingState.PASSIVE_RECOMMENDED,
        CoolingState.ACTIVE_RECOMMENDED,
    }:
        actions.append("cool")
    if humidity in {HumidityState.HIGH, HumidityState.VERY_HIGH}:
        actions.append("reduce_humidity")
    if circulation != CirculationFanRequest.NONE:
        actions.append("circulate_air")
    if not actions and str(assessment.get("state", "unknown")) in {
        EnvironmentState.ATTENTION,
        EnvironmentState.ACTION_REQUIRED,
        EnvironmentState.UNKNOWN,
    }:
        actions.append("monitor")

    actions = list(dict.fromkeys(actions))
    recommended = actions[0] if actions else "none"
    return {
        "recommended_action": recommended,
        "secondary_actions": actions[1:],
        "recommendation_reason_codes": (
            list(assessment.get("reason_codes", [])) if recommended != "none" else []
        ),
    }


class AreaEnvironmentEngine:
    """Evaluate Area Climate without controlling devices."""

    def __init__(self, area: AdaptiveArea, *, activate: bool = True) -> None:
        """Initialize capability discovery, histories, and listeners."""
        self.area = area
        self.is_exterior = area.is_exterior()
        self.config = dict(area.config)
        # Read RC4 nested values until config-entry migration has persisted them.
        if area.has_feature(CONF_FEATURE_ENVIRONMENT):
            for key, value in area.feature_config(CONF_FEATURE_ENVIRONMENT).items():
                self.config.setdefault(key, value)
        try:
            self.room_category = RoomCategory(
                self.config.get(CONF_ROOM_CATEGORY, DEFAULT_ROOM_CATEGORY)
            )
        except ValueError:
            self.room_category = RoomCategory(DEFAULT_ROOM_CATEGORY)
        self.thermal_profile = THERMAL_PROFILES[self.room_category]
        self._manual_reference_temperature = self.thermal_profile.reference
        self.comfort_min = (
            self.thermal_profile.reference + COMFORT_POLICY.cold_offset
            if self.thermal_profile.reference is not None
            else None
        )
        self.comfort_max = (
            self.thermal_profile.reference + 4.0
            if self.thermal_profile.reference is not None
            else None
        )
        self.cooling_delta = float(
            self.config.get(
                CONF_ENVIRONMENT_PASSIVE_COOLING_DELTA,
                DEFAULT_ENVIRONMENT_PASSIVE_COOLING_DELTA,
            )
        )
        self.humidity_duration_minutes = int(
            self.config.get(
                CONF_ENVIRONMENT_HUMIDITY_DURATION,
                DEFAULT_ENVIRONMENT_HUMIDITY_DURATION,
            )
        )
        self._excluded_ids = set(self.config.get(CONF_EXCLUDE_ENTITIES, []))
        self.primary_temperature_entity = self.config.get(
            CONF_AREA_TEMPERATURE_SENSOR, ""
        ) or self._automatic_primary_source(SensorDeviceClass.TEMPERATURE)
        self.primary_humidity_entity = self.config.get(
            CONF_AREA_HUMIDITY_SENSOR, ""
        ) or self._automatic_primary_source(SensorDeviceClass.HUMIDITY)
        self._ignored_sources: dict[str, dict[str, str]] = {}
        self._sensor_ids = self._discover_sensor_ids()
        self._discovery_ignored_sources = dict(self._ignored_sources)
        self._window_ids = [] if self.is_exterior else self._discover_window_ids()
        self.outdoor_temperature_entity = self.config.get(
            CONF_ENVIRONMENT_OUTDOOR_TEMPERATURE, ""
        )
        self.outdoor_humidity_entity = self.config.get(
            CONF_ENVIRONMENT_OUTDOOR_HUMIDITY, ""
        )
        self.surface_temperature_entity = (
            ""
            if self.is_exterior
            else self.config.get(CONF_ENVIRONMENT_SURFACE_TEMPERATURE, "")
        )
        self.health_entity = self._resolve_health_entity()
        self._humidity_history: deque[tuple[datetime, float]] = deque(maxlen=60)
        self._humidity_warning_since: datetime | None = None
        self._pollutant_history: dict[str, deque[tuple[datetime, datetime, float]]] = {
            str(device_class): deque(maxlen=2048)
            for device_class in ROLLING_DEVICE_CLASSES
        }
        self._last_pollutant_sample: dict[str, tuple[datetime, float | None]] = {}
        self._source_entities: dict[str, dict[str, Any]] = {}
        self._mould_warning_since: datetime | None = None
        self._ventilation_latched = False
        self._had_window_need = False
        self._last_dominant_decision: str | None = None
        self._last_primary_status: dict[str, bool] = {}
        self._last_comfort = ComfortState.UNKNOWN
        self._listeners: list[Callable[[], None]] = []
        self._remove_outdoor_listener: Callable[[], None] | None = None
        self._remove_evaluation_timer: Callable[[], None] | None = None
        self._subscribers: list[Callable[[], object]] = []
        self.assessment: dict[str, Any] = {
            "state": EnvironmentState.UNKNOWN,
            "capabilities": {},
            "reason_codes": ["environment_not_activated"],
        }
        self._activated = False
        self._debounce_runtime = not activate
        if activate:
            self.async_activate()

    def _resolve_health_entity(self) -> str:
        """Return this Area's registered Health problem sensor, or "" if there is none.

        The Health feature creates one binary sensor with device class `problem`. It is
        looked up by unique ID; an unregistered sensor gives no input, never another
        entity that happens to hold the default entity ID.
        """
        if self.is_exterior or not self.area.has_feature(CONF_FEATURE_HEALTH):
            return ""
        return (
            registered_generated_entity_id(
                self.area.hass,
                AdaptiveAreasFeatureInfoHealth,
                "binary_sensor",
                self.area.slug,
                "problem",
            )
            or ""
        )

    @callback
    def async_activate(self) -> None:
        """Activate runtime listeners and perform the first full evaluation."""
        if self._activated:
            return
        self._activated = True
        # Activation runs after the platforms registered their entities.
        self.health_entity = self._resolve_health_entity()
        tracked = {
            entity_id
            for entity_ids in self._sensor_ids.values()
            for entity_id in entity_ids
        } | set(self._window_ids)
        if self.primary_temperature_entity:
            tracked.add(self.primary_temperature_entity)
        if self.primary_humidity_entity:
            tracked.add(self.primary_humidity_entity)
        if self.outdoor_temperature_entity:
            tracked.add(self.outdoor_temperature_entity)
        if self.outdoor_humidity_entity:
            tracked.add(self.outdoor_humidity_entity)
        if self.surface_temperature_entity:
            tracked.add(self.surface_temperature_entity)
        if self.health_entity:
            tracked.add(self.health_entity)
        if tracked:
            self._listeners.append(
                async_track_state_change_event(
                    self.area.hass, sorted(tracked), self._state_changed
                )
            )
        self._listeners.append(
            async_dispatcher_connect(
                self.area.hass,
                AdaptiveAreasEvents.AREA_STATE_CHANGED,
                self._area_state_changed,
            )
        )
        self._listeners.append(
            async_dispatcher_connect(
                self.area.hass,
                AdaptiveAreasEvents.AREA_LOADED,
                self._area_loaded,
            )
        )
        if not self.is_exterior:
            self._refresh_outdoor_listener()
        self.evaluate(trace=False)
        self.area.logger.debug(
            "Primary temperature source: %s",
            self.primary_temperature_entity or "not configured",
        )
        self.area.logger.debug(
            "Primary humidity source: %s",
            self.primary_humidity_entity or "not configured",
        )
        self.area.logger.debug(
            "Pollutant sources: %s",
            {
                POLLUTANT_NAMES[device_class]: entity_ids
                for device_class, entity_ids in (
                    (device_class, self._sensor_ids.get(str(device_class), []))
                    for device_class in POLLUTANT_NAMES
                )
                if entity_ids
            },
        )
        self.area.logger.debug(
            "Evaluated capabilities: %s",
            sorted(
                key for key, value in self.assessment["capabilities"].items() if value
            ),
        )
        self.area.logger.debug(
            "Initial Area Climate state: %s", self.assessment["state"]
        )

    def _exterior_sensor_ids(self) -> list[str]:
        """Return authoritative exterior primary and air-quality sources."""
        from custom_components.adaptive_areas.helpers.area import iter_runtime_areas

        result: set[str] = set()
        for exterior in iter_runtime_areas(self.area.hass):
            if exterior is self.area or not exterior.is_exterior():
                continue
            exterior_environment = exterior.environment
            if exterior_environment is not None:
                result.update(
                    filter(
                        None,
                        (
                            exterior_environment.primary_temperature_entity,
                            exterior_environment.primary_humidity_entity,
                        ),
                    )
                )
            result.update(
                entity_id
                for key in (
                    CONF_AREA_TEMPERATURE_SENSOR,
                    CONF_AREA_HUMIDITY_SENSOR,
                )
                if (entity_id := exterior.config.get(key))
            )
            pollutant_ids = {
                entity[ATTR_ENTITY_ID] for entity in exterior.entities.get("sensor", [])
            }
            for entity_id in pollutant_ids:
                if entity_id in self._excluded_ids:
                    continue
                state = self.area.hass.states.get(entity_id)
                if (
                    entity_id not in self._excluded_ids
                    and state is not None
                    and self._official_pollutant_device_class(entity_id)
                    in AIR_QUALITY_MATRIX
                ):
                    result.add(entity_id)
        return sorted(result)

    def _refresh_outdoor_listener(self) -> None:
        """Refresh automatic-source listeners after exterior Areas load/reload."""
        if self._remove_outdoor_listener is not None:
            self._remove_outdoor_listener()
            self._remove_outdoor_listener = None
        entity_ids = self._exterior_sensor_ids()
        if entity_ids:
            self._remove_outdoor_listener = async_track_state_change_event(
                self.area.hass, entity_ids, self._state_changed
            )

    @callback
    def _circulation_presence(self) -> bool:
        """Return whether presence allows a circulation request.

        Occupied always does. A clear Area whose absence nobody measured (every measuring
        presence source is lost) keeps a request that is already running, and starts none:
        the comfort conditions still decide its level. The earlier request is only the
        previous assessment, so after a reload nothing is kept.
        """
        if self.area.is_occupied():
            return True
        running = str(self.assessment.get("circulation_fan_request", "none"))
        return running != CirculationFanRequest.NONE and area_absence_unconfirmed(
            self.area
        )

    def _schedule_evaluation(self, _event: Event[Any] | None = None) -> None:
        """Coalesce bursts of runtime input changes into one evaluation."""
        if not self._debounce_runtime:
            self.evaluate()
            return
        if self._remove_evaluation_timer is not None:
            self._remove_evaluation_timer()

        @callback
        def _evaluate(_now: datetime | None = None) -> None:
            self._remove_evaluation_timer = None
            self.evaluate()

        self._remove_evaluation_timer = async_call_later(self.area.hass, 0.5, _evaluate)

    @callback
    def _area_loaded(
        self,
        area_type: str,
        _floor_id: int | None,
        _area_id: str,
        _initial_load: bool = False,
    ) -> None:
        """Refresh discovery after an exterior Area becomes available."""
        if area_type != AREA_TYPE_EXTERIOR:
            return
        self._refresh_outdoor_listener()
        self._schedule_evaluation()

    def _discover_sensor_ids(self) -> dict[str, list[str]]:
        """Discover Area pollutants from official Home Assistant metadata."""
        supported = set(AIR_QUALITY_MATRIX) | {
            SensorDeviceClass.AQI,
            SensorDeviceClass.PM1,
            SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS_PARTS,
        }
        result: dict[str, list[str]] = {
            str(device_class): [] for device_class in supported
        }
        dedicated_sources = {
            self.primary_temperature_entity,
            self.primary_humidity_entity,
            self.config.get(CONF_ENVIRONMENT_OUTDOOR_TEMPERATURE),
            self.config.get(CONF_ENVIRONMENT_OUTDOOR_HUMIDITY),
            self.config.get(CONF_ENVIRONMENT_SURFACE_TEMPERATURE),
        }
        entity_registry = async_get_entity_registry(self.area.hass)
        candidate_ids = {
            entity_id
            for entity_id in self._area_sensor_ids()
            if self._official_pollutant_device_class(entity_id) in supported
        }
        for entity_id in candidate_ids:
            entry = entity_registry.async_get(entity_id)
            if not entity_id.startswith("sensor."):
                self._ignore_source(entity_id, "unsupported_domain")
                continue
            if entry is not None and (entry.disabled or entry.platform == DOMAIN):
                self._ignore_source(
                    entity_id,
                    "disabled" if entry.disabled else "adaptive_areas_entity",
                )
                continue
            if entity_id in self._excluded_ids:
                self._ignore_source(entity_id, "excluded")
                continue
            if entity_id in dedicated_sources:
                self._ignore_source(entity_id, "dedicated_environment_source")
                continue
            device_class = self._official_pollutant_device_class(entity_id)
            if device_class in supported:
                result[str(device_class)].append(entity_id)
        for entity_ids in result.values():
            entity_ids.sort()
        return result

    def _area_sensor_ids(self) -> set[str]:
        """Return non-Adaptive sensor entities belonging to this HA Area."""
        entity_ids = area_entity_ids(
            self.area.hass,
            self.area.hass_config,
            self.config,
            domain="sensor",
        )
        entity_ids.update(
            current_area_entity_ids(
                self.area.hass,
                self.config,
                (
                    entity[ATTR_ENTITY_ID]
                    for entity in self.area.entities.get("sensor", [])
                    if entity and ATTR_ENTITY_ID in entity
                ),
            )
        )
        return entity_ids

    def _sensor_device_class(self, entity_id: str) -> SensorDeviceClass | None:
        """Return an official sensor device class from state or registry."""
        raw_class = entity_device_class(self.area.hass, entity_id)
        if raw_class is None:
            return None
        try:
            return SensorDeviceClass(raw_class)
        except TypeError, ValueError:
            return None

    def _automatic_primary_source(self, device_class: SensorDeviceClass) -> str:
        """Return one unambiguous Area source discovered by device class."""
        dedicated_sources = {
            self.config.get(CONF_ENVIRONMENT_OUTDOOR_TEMPERATURE),
            self.config.get(CONF_ENVIRONMENT_OUTDOOR_HUMIDITY),
            self.config.get(CONF_ENVIRONMENT_SURFACE_TEMPERATURE),
        }
        candidates = sorted(
            entity_id
            for entity_id in self._area_sensor_ids()
            if entity_id not in self._excluded_ids
            and entity_id not in dedicated_sources
            and self._sensor_device_class(entity_id) == device_class
        )
        return candidates[0] if len(candidates) == 1 else ""

    def _official_pollutant_device_class(
        self, entity_id: str
    ) -> SensorDeviceClass | None:
        """Return an official Home Assistant pollutant device class."""
        normalized = self._sensor_device_class(entity_id)
        return normalized if normalized in POLLUTANT_NAMES else None

    def _primary_value(
        self, entity_id: str, device_class: SensorDeviceClass, source_key: str
    ) -> float | None:
        """Read one configured authoritative indoor source without fallback."""
        config_key = (
            CONF_AREA_TEMPERATURE_SENSOR
            if source_key == "temperature"
            else CONF_AREA_HUMIDITY_SENSOR
        )
        manually_configured = bool(self.config.get(config_key))
        source: dict[str, Any] = {
            "mode": (
                "exterior_area_primary"
                if self.is_exterior and manually_configured
                else "primary" if manually_configured else "automatic_device_class"
            ),
            "configured": manually_configured,
            "available": False,
        }
        if entity_id:
            source.update(self._source_descriptor(entity_id))
        self._source_entities[source_key] = source
        if not entity_id:
            return None
        state = self.area.hass.states.get(entity_id)
        if (
            state is None
            or not entity_id.startswith("sensor.")
            or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE)
        ):
            return None
        try:
            value = float(state.state)
            unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
            if (
                device_class == SensorDeviceClass.TEMPERATURE
                and unit
                and unit != UnitOfTemperature.CELSIUS
            ):
                value = TemperatureConverter.convert(
                    value, unit, UnitOfTemperature.CELSIUS
                )
        except TypeError, ValueError:
            return None
        source["available"] = True
        return value

    def _primary_source_reasons(self) -> list[str]:
        """Return stable reason codes for unavailable authoritative inputs."""
        reasons: list[str] = []
        for source_key, entity_id in (
            ("temperature", self.primary_temperature_entity),
            ("humidity", self.primary_humidity_entity),
        ):
            if not entity_id:
                reasons.append(f"primary_{source_key}_sensor_not_configured")
            elif not self._source_entities[source_key]["available"]:
                reasons.append(f"primary_{source_key}_sensor_unavailable")
        return reasons

    def _trace_primary_status(self, *, trace: bool) -> None:
        """Trace source loss/restoration transitions without logging every update."""
        primary_status = {
            key: bool(self._source_entities[key]["available"])
            for key in ("temperature", "humidity")
        }
        if trace and self._last_primary_status:
            for key, available in primary_status.items():
                if available == self._last_primary_status.get(key):
                    continue
                self.area.trace_decision(
                    feature="environment",
                    trigger="primary_environment_source_changed",
                    decision=f"primary_{key}_source_{'restored' if available else 'missing'}",
                    outcome="evaluated",
                    reason_codes=[
                        f"primary_{key}_sensor_{'restored' if available else 'unavailable'}"
                    ],
                )
        self._last_primary_status = primary_status

    def _discover_window_ids(self) -> list[str]:
        explicit = [
            entity_id
            for entity_id in self.config.get(CONF_ENVIRONMENT_WINDOWS, [])
            if entity_id not in self._excluded_ids
        ]
        if explicit:
            return list(dict.fromkeys(explicit))
        return [
            entity[ATTR_ENTITY_ID]
            for entity in self.area.entities.get("binary_sensor", [])
            if entity[ATTR_ENTITY_ID] not in self._excluded_ids
            if (state := self.area.hass.states.get(entity[ATTR_ENTITY_ID])) is not None
            and state.attributes.get(ATTR_DEVICE_CLASS)
            == BinarySensorDeviceClass.WINDOW
        ]

    @callback
    def _state_changed(self, _event: Event[EventStateChangedData]) -> None:
        self._schedule_evaluation()

    @callback
    def _area_state_changed(
        self, area_id: str, _states_tuple: tuple[Collection[str], Collection[str]]
    ) -> None:
        if area_id != self.area.id:
            return
        self._schedule_evaluation()

    def register_listener(self, listener: Callable[[], object]) -> Callable[[], None]:
        """Register an assessment listener and return its unsubscribe callback."""
        self._subscribers.append(listener)

        def remove() -> None:
            if listener in self._subscribers:
                self._subscribers.remove(listener)

        return remove

    def _source_descriptor(self, entity_id: str) -> dict[str, str]:
        state = self.area.hass.states.get(entity_id)
        return {
            "entity_id": entity_id,
            "name": state.name if state is not None else entity_id,
        }

    def public_used_sensors(self) -> dict[str, dict[str, list[str]]]:
        """Return selected source IDs grouped by indoor/outdoor capability."""
        used: dict[str, dict[str, set[str]]] = {}
        for source_key, source in self._source_entities.items():
            location = "outdoor" if source_key.startswith("outdoor_") else "indoor"
            capability = source_key.removeprefix("outdoor_")
            entity_ids: set[str] = {
                entity_id
                for entity in source.get("entities", [])
                if isinstance(entity, dict)
                and isinstance(entity_id := entity.get("entity_id"), str)
            }
            if isinstance(source_entity_id := source.get("entity_id"), str):
                entity_ids.add(source_entity_id)
            if entity_ids:
                used.setdefault(location, {}).setdefault(capability, set()).update(
                    entity_ids
                )
        return {
            location: {
                capability: sorted(entity_ids)
                for capability, entity_ids in sorted(capabilities.items())
                if entity_ids
            }
            for location, capabilities in sorted(used.items())
            if capabilities
        }

    def air_quality_coverage(
        self, pollutant_assessments: dict[str, Any] | None = None
    ) -> dict[str, list[str]]:
        """Return structural and currently available pollutant capabilities."""
        expected = {
            capability
            for capability, source in self._source_entities.items()
            if capability in POLLUTANT_NAMES.values() and source.get("entities")
        }
        available = set(
            pollutant_assessments
            if pollutant_assessments is not None
            else self.assessment.get("pollutant_assessments", {})
        )
        available &= expected
        return {
            "expected": sorted(expected),
            "available": sorted(available),
            "temporarily_unavailable": sorted(expected - available),
        }

    def _public_assessment_key(self, assessment: dict[str, Any]) -> tuple[Any, ...]:
        """Return the qualitative values exposed to Environment entities."""

        def stable(value: Any) -> Any:
            if isinstance(value, dict):
                return tuple((key, stable(value[key])) for key in sorted(value))
            if isinstance(value, (list, tuple, set)):
                normalized = tuple(stable(item) for item in value)
                return tuple(sorted(normalized, key=repr))
            return value

        return tuple(
            (key, stable(assessment.get(key)))
            for key in (
                "state",
                "comfort",
                "humidity",
                "air_quality",
                "mould_risk",
                "reason_codes",
                "mitigation_reason_codes",
                "air_quality_coverage",
                "dominant_indoor_pollutant",
                "recommended_action",
                "secondary_actions",
                "used_sensors",
            )
        ) + (("used_sensors", stable(self.public_used_sensors())),)

    def _ignore_source(self, entity_id: str, reason: str) -> None:
        """Record why one discovered candidate did not contribute."""
        self._ignored_sources[entity_id] = {"reason": reason}

    @staticmethod
    def _normalize_pollutant_unit(unit: Any) -> str | None:
        """Return a canonical unit for unambiguous concentration aliases."""
        if not isinstance(unit, str) or not unit.strip():
            return None
        normalized = (
            unit.strip().lower().replace("µ", "μ").replace("³", "3").replace(" ", "")
        )
        return POLLUTANT_UNIT_ALIASES.get(normalized, unit)

    @classmethod
    def _convert_pollutant_value(
        cls,
        value: float,
        source_unit: Any,
        target_unit: str,
        device_class: SensorDeviceClass,
    ) -> float | None:
        """Convert a compatible pollutant value to its evaluation unit."""
        normalized_source = cls._normalize_pollutant_unit(source_unit)
        normalized_target = cls._normalize_pollutant_unit(target_unit)
        if normalized_source is None or normalized_target is None:
            return None
        if normalized_source not in POLLUTANT_SUPPORTED_UNITS[device_class]:
            return None
        if normalized_source == normalized_target:
            return value
        if (
            normalized_source
            in (
                UnitOfRatio.PARTS_PER_BILLION,
                UnitOfRatio.PARTS_PER_MILLION,
            )
            and device_class in POLLUTANT_MOLAR_MASS_G_PER_MOL
        ):
            mass = POLLUTANT_MOLAR_MASS_G_PER_MOL[device_class]
            micrograms_per_cubic_meter = (
                value
                * mass
                / STANDARD_MOLAR_VOLUME_L_PER_MOL
                * (1000 if normalized_source == UnitOfRatio.PARTS_PER_MILLION else 1)
            )
            return MassVolumeConcentrationConverter.convert(
                micrograms_per_cubic_meter,
                UnitOfDensity.MICROGRAMS_PER_CUBIC_METER,
                normalized_target,
            )
        try:
            if normalized_target == UnitOfRatio.PARTS_PER_MILLION:
                return UnitlessRatioConverter.convert(
                    value, normalized_source, normalized_target
                )
            return MassVolumeConcentrationConverter.convert(
                value, normalized_source, normalized_target
            )
        except HomeAssistantError, ValueError:
            return None

    def _pollutant_value(
        self,
        entity_id: str,
        device_class: SensorDeviceClass,
    ) -> tuple[float | None, str | None]:
        """Read and normalize one classified or unclassified pollutant value."""
        state = self.area.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return None, "unavailable"
        if self._official_pollutant_device_class(entity_id) != device_class:
            return None, "invalid_device_class"
        try:
            value = float(state.state)
        except TypeError, ValueError:
            return None, "invalid_value"
        band = AIR_QUALITY_MATRIX.get(device_class)
        if band is None or band.unit is None:
            source_unit = self._normalize_pollutant_unit(
                state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
            )
            return (
                (value, None)
                if source_unit in POLLUTANT_SUPPORTED_UNITS[device_class]
                else (None, "unsupported_unit")
            )
        converted = self._convert_pollutant_value(
            value,
            state.attributes.get(ATTR_UNIT_OF_MEASUREMENT),
            band.unit,
            device_class,
        )
        return (
            (converted, None) if converted is not None else (None, "unsupported_unit")
        )

    def _values(self, device_class: SensorDeviceClass) -> list[float]:
        candidate_ids = [*self._sensor_ids.get(str(device_class), [])]
        values: list[float] = []
        used: list[str] = []
        for entity_id in candidate_ids:
            if self._official_pollutant_device_class(entity_id) == device_class:
                used.append(entity_id)
            value, ignored_reason = self._pollutant_value(entity_id, device_class)
            if value is None:
                assert ignored_reason is not None
                self._ignore_source(entity_id, ignored_reason)
                continue
            values.append(value)
            self._ignored_sources.pop(entity_id, None)
        if used:
            source_key = POLLUTANT_NAMES.get(device_class, str(device_class))
            self._source_entities[source_key] = {
                "mode": "direct",
                "entities": [
                    self._source_descriptor(entity_id) for entity_id in sorted(used)
                ],
            }
        return values

    def _explicit_value(
        self, entity_id: str, device_class: SensorDeviceClass, source_key: str
    ) -> float | None:
        if not entity_id or entity_id in self._excluded_ids:
            return None
        state = self.area.hass.states.get(entity_id)
        if entity_id and entity_id not in self._excluded_ids:
            self._source_entities[source_key] = {
                "mode": "explicit",
                "entities": [self._source_descriptor(entity_id)],
            }
        if state and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            try:
                value = float(state.state)
                unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
                if (
                    device_class == SensorDeviceClass.TEMPERATURE
                    and unit
                    and unit != UnitOfTemperature.CELSIUS
                ):
                    value = TemperatureConverter.convert(
                        value, unit, UnitOfTemperature.CELSIUS
                    )
                return value
            except TypeError, ValueError:
                pass
        return None

    def _outdoor_value(
        self,
        device_class: SensorDeviceClass,
        explicit_entity: str,
        source_key: str,
    ) -> float | None:
        from custom_components.adaptive_areas.helpers.area import iter_runtime_areas

        values: list[float] = []
        used: list[str] = []
        for exterior in iter_runtime_areas(self.area.hass):
            if exterior is self.area or not exterior.is_exterior():
                continue
            key = (
                CONF_AREA_TEMPERATURE_SENSOR
                if device_class == SensorDeviceClass.TEMPERATURE
                else CONF_AREA_HUMIDITY_SENSOR
            )
            entity_id = (
                getattr(exterior.environment, "primary_temperature_entity", "")
                if key == CONF_AREA_TEMPERATURE_SENSOR
                else getattr(exterior.environment, "primary_humidity_entity", "")
            ) or exterior.config.get(key, "")
            if not entity_id or entity_id in self._excluded_ids:
                continue
            used.append(entity_id)
            state = self.area.hass.states.get(entity_id)
            if not state or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                continue
            try:
                value = float(state.state)
                unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
                if (
                    device_class == SensorDeviceClass.TEMPERATURE
                    and unit
                    and unit != UnitOfTemperature.CELSIUS
                ):
                    value = TemperatureConverter.convert(
                        value, unit, UnitOfTemperature.CELSIUS
                    )
                values.append(value)
            except TypeError, ValueError:
                continue
        if not values and explicit_entity:
            explicit_value = self._explicit_value(
                explicit_entity, device_class, source_key
            )
            self._source_entities.setdefault(
                source_key, {"mode": "legacy_explicit", "entities": []}
            )["mode"] = "legacy_explicit"
            return explicit_value
        self._source_entities[source_key] = {
            "mode": (
                "exterior_area_primary" if len(used) == 1 else "exterior_area_aggregate"
            ),
            "entities": [
                self._source_descriptor(entity_id) for entity_id in sorted(used)
            ],
        }
        return mean(values) if values else None

    def _outdoor_pollutants(self) -> tuple[dict[str, float], dict[str, Any]]:
        """Return conservative maxima from valid exterior Area pollutant sensors."""
        from custom_components.adaptive_areas.helpers.area import iter_runtime_areas

        values: dict[str, list[tuple[float, str]]] = {
            POLLUTANT_NAMES[device_class]: []
            for device_class in (
                SensorDeviceClass.PM25,
                SensorDeviceClass.PM10,
                SensorDeviceClass.NITROGEN_DIOXIDE,
                SensorDeviceClass.OZONE,
                SensorDeviceClass.CO,
                SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS,
            )
        }
        selected: dict[str, list[str]] = {name: [] for name in values}
        for exterior in iter_runtime_areas(self.area.hass):
            if exterior is self.area or not exterior.is_exterior():
                continue
            entity_ids = {
                entity[ATTR_ENTITY_ID] for entity in exterior.entities.get("sensor", [])
            }
            for entity_id in entity_ids:
                if entity_id in self._excluded_ids:
                    continue
                device_class = self._official_pollutant_device_class(entity_id)
                if device_class not in (
                    SensorDeviceClass.PM25,
                    SensorDeviceClass.PM10,
                    SensorDeviceClass.NITROGEN_DIOXIDE,
                    SensorDeviceClass.OZONE,
                    SensorDeviceClass.CO,
                    SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS,
                ):
                    continue
                selected[POLLUTANT_NAMES[device_class]].append(entity_id)
                value, ignored_reason = self._pollutant_value(entity_id, device_class)
                if value is None:
                    assert ignored_reason is not None
                    self._ignore_source(entity_id, ignored_reason)
                    continue
                values[POLLUTANT_NAMES[device_class]].append((value, entity_id))
        measurements: dict[str, float] = {}
        assessments: dict[str, Any] = {}
        for name, samples in values.items():
            selected_ids = sorted(set(selected[name]))
            if selected_ids:
                self._source_entities[f"outdoor_{name}"] = {
                    "mode": "exterior_air_quality",
                    "entities": [
                        self._source_descriptor(entity_id) for entity_id in selected_ids
                    ],
                }
            if not samples:
                continue
            highest = max(value for value, _entity_id in samples)
            used = [entity_id for _value, entity_id in samples]
            measurements[name] = round(highest, 2)
            assessments[name] = {
                "value": round(highest, 2),
                "aggregation": "conservative_maximum",
                "source_entities": sorted(used),
                "scale": "concentration",
            }
        return measurements, assessments

    def _outdoor_temperature(self) -> float | None:
        return self._outdoor_value(
            SensorDeviceClass.TEMPERATURE,
            self.outdoor_temperature_entity,
            "outdoor_temperature",
        )

    def _outdoor_humidity(self) -> float | None:
        return self._outdoor_value(
            SensorDeviceClass.HUMIDITY,
            self.outdoor_humidity_entity,
            "outdoor_humidity",
        )

    def _surface_temperature(self) -> float | None:
        return self._explicit_value(
            self.surface_temperature_entity,
            SensorDeviceClass.TEMPERATURE,
            "surface_temperature",
        )

    @staticmethod
    def _dew_point(temperature: float, humidity: float) -> float:
        """Magnus approximation, valid for ordinary indoor conditions."""
        humidity = min(100.0, max(0.1, humidity))
        alpha = math.log(humidity / 100.0) + (17.62 * temperature) / (
            243.12 + temperature
        )
        return 243.12 * alpha / (17.62 - alpha)

    @staticmethod
    def _humidex(temperature: float, dew_point: float) -> float:
        """Calculate the published Canadian humidex."""
        vapour_pressure = 6.11 * math.exp(
            5417.753 * (1 / 273.15 - 1 / (dew_point + 273.15))
        )
        return temperature + 0.5555 * (vapour_pressure - 10)

    @staticmethod
    def _vapour_pressure(temperature: float, humidity: float) -> float:
        """Return water-vapour partial pressure in hPa (Magnus equation)."""
        saturation = 6.112 * math.exp(17.62 * temperature / (243.12 + temperature))
        return saturation * min(100.0, max(0.0, humidity)) / 100.0

    @classmethod
    def _absolute_humidity(cls, temperature: float, humidity: float) -> float:
        """Return absolute humidity in g/m³."""
        return (
            216.7 * cls._vapour_pressure(temperature, humidity) / (temperature + 273.15)
        )

    @classmethod
    def _humidity_ratio(cls, temperature: float, humidity: float) -> float:
        """Return humidity ratio in g water/kg dry air at standard pressure."""
        vapour_pressure = cls._vapour_pressure(temperature, humidity)
        return 1000 * 0.62198 * vapour_pressure / (1013.25 - vapour_pressure)

    @classmethod
    def _enthalpy(cls, temperature: float, humidity: float) -> float:
        """Return moist-air specific enthalpy in kJ/kg dry air."""
        ratio = cls._humidity_ratio(temperature, humidity) / 1000
        return 1.006 * temperature + ratio * (2501 + 1.86 * temperature)

    @classmethod
    def _surface_humidity(
        cls, room_temperature: float, humidity: float, surface_temperature: float
    ) -> float:
        """Estimate surface RH from room vapour pressure and surface temperature."""
        vapour_pressure = cls._vapour_pressure(room_temperature, humidity)
        saturation = cls._vapour_pressure(surface_temperature, 100.0)
        return min(100.0, max(0.0, 100 * vapour_pressure / saturation))

    def _comfort(
        self, temperature: float | None, humidity: float | None
    ) -> tuple[ComfortState, str, float | None, float | None]:
        if not self.thermal_profile.comfort_relevant:
            return ComfortState.NOT_APPLICABLE, "not_applicable", None, None
        if temperature is None:
            return ComfortState.UNKNOWN, "unknown", None, None
        dew_point = (
            self._dew_point(temperature, humidity) if humidity is not None else None
        )
        humidex = (
            self._humidex(temperature, dew_point) if dew_point is not None else None
        )
        quality = "enhanced" if humidity is not None else "basic"
        assert self.comfort_min is not None
        assert self.comfort_max is not None
        if temperature < self.comfort_min + COMFORT_POLICY.cold_offset:
            comfort = ComfortState.COLD
        elif temperature < self.comfort_min:
            comfort = ComfortState.COOL
        elif temperature <= self.comfort_max:
            comfort = ComfortState.COMFORTABLE
        elif temperature <= self.comfort_max + COMFORT_POLICY.warm_offset:
            comfort = ComfortState.WARM
        elif temperature < self.comfort_max + COMFORT_POLICY.hot_offset:
            comfort = ComfortState.HOT
        else:
            comfort = ComfortState.VERY_HOT
        boundaries = (
            self.comfort_min + COMFORT_POLICY.cold_offset,
            self.comfort_min,
            self.comfort_max,
            self.comfort_max + COMFORT_POLICY.warm_offset,
            self.comfort_max + COMFORT_POLICY.hot_offset,
        )
        if self._last_comfort != ComfortState.UNKNOWN and any(
            abs(temperature - boundary) <= COMFORT_POLICY.hysteresis
            for boundary in boundaries
        ):
            comfort = self._last_comfort
        self._last_comfort = comfort
        return comfort, quality, dew_point, humidex

    @staticmethod
    def _combined_comfort(
        temperature_state: ComfortState, humidity_state: HumidityState
    ) -> CombinedComfortState:
        """Combine explicit temperature and humidity dimensions."""
        if temperature_state == ComfortState.NOT_APPLICABLE:
            return CombinedComfortState.NOT_APPLICABLE
        if temperature_state == ComfortState.UNKNOWN:
            return CombinedComfortState.UNKNOWN
        temperature_map = {
            ComfortState.COLD: CombinedComfortState.TEMPERATURE_COLD,
            ComfortState.COOL: CombinedComfortState.TEMPERATURE_COOL,
            ComfortState.WARM: CombinedComfortState.TEMPERATURE_WARM,
            ComfortState.HOT: CombinedComfortState.TEMPERATURE_HOT,
            ComfortState.VERY_HOT: CombinedComfortState.TEMPERATURE_VERY_HOT,
        }
        temperature_deviation = temperature_map.get(temperature_state)
        humidity_deviation = (
            CombinedComfortState.HUMIDITY_TOO_DRY
            if humidity_state in (HumidityState.VERY_DRY, HumidityState.DRY)
            else (
                CombinedComfortState.HUMIDITY_TOO_HIGH
                if humidity_state in (HumidityState.HIGH, HumidityState.VERY_HIGH)
                else None
            )
        )
        if temperature_deviation and humidity_deviation:
            return CombinedComfortState.MULTIPLE_DEVIATIONS
        return (
            temperature_deviation
            or humidity_deviation
            or CombinedComfortState.COMFORTABLE
        )

    @staticmethod
    def _humidity(value: float | None) -> HumidityState:
        if value is None:
            return HumidityState.UNKNOWN
        if value < HUMIDITY_POLICY.very_dry:
            return HumidityState.VERY_DRY
        if value < HUMIDITY_POLICY.dry:
            return HumidityState.DRY
        if value <= HUMIDITY_POLICY.normal:
            return HumidityState.NORMAL
        if value <= HUMIDITY_POLICY.warning:
            return HumidityState.ELEVATED
        if value <= HUMIDITY_POLICY.very_high:
            return HumidityState.HIGH
        return HumidityState.VERY_HIGH

    def _humidity_signals(self, value: float | None) -> tuple[bool, bool, float]:
        if value is None:
            self._humidity_warning_since = None
            return False, False, 0.0
        now = datetime.now(UTC)
        self._humidity_history.append((now, value))
        while (
            self._humidity_history
            and (now - self._humidity_history[0][0]).total_seconds()
            > HUMIDITY_POLICY.rapid_window_seconds
        ):
            self._humidity_history.popleft()
        rapid = (
            len(self._humidity_history) > 1
            and value - self._humidity_history[0][1] >= HUMIDITY_POLICY.rapid_rise
        )
        if value >= HUMIDITY_POLICY.warning:
            self._humidity_warning_since = self._humidity_warning_since or now
        elif value < HUMIDITY_POLICY.normal:
            self._humidity_warning_since = None
        duration = (
            (now - self._humidity_warning_since).total_seconds()
            if self._humidity_warning_since
            else 0.0
        )
        return duration >= self.humidity_duration_minutes * 60, rapid, duration

    def _mould_risk(
        self,
        temperature: float | None,
        humidity: float | None,
        surface_humidity: float | None,
    ) -> tuple[MouldRiskState, str, float]:
        if temperature is None or humidity is None:
            self._mould_warning_since = None
            return MouldRiskState.UNKNOWN, "unknown", 0.0
        quality = (
            "surface_based" if surface_humidity is not None else "room_air_estimate"
        )
        proxy = surface_humidity if surface_humidity is not None else humidity
        warning = (
            MOULD_POLICY.surface_warning
            if surface_humidity is not None
            else MOULD_POLICY.room_warning
        )
        clear = warning - 5
        now = datetime.now(UTC)
        if proxy >= warning:
            self._mould_warning_since = self._mould_warning_since or now
        elif proxy < clear:
            self._mould_warning_since = None
        duration = (
            (now - self._mould_warning_since).total_seconds()
            if self._mould_warning_since
            else 0.0
        )
        if duration >= MOULD_POLICY.high_seconds:
            return MouldRiskState.HIGH, quality, duration
        if duration >= MOULD_POLICY.elevated_seconds:
            return MouldRiskState.ELEVATED, quality, duration
        return MouldRiskState.LOW, quality, duration

    @staticmethod
    def _classify_air_value(value: float, band: EvaluationBand) -> AirQualityState:
        if value <= band.degraded:
            return AirQualityState.GOOD
        if value <= band.poor:
            return AirQualityState.DEGRADED
        if value <= band.critical:
            return AirQualityState.POOR
        return AirQualityState.CRITICAL

    def _rolling_pollutant(
        self,
        device_class: SensorDeviceClass,
        value: float | None,
        window: timedelta = ROLLING_WINDOW,
    ) -> tuple[float | None, float]:
        key = str(device_class)
        now = datetime.now(UTC)
        history = self._pollutant_history[key]
        previous = self._last_pollutant_sample.get(key)
        if (
            previous is not None
            and previous[0] < now
            and (previous_value := previous[1]) is not None
        ):
            start = previous[0]
            if history and history[-1][2] == previous_value and history[-1][1] == start:
                segment_start, _, _ = history.pop()
                history.append((segment_start, now, previous_value))
            else:
                history.append((start, now, previous_value))
        self._last_pollutant_sample[key] = (now, value)
        cutoff = now - window
        while history and history[0][1] <= cutoff:
            history.popleft()
        weighted = 0.0
        coverage = 0.0
        for start, end, sample in history:
            overlap_start = max(start, cutoff)
            seconds = max(0.0, (min(end, now) - overlap_start).total_seconds())
            weighted += sample * seconds
            coverage += seconds
        return (weighted / coverage if coverage else None, coverage / 3600)

    def _rolling_average(
        self, device_class: SensorDeviceClass, window: timedelta
    ) -> tuple[float | None, float]:
        """Read a time-weighted average from already recorded source history."""
        now = datetime.now(UTC)
        cutoff = now - window
        weighted = 0.0
        coverage = 0.0
        for start, end, sample in self._pollutant_history[str(device_class)]:
            overlap_start = max(start, cutoff)
            seconds = max(0.0, (min(end, now) - overlap_start).total_seconds())
            weighted += sample * seconds
            coverage += seconds
        return (weighted / coverage if coverage else None, coverage / 3600)

    def _air_quality(
        self,
    ) -> tuple[AirQualityState, dict[str, float], dict[str, Any], list[str]]:
        measurements: dict[str, float] = {}
        assessments: dict[str, Any] = {}
        reasons: list[str] = []
        for device_class, band in AIR_QUALITY_MATRIX.items():
            rolling_window = (
                OZONE_ROLLING_WINDOW
                if device_class == SensorDeviceClass.OZONE
                else ROLLING_WINDOW
            )
            minimum_coverage = (
                OZONE_MIN_COVERAGE
                if device_class == SensorDeviceClass.OZONE
                else ROLLING_MIN_COVERAGE
            )
            values = self._values(device_class)
            current = max(values) if values else None
            if current is None:
                if device_class in ROLLING_DEVICE_CLASSES and self._sensor_ids.get(
                    str(device_class)
                ):
                    # Close a real source's previous interval during an outage,
                    # but never create history or assessments for absent types.
                    self._rolling_pollutant(device_class, None, rolling_window)
                continue
            name = POLLUTANT_NAMES[device_class]
            measurements[name] = round(current, 2)
            if device_class in ROLLING_DEVICE_CLASSES:
                value, coverage = self._rolling_pollutant(
                    device_class, current, rolling_window
                )
                current_state = self._classify_air_value(current, band)
                sufficient = (
                    value is not None
                    and coverage >= minimum_coverage.total_seconds() / 3600
                )
                quality = "sufficient" if sufficient else "limited"
                severity = (
                    self._classify_air_value(value, band)
                    if sufficient and value is not None
                    else AirQualityState.UNKNOWN
                )
                provisional_alert = not sufficient and current_state in (
                    AirQualityState.DEGRADED,
                    AirQualityState.POOR,
                    AirQualityState.CRITICAL,
                )
                guideline_period = (
                    "8h" if device_class == SensorDeviceClass.OZONE else "24h"
                )
                assessments[name] = {
                    "current": round(current, 2) if current is not None else None,
                    "current_state": str(current_state),
                    (
                        "rolling_8h"
                        if device_class == SensorDeviceClass.OZONE
                        else "rolling_24h"
                    ): (round(value, 2) if value is not None else None),
                    "coverage_hours": round(coverage, 2),
                    "quality": quality,
                    "assessment_quality": quality,
                    "instant_severity": str(current_state),
                    "assessment_method": (
                        (
                            "rolling_8h"
                            if device_class == SensorDeviceClass.OZONE
                            else "rolling_24h"
                        )
                        if sufficient
                        else "instant_indicative"
                    ),
                    "provisional_alert": provisional_alert,
                    "basis": band.basis,
                    "basis_type": "scientific_guideline",
                    "guideline": band.basis,
                    "guideline_value": band.degraded,
                    "guideline_period": guideline_period,
                    "guideline_exceeded": bool(
                        sufficient and value is not None and value > band.degraded
                    ),
                    "operational_thresholds": {
                        "poor": band.poor,
                        "critical": band.critical,
                        "period": guideline_period,
                        "basis": "adaptive_areas_operational",
                    },
                    "scale": "concentration",
                    "severity": str(severity),
                    "severity_basis": (
                        "scientific_guideline"
                        if severity in (AirQualityState.GOOD, AirQualityState.DEGRADED)
                        else (
                            "adaptive_areas_operational"
                            if severity
                            in (AirQualityState.POOR, AirQualityState.CRITICAL)
                            else "insufficient_history"
                        )
                    ),
                }
                if device_class == SensorDeviceClass.NITROGEN_DIOXIDE:
                    short_value, short_coverage = self._rolling_average(
                        device_class, timedelta(hours=1)
                    )
                    short_quality = (
                        "sufficient" if short_coverage >= 0.75 else "limited"
                    )
                    short_state = AirQualityState.UNKNOWN
                    if short_value is not None and short_quality == "sufficient":
                        short_state = (
                            AirQualityState.CRITICAL
                            if short_value > 250
                            else (
                                AirQualityState.DEGRADED
                                if short_value > 80
                                else AirQualityState.GOOD
                            )
                        )
                        if short_state == AirQualityState.CRITICAL:
                            reasons.append("no2_short_term_critical")
                        elif short_state == AirQualityState.DEGRADED:
                            reasons.append("no2_short_term_elevated")
                    assessments[name]["rolling_1h"] = (
                        round(short_value, 2) if short_value is not None else None
                    )
                    assessments[name]["short_term_coverage_hours"] = round(
                        short_coverage, 2
                    )
                    assessments[name]["short_term_quality"] = short_quality
                    assessments[name]["short_term_state"] = str(short_state)
                    assessments[name]["short_term_guidelines"] = {
                        "guideline_period": "1h",
                        "richtwert_i": 80,
                        "richtwert_ii": 250,
                        "basis": "German indoor precaution values",
                    }
                if provisional_alert:
                    reasons.append(f"high_{name}_current")
                if sufficient and severity in (
                    AirQualityState.DEGRADED,
                    AirQualityState.POOR,
                    AirQualityState.CRITICAL,
                ):
                    reasons.append(f"high_{name}")
                continue
            elif device_class == SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS:
                state = (
                    AirQualityState.DEGRADED
                    if current > band.degraded
                    else AirQualityState.GOOD
                )
                assessments[name] = {
                    "current": round(current, 2),
                    "quality": "precaution_indicator",
                    "basis": band.basis,
                    "basis_type": "precaution_indicator",
                    "guideline": band.basis,
                    "guideline_value": band.degraded,
                    "guideline_period": "current",
                    "guideline_exceeded": current > band.degraded,
                    "severity": str(state),
                    "severity_basis": "precaution_indicator",
                    "assessment_quality": "precaution_indicator",
                    "scale": "concentration",
                }
                if state == AirQualityState.DEGRADED:
                    reasons.append("high_voc")
                continue
            else:
                value = current
            state = self._classify_air_value(value, band)
            assessments.setdefault(
                name,
                {
                    "current": round(current, 2) if current is not None else None,
                    "quality": "immediate",
                    "basis": band.basis,
                    "basis_type": "scientific_guideline",
                    "guideline": band.basis,
                    "guideline_value": band.degraded,
                    "guideline_period": "current",
                    "guideline_exceeded": value > band.degraded,
                    "severity": str(self._classify_air_value(value, band)),
                    "severity_basis": (
                        "scientific_guideline"
                        if value <= band.poor
                        else "adaptive_areas_operational"
                    ),
                    "assessment_quality": "immediate",
                    "scale": "concentration",
                },
            )
            if state in (
                AirQualityState.DEGRADED,
                AirQualityState.POOR,
                AirQualityState.CRITICAL,
            ):
                reasons.append(f"high_{name}")
        for device_class, name in (
            (SensorDeviceClass.AQI, "aqi"),
            (SensorDeviceClass.PM1, "pm1"),
            (SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS_PARTS, "voc_parts"),
        ):
            values = self._values(device_class)
            if values:
                measurements[name] = round(max(values), 2)
                assessments[name] = {
                    "current": round(max(values), 2),
                    "quality": "unsupported_scale",
                    "basis_type": "unclassified",
                }
        return (
            self._worst_valid_air_quality(assessments),
            measurements,
            assessments,
            reasons,
        )

    @staticmethod
    def _valid_assessment_states(
        assessment: dict[str, Any], *, include_instant: bool = False
    ) -> list[AirQualityState]:
        """Return only states backed by the required assessment quality."""
        states: list[AirQualityState] = []
        if assessment.get("assessment_quality") in {
            "sufficient",
            "immediate",
            "precaution_indicator",
        }:
            if isinstance(value := assessment.get("severity"), str):
                with suppress(TypeError, ValueError):
                    states.append(AirQualityState(value))
        if (
            include_instant
            and assessment.get("assessment_method") == "instant_indicative"
        ):
            if isinstance(value := assessment.get("instant_severity"), str):
                with suppress(TypeError, ValueError):
                    states.append(AirQualityState(value))
        if assessment.get("short_term_quality") == "sufficient":
            if isinstance(value := assessment.get("short_term_state"), str):
                with suppress(TypeError, ValueError):
                    states.append(AirQualityState(value))
        return states

    @classmethod
    def _worst_valid_air_quality(
        cls, assessments: dict[str, Any], *, include_instant: bool = True
    ) -> AirQualityState:
        """Return the worst state supported by complete or valid immediate data."""
        worst = AirQualityState.UNKNOWN
        for assessment in assessments.values():
            for severity in cls._valid_assessment_states(
                assessment, include_instant=include_instant
            ):
                if AIR_QUALITY_RANK[severity] > AIR_QUALITY_RANK[worst]:
                    worst = severity
        return worst

    @classmethod
    def _pollutant_state(cls, assessments: dict[str, Any]) -> PollutantState:
        """Return the worst valid classified pollutant severity."""
        return POLLUTANT_STATE_BY_AIR_QUALITY[
            cls._worst_valid_air_quality(assessments, include_instant=False)
        ]

    @classmethod
    def _dominant_indoor_pollutant(cls, assessments: dict[str, Any]) -> str:
        """Return the first worst valid local pollutant deterministically."""
        dominant = "unknown"
        worst = AirQualityState.UNKNOWN
        for name in DOMINANT_POLLUTANT_ORDER:
            assessment = assessments.get(name, {})
            severity = AirQualityState.UNKNOWN
            for candidate in cls._valid_assessment_states(
                assessment, include_instant=False
            ):
                if AIR_QUALITY_RANK[candidate] > AIR_QUALITY_RANK[severity]:
                    severity = candidate
            if AIR_QUALITY_RANK[severity] > AIR_QUALITY_RANK[worst]:
                worst = severity
                dominant = name
        return dominant

    @staticmethod
    def _ventilation_strategy(
        demand: VentilationDemand,
        dominant_pollutant: str,
        air_exchange: AirExchangeSuitability,
        humidity_ventilation: bool,
        moisture_ventilation: str,
        pollutant_mitigation: bool,
    ) -> VentilationStrategy:
        """Choose mitigation without changing the independent indoor demand."""
        ventilation_need = demand in (
            VentilationDemand.RECOMMENDED,
            VentilationDemand.REQUIRED,
            VentilationDemand.URGENT,
        )
        if not ventilation_need and not pollutant_mitigation:
            if demand == VentilationDemand.UNKNOWN:
                return VentilationStrategy.UNKNOWN
            return VentilationStrategy.NONE
        if humidity_ventilation and moisture_ventilation == "unfavorable":
            return VentilationStrategy.AVOID_OUTDOOR_AIR
        if air_exchange in (
            AirExchangeSuitability.FAVORABLE,
            AirExchangeSuitability.ACCEPTABLE,
        ):
            return VentilationStrategy.PASSIVE
        if air_exchange in (
            AirExchangeSuitability.UNFAVORABLE,
            AirExchangeSuitability.HAZARDOUS,
        ):
            if dominant_pollutant in {"pm25", "pm10"}:
                return VentilationStrategy.AVOID_OUTDOOR_AIR
            return VentilationStrategy.FILTERED_MECHANICAL
        if dominant_pollutant == "co2":
            return VentilationStrategy.MECHANICAL
        return VentilationStrategy.UNKNOWN

    @staticmethod
    def _air_cleaning_recommendation(
        pollutant_state: PollutantState,
        dominant_pollutant: str,
        air_exchange: AirExchangeSuitability,
    ) -> AirCleaningRecommendation:
        """Describe whether recirculating cleaning can address the local problem."""
        if dominant_pollutant == "unknown" or pollutant_state == PollutantState.GOOD:
            return AirCleaningRecommendation.NONE
        if pollutant_state == PollutantState.UNKNOWN:
            return AirCleaningRecommendation.UNKNOWN
        if dominant_pollutant in {"pm25", "pm10"}:
            if air_exchange in (
                AirExchangeSuitability.UNFAVORABLE,
                AirExchangeSuitability.HAZARDOUS,
            ):
                return AirCleaningRecommendation.STRONGLY_RECOMMENDED
            return AirCleaningRecommendation.RECOMMENDED
        if dominant_pollutant in {"co2", "voc", "co", "no2", "ozone"}:
            return AirCleaningRecommendation.NOT_EFFECTIVE
        return AirCleaningRecommendation.UNKNOWN

    @staticmethod
    def _pollutant_mitigation_needed(
        pollutant_state: PollutantState, dominant_pollutant: str
    ) -> bool:
        """Return whether a classified non-CO₂ pollutant needs mitigation."""
        return dominant_pollutant not in {"unknown", "co2"} and pollutant_state in (
            PollutantState.ELEVATED,
            PollutantState.POOR,
            PollutantState.CRITICAL,
        )

    def _window_mitigation(
        self,
        *,
        windows_open: bool,
        mitigation_need: bool,
        air_exchange_suitable: bool,
        air_exchange_unsuitable: bool,
        moisture_exchange_unsuitable: bool,
        outdoor_temperature_unfavorable: bool,
        cooling: CoolingState,
    ) -> tuple[WindowRecommendation, list[str]]:
        """Choose a window action from mitigation data only."""
        reasons: list[str] = []
        if air_exchange_unsuitable or moisture_exchange_unsuitable:
            if windows_open:
                return WindowRecommendation.CLOSE, ["ventilation_should_stop"]
            return WindowRecommendation.KEEP_CLOSED, ["window_should_remain_closed"]
        if outdoor_temperature_unfavorable:
            if windows_open:
                return WindowRecommendation.CLOSE, ["ventilation_should_stop"]
            return WindowRecommendation.KEEP_CLOSED, ["window_should_remain_closed"]
        if self._window_ids and (
            (mitigation_need and air_exchange_suitable)
            or cooling == CoolingState.PASSIVE_RECOMMENDED
        ):
            self._had_window_need = mitigation_need and air_exchange_suitable
            if windows_open:
                return WindowRecommendation.NONE, reasons
            return WindowRecommendation.OPEN, ["window_closed"]
        if windows_open and self._had_window_need:
            return WindowRecommendation.CLOSE, ["ventilation_complete"]
        if not windows_open:
            self._had_window_need = False
        return WindowRecommendation.NONE, reasons

    def _ventilation(
        self, co2: float | None, humidity: float | None, sustained: bool, rapid: bool
    ) -> tuple[VentilationDemand, list[str]]:
        reasons: list[str] = []
        demand = VentilationDemand.UNKNOWN
        if co2 is not None:
            if co2 > VENTILATION_POLICY.urgent:
                demand, reasons = VentilationDemand.URGENT, ["very_high_co2"]
            elif co2 > VENTILATION_POLICY.recommended:
                demand, reasons = VentilationDemand.RECOMMENDED, ["high_co2"]
            elif self._ventilation_latched and co2 >= VENTILATION_POLICY.clear:
                demand, reasons = VentilationDemand.RECOMMENDED, ["co2_hysteresis"]
            else:
                demand = VentilationDemand.NOT_REQUIRED
        humidity_high_70 = humidity is not None and humidity > 70
        if humidity is not None and (
            humidity_high_70
            or humidity > HUMIDITY_POLICY.very_high
            or sustained
            or rapid
        ):
            reasons.extend(
                code
                for code, active in (
                    ("high_humidity", humidity > HUMIDITY_POLICY.very_high),
                    ("prolonged_high_humidity", sustained),
                    ("rapid_humidity_rise", rapid),
                    ("humidity_persistent_65", sustained),
                    ("humidity_high_70", humidity_high_70),
                )
                if active
            )
            candidate = (
                VentilationDemand.REQUIRED
                if humidity > HUMIDITY_POLICY.very_high or rapid
                else VentilationDemand.RECOMMENDED
            )
            if self._ventilation_rank(candidate) > self._ventilation_rank(demand):
                demand = candidate
        self._ventilation_latched = demand in (
            VentilationDemand.RECOMMENDED,
            VentilationDemand.REQUIRED,
            VentilationDemand.URGENT,
        )
        if self._ventilation_latched and self.windows_open:
            reasons.append("window_already_open")
        return demand, list(dict.fromkeys(reasons))

    @staticmethod
    def _ventilation_rank(demand: VentilationDemand) -> int:
        return {
            VentilationDemand.UNKNOWN: 0,
            VentilationDemand.NOT_REQUIRED: 1,
            VentilationDemand.RECOMMENDED: 2,
            VentilationDemand.REQUIRED: 3,
            VentilationDemand.URGENT: 4,
        }[demand]

    @property
    def windows_open(self) -> bool:
        """Return whether any relevant window is open."""
        return any(
            (state := self.area.hass.states.get(entity_id)) is not None
            and state.state == STATE_ON
            for entity_id in self._window_ids
        )

    @staticmethod
    def _ventilation_reason(
        text: dict[str, str], reasons: list[str], activity: VentilationActivity
    ) -> str:
        """Return the most actionable localized reason for ventilation demand."""
        for reason, key in (
            (
                "very_high_co2",
                (
                    "ventilation_reason_very_high_co2_continue"
                    if activity == VentilationActivity.VENTILATING
                    else "ventilation_reason_very_high_co2"
                ),
            ),
            ("high_co2", "ventilation_reason_high_co2"),
            ("co2_hysteresis", "ventilation_reason_co2_hysteresis"),
            ("rapid_humidity_rise", "ventilation_reason_rapid_humidity"),
            ("high_humidity", "ventilation_reason_high_humidity"),
            ("prolonged_high_humidity", "ventilation_reason_prolonged_humidity"),
        ):
            if reason in reasons:
                return text[key]
        return text["humidity"]

    @staticmethod
    def _window_keep_closed_context(
        assessment: dict[str, Any], reasons: list[str], text: dict[str, str]
    ) -> tuple[str, str] | None:
        """Return a specific action when the current window advice blocks airing."""
        if assessment["window_recommendation"] != WindowRecommendation.KEEP_CLOSED:
            return None
        if (
            assessment["air_exchange_suitability"] == AirExchangeSuitability.HAZARDOUS
            or "air_exchange_hazardous" in reasons
        ):
            context_key = "window_keep_closed_hazardous"
        elif "outdoor_air_polluted" in reasons:
            context_key = "window_keep_closed_pollution"
        elif "outdoor_air_more_humid" in reasons:
            context_key = "window_keep_closed_humidity"
        elif "outdoor_air_warmer" in reasons:
            context_key = "window_keep_closed_temperature"
        else:
            context_key = "window_keep_closed"
        return context_key, text[context_key]

    @staticmethod
    def _window_close_context(
        assessment: dict[str, Any], reasons: list[str], text: dict[str, str]
    ) -> tuple[str, str] | None:
        """Return the reason-specific action for closing an open window."""
        if assessment["window_recommendation"] != WindowRecommendation.CLOSE:
            return None
        if (
            "ventilation_complete" in reasons
            and "ventilation_should_stop" not in reasons
        ):
            context_key = "window_close"
        elif "air_exchange_hazardous" in reasons:
            context_key = "ventilation_stop_hazardous"
        elif "outdoor_air_polluted" in reasons:
            context_key = "ventilation_stop_pollution"
        elif "outdoor_air_more_humid" in reasons:
            context_key = "ventilation_stop_humidity"
        elif "outdoor_air_warmer" in reasons:
            context_key = "ventilation_stop_temperature"
        else:
            context_key = "ventilation_stop"
        return context_key, text[context_key]

    def _context(self, assessment: dict[str, Any]) -> tuple[str, str]:
        language = (
            "de" if str(self.area.hass.config.language).startswith("de") else "en"
        )
        text = CONTEXT[language]
        air_quality = assessment["air_quality"]
        indoor_reasons = assessment.get("indoor_reason_codes", [])
        mitigation_reasons = assessment.get("mitigation_reason_codes", [])
        reasons = [*indoor_reasons, *mitigation_reasons]
        demand = assessment["ventilation_demand"]
        activity = assessment["ventilation_activity"]
        ventilation_reason = self._ventilation_reason(text, reasons, activity)
        reason_map = {
            "high_co2": "co2",
            "very_high_co2": "co2",
            "high_pm25": "pm25",
            "high_pm25_current": "pm25",
            "high_pm10": "pm10",
            "high_pm10_current": "pm10",
            "high_co": "co",
            "high_co_current": "co",
            "high_no2": "no2",
            "high_no2_current": "no2",
            "high_aqi": "aqi",
            "high_voc": "voc",
        }
        dominant_reason = next(
            (reason_map[reason] for reason in reasons if reason in reason_map),
            "humidity",
        )
        if assessment["health_alert"]:
            return "health_alert", text["health_alert"]
        close_context = self._window_close_context(assessment, reasons, text)
        keep_closed = self._window_keep_closed_context(assessment, reasons, text)

        def with_mitigation(decision: str, message: str) -> tuple[str, str]:
            """Append an outdoor action only after stating the indoor problem."""
            mitigation = close_context or keep_closed
            return (
                decision,
                f"{message} {mitigation[1]}" if mitigation else message,
            )

        if air_quality == AirQualityState.CRITICAL:
            if dominant_reason == "co2":
                if activity == VentilationActivity.VENTILATING:
                    return with_mitigation(
                        "ventilation_continue_urgent",
                        text["ventilation_continue_urgent"].format(
                            reason=ventilation_reason
                        ),
                    )
                return with_mitigation("air_quality_critical", text["air_co2_critical"])
            return with_mitigation(
                "air_quality_critical",
                text["air_critical"].format(reason=text[dominant_reason]),
            )
        if air_quality == AirQualityState.POOR:
            if dominant_reason == "co2":
                if activity == VentilationActivity.VENTILATING:
                    return with_mitigation(
                        "ventilation_continue",
                        text["ventilation_continue"].format(reason=ventilation_reason),
                    )
                return with_mitigation("air_quality_poor", text["air_co2_poor"])
            return with_mitigation(
                "air_quality_poor",
                text["air_poor"].format(reason=text[dominant_reason]),
            )
        if demand == VentilationDemand.URGENT:
            context_key = (
                "ventilation_continue_urgent"
                if activity == VentilationActivity.VENTILATING
                else "ventilation_urgent"
            )
            return with_mitigation(
                context_key, text[context_key].format(reason=ventilation_reason)
            )
        if demand == VentilationDemand.REQUIRED:
            context_key = (
                "ventilation_continue"
                if activity == VentilationActivity.VENTILATING
                else "ventilation_required"
            )
            return with_mitigation(
                context_key, text[context_key].format(reason=ventilation_reason)
            )
        if assessment["mould_risk"] == MouldRiskState.HIGH:
            return "mould_risk_high", text["mould_high"]
        if demand == VentilationDemand.RECOMMENDED:
            context_key = (
                "ventilation_continue"
                if activity == VentilationActivity.VENTILATING
                else "ventilation_recommended"
            )
            return with_mitigation(
                context_key, text[context_key].format(reason=ventilation_reason)
            )
        if any(reason.endswith("_current") for reason in indoor_reasons):
            return with_mitigation(
                "air_quality_provisional",
                text["air_provisional"].format(reason=text[dominant_reason]),
            )
        if close_context:
            return close_context
        if keep_closed:
            return keep_closed
        if any(
            reason.startswith("primary_temperature_sensor_") for reason in reasons
        ) and any(reason.startswith("primary_humidity_sensor_") for reason in reasons):
            return "primary_climate_sources_missing", text["climate_sources_missing"]
        for reason, context_key in (
            (
                "primary_temperature_sensor_not_configured",
                "temperature_not_configured",
            ),
            (
                "primary_temperature_sensor_unavailable",
                "temperature_unavailable",
            ),
            ("primary_humidity_sensor_not_configured", "humidity_not_configured"),
            ("primary_humidity_sensor_unavailable", "humidity_unavailable"),
        ):
            if reason in reasons:
                return reason, text[context_key]
        if "prolonged_high_humidity" in reasons:
            return "humidity_persistent", text["humidity_high"]
        if assessment["window_recommendation"] == WindowRecommendation.OPEN:
            return "window_open", text["window_open"]
        if assessment["comfort"] in (ComfortState.HOT, ComfortState.VERY_HOT):
            cooling_key = {
                CoolingState.PASSIVE_RECOMMENDED: "cool_passive",
                CoolingState.ACTIVE_RECOMMENDED: "cool_active",
            }.get(assessment["cooling"], "cool_unknown")
            return "thermal_discomfort", text["thermal_hot"].format(
                cooling=text[cooling_key]
            )
        capabilities = assessment["capabilities"]
        if all(
            capabilities.get(key) for key in ("temperature", "humidity", "air_quality")
        ):
            return "environment_good", text["good"]
        return "environment_partial", text["partial"]

    @staticmethod
    def _air_exchange_suitability(
        indoor: dict[str, float], outdoor: dict[str, float]
    ) -> tuple[AirExchangeSuitability, dict[str, str], list[str]]:
        """Compare relevant indoor and outdoor pollutants conservatively."""
        comparisons: dict[str, str] = {}
        worse = False
        cleaner = False
        hazardous = False
        for device_class in (
            SensorDeviceClass.PM25,
            SensorDeviceClass.PM10,
            SensorDeviceClass.NITROGEN_DIOXIDE,
            SensorDeviceClass.OZONE,
        ):
            name = POLLUTANT_NAMES[device_class]
            outside = outdoor.get(name)
            if outside is None:
                continue
            inside = indoor.get(name)
            band = AIR_QUALITY_MATRIX[device_class]
            if outside > band.critical:
                comparisons[name] = "hazardous"
                hazardous = True
            elif inside is None:
                comparisons[name] = "worse" if outside > band.degraded else "comparable"
                worse |= outside > band.degraded
            elif outside > inside * 1.1:
                comparisons[name] = "worse"
                worse = True
            elif outside < inside * 0.9:
                comparisons[name] = "cleaner"
                cleaner = True
            else:
                comparisons[name] = "comparable"
        if hazardous:
            return (
                AirExchangeSuitability.HAZARDOUS,
                comparisons,
                ["outdoor_air_polluted", "air_exchange_hazardous"],
            )
        if worse:
            return (
                AirExchangeSuitability.UNFAVORABLE,
                comparisons,
                ["outdoor_air_polluted", "air_exchange_unfavorable"],
            )
        if cleaner:
            return (
                AirExchangeSuitability.FAVORABLE,
                comparisons,
                ["outdoor_air_cleaner"],
            )
        if comparisons:
            return AirExchangeSuitability.ACCEPTABLE, comparisons, []
        return (
            AirExchangeSuitability.UNKNOWN,
            comparisons,
            [],
        )

    def _cooling_recommendation(
        self,
        temperature: float | None,
        comfort: ComfortState,
        outdoor: float | None,
        enthalpy: float | None,
        outdoor_enthalpy: float | None,
        air_exchange: AirExchangeSuitability,
    ) -> tuple[CoolingState, list[str]]:
        """Return cooling advice limited to available windows and fans."""
        if not self.thermal_profile.comfort_relevant:
            return CoolingState.NOT_REQUIRED, []
        if temperature is None:
            return CoolingState.UNKNOWN, []
        if comfort not in (
            ComfortState.WARM,
            ComfortState.HOT,
            ComfortState.VERY_HOT,
        ):
            return CoolingState.NOT_REQUIRED, []
        if outdoor is None:
            return CoolingState.UNKNOWN, ["room_too_warm"]
        outdoor_cooler = outdoor <= temperature - self.cooling_delta
        passive_cooling_suitable = outdoor_cooler and air_exchange in (
            AirExchangeSuitability.FAVORABLE,
            AirExchangeSuitability.ACCEPTABLE,
            AirExchangeSuitability.UNKNOWN,
        )
        moisture_penalty = False
        pollution_penalty = outdoor_cooler and air_exchange not in (
            AirExchangeSuitability.FAVORABLE,
            AirExchangeSuitability.ACCEPTABLE,
            AirExchangeSuitability.UNKNOWN,
        )
        if passive_cooling_suitable and self._window_ids:
            if (
                enthalpy is not None
                and outdoor_enthalpy is not None
                and outdoor_enthalpy >= enthalpy
            ):
                passive_cooling_suitable = False
                moisture_penalty = True
            else:
                return CoolingState.PASSIVE_RECOMMENDED, [
                    "room_too_warm",
                    "outdoor_air_cooler",
                    "passive_cooling_available",
                ]
        return CoolingState.ACTIVE_RECOMMENDED, [
            "room_too_warm",
            ("outdoor_air_cooler" if outdoor_cooler else "outdoor_air_warmer"),
            *(["outdoor_air_moisture_penalty"] if moisture_penalty else []),
            *(["air_exchange_unfavorable"] if pollution_penalty else []),
            "active_cooling_recommended",
        ]

    def set_manual_reference_temperature(self, value: float) -> None:
        """Apply a restored or user-selected manual thermal reference."""
        if self.room_category != RoomCategory.MANUAL:
            return
        self._manual_reference_temperature = value
        self.comfort_min = value + COMFORT_POLICY.cold_offset
        self.comfort_max = value + 4.0
        self.evaluate()

    def evaluate(self, *, trace: bool = True) -> None:
        """Evaluate all available dimensions and notify subscribers."""
        previous_public = self._public_assessment_key(self.assessment)
        self._source_entities = {}
        self._ignored_sources = dict(self._discovery_ignored_sources)
        temperature = self._primary_value(
            self.primary_temperature_entity,
            SensorDeviceClass.TEMPERATURE,
            "temperature",
        )
        humidity = self._primary_value(
            self.primary_humidity_entity,
            SensorDeviceClass.HUMIDITY,
            "humidity",
        )
        comfort, comfort_quality, dew_point, humidex = self._comfort(
            temperature, humidity
        )
        absolute_humidity = (
            self._absolute_humidity(temperature, humidity)
            if temperature is not None and humidity is not None
            else None
        )
        humidity_ratio = (
            self._humidity_ratio(temperature, humidity)
            if temperature is not None and humidity is not None
            else None
        )
        enthalpy = (
            self._enthalpy(temperature, humidity)
            if temperature is not None and humidity is not None
            else None
        )
        surface_temperature = self._surface_temperature()
        surface_humidity = (
            self._surface_humidity(temperature, humidity, surface_temperature)
            if temperature is not None
            and humidity is not None
            and surface_temperature is not None
            else None
        )
        humidity_state = self._humidity(humidity)
        combined_comfort = self._combined_comfort(comfort, humidity_state)
        sustained, rapid, humidity_duration = self._humidity_signals(humidity)
        mould_risk, mould_quality, mould_duration = self._mould_risk(
            temperature, humidity, surface_humidity
        )
        air_quality, pollutants, pollutant_assessments, air_reasons = (
            self._air_quality()
        )
        pollutant_state = self._pollutant_state(pollutant_assessments)
        dominant_indoor_pollutant = self._dominant_indoor_pollutant(
            pollutant_assessments
        )
        if self.is_exterior:
            reasons = [*air_reasons, *self._primary_source_reasons()]
            attention = (
                air_quality == AirQualityState.DEGRADED
                or any(reason.endswith("_current") for reason in air_reasons)
                or humidity_state
                in (HumidityState.ELEVATED, HumidityState.HIGH, HumidityState.VERY_HIGH)
            )
            overall = (
                EnvironmentState.ACTION_REQUIRED
                if air_quality in (AirQualityState.POOR, AirQualityState.CRITICAL)
                else (
                    EnvironmentState.ATTENTION
                    if attention
                    else (
                        EnvironmentState.GOOD
                        if temperature is not None
                        or humidity is not None
                        or bool(pollutants)
                        else EnvironmentState.UNKNOWN
                    )
                )
            )
            dominant = (
                "air_quality_critical"
                if air_quality == AirQualityState.CRITICAL
                else (
                    "air_quality_poor"
                    if air_quality == AirQualityState.POOR
                    else (
                        "environment_good"
                        if overall == EnvironmentState.GOOD
                        else "environment_partial"
                    )
                )
            )
            assessment = {
                "state": overall,
                "humidity": humidity_state,
                "pollutant_state": pollutant_state,
                "air_quality": air_quality,
                "temperature": (
                    round(temperature, 2) if temperature is not None else None
                ),
                "relative_humidity": (
                    round(humidity, 2) if humidity is not None else None
                ),
                "dew_point": round(dew_point, 2) if dew_point is not None else None,
                "absolute_humidity": (
                    round(absolute_humidity, 2)
                    if absolute_humidity is not None
                    else None
                ),
                "humidity_ratio": (
                    round(humidity_ratio, 2) if humidity_ratio is not None else None
                ),
                "enthalpy": round(enthalpy, 2) if enthalpy is not None else None,
                "pollutants": pollutants,
                "pollutant_assessments": pollutant_assessments,
                "source_entities": dict(self._source_entities),
                "ignored_sources": dict(self._ignored_sources),
                "capabilities": {
                    "temperature": temperature is not None,
                    "humidity": humidity is not None,
                    "air_quality": bool(pollutants),
                    **{name: name in pollutants for name in POLLUTANT_NAMES.values()},
                },
                "evaluated_dimensions": [
                    name
                    for name, available in (
                        ("humidity", humidity_state != HumidityState.UNKNOWN),
                        ("air_quality", air_quality != AirQualityState.UNKNOWN),
                    )
                    if available
                ],
                "reason_codes": list(dict.fromkeys(reasons)),
                "dominant_decision": dominant,
                "context": (
                    "Messwerte und Luftqualitätsbewertung des Außenbereichs."
                    if str(self.area.hass.config.language).startswith("de")
                    else "Exterior Area environmental measurements and air quality assessment."
                ),
            }
            assessment.update(environment_recommendation(assessment))
            self.assessment = assessment
            self._trace_primary_status(trace=trace)
            if trace and dominant != self._last_dominant_decision:
                self.area.trace_decision(
                    feature="environment",
                    trigger="area_input_changed",
                    decision=dominant,
                    outcome="evaluated",
                    reason_codes=assessment["reason_codes"],
                )
            self._last_dominant_decision = dominant
            if previous_public != self._public_assessment_key(assessment):
                for subscriber in list(self._subscribers):
                    subscriber()
            return
        co2_values = self._values(SensorDeviceClass.CO2)
        co2 = max(co2_values) if co2_values else None
        ventilation_demand, ventilation_reasons = self._ventilation(
            co2, humidity, sustained, rapid
        )
        indoor_source_entities = dict(self._source_entities)
        indoor_reasons = [
            *air_reasons,
            *ventilation_reasons,
            *self._primary_source_reasons(),
        ]
        if mould_risk == MouldRiskState.ELEVATED:
            indoor_reasons.append("mould_risk_elevated")
        elif mould_risk == MouldRiskState.HIGH:
            indoor_reasons.append("mould_risk_high")
        windows_open = self.windows_open
        ventilation_activity = (
            VentilationActivity.VENTILATING
            if windows_open
            else VentilationActivity.INACTIVE
        )
        outdoor = self._outdoor_temperature()
        outdoor_humidity = self._outdoor_humidity()
        outdoor_pollutants, outdoor_pollutant_assessments = self._outdoor_pollutants()
        air_exchange, pollutant_comparisons, exchange_reasons = (
            self._air_exchange_suitability(pollutants, outdoor_pollutants)
        )
        outdoor_source_entities = {
            key: value
            for key, value in self._source_entities.items()
            if key not in indoor_source_entities
        }
        outdoor_humidity_ratio = (
            self._humidity_ratio(outdoor, outdoor_humidity)
            if outdoor is not None and outdoor_humidity is not None
            else None
        )
        outdoor_enthalpy = (
            self._enthalpy(outdoor, outdoor_humidity)
            if outdoor is not None and outdoor_humidity is not None
            else None
        )
        mitigation_reasons = list(exchange_reasons)

        cooling, cooling_reasons = self._cooling_recommendation(
            temperature,
            comfort,
            outdoor,
            enthalpy,
            outdoor_enthalpy,
            air_exchange,
        )
        mitigation_reasons.extend(cooling_reasons)

        ventilation_need = ventilation_demand in (
            VentilationDemand.RECOMMENDED,
            VentilationDemand.REQUIRED,
            VentilationDemand.URGENT,
        )
        pollutant_mitigation = self._pollutant_mitigation_needed(
            pollutant_state, dominant_indoor_pollutant
        )
        mitigation_need = ventilation_need or pollutant_mitigation
        if air_exchange == AirExchangeSuitability.UNKNOWN and (
            mitigation_need
            or comfort in (ComfortState.WARM, ComfortState.HOT, ComfortState.VERY_HOT)
        ):
            mitigation_reasons.append("outdoor_air_quality_unknown")
        humidity_ventilation = any(
            reason
            in {"high_humidity", "prolonged_high_humidity", "rapid_humidity_rise"}
            for reason in ventilation_reasons
        )
        co2_ventilation = any(
            reason in {"high_co2", "very_high_co2", "co2_hysteresis"}
            for reason in ventilation_reasons
        )
        moisture_ventilation = "unknown"
        if humidity_ratio is not None and outdoor_humidity_ratio is not None:
            moisture_ventilation = (
                "favorable"
                if outdoor_humidity_ratio < humidity_ratio
                else "unfavorable"
            )
            mitigation_reasons.append(
                "outdoor_air_drier"
                if moisture_ventilation == "favorable"
                else "outdoor_air_more_humid"
            )
        air_exchange_suitable = (
            air_exchange
            not in (
                AirExchangeSuitability.UNFAVORABLE,
                AirExchangeSuitability.HAZARDOUS,
            )
            and (
                co2_ventilation
                or not humidity_ventilation
                or moisture_ventilation != "unfavorable"
            )
            and (
                not pollutant_mitigation
                or air_exchange
                in (AirExchangeSuitability.FAVORABLE, AirExchangeSuitability.ACCEPTABLE)
            )
        )
        air_exchange_unsuitable = air_exchange in (
            AirExchangeSuitability.UNFAVORABLE,
            AirExchangeSuitability.HAZARDOUS,
        )
        outdoor_temperature_unfavorable = (
            temperature is not None
            and outdoor is not None
            and self.comfort_max is not None
            and temperature > self.comfort_max
            and outdoor > temperature
        )
        moisture_exchange_unsuitable = (
            ventilation_need
            and humidity_ventilation
            and moisture_ventilation == "unfavorable"
        )
        window, window_reasons = self._window_mitigation(
            windows_open=windows_open,
            mitigation_need=mitigation_need,
            air_exchange_suitable=air_exchange_suitable,
            air_exchange_unsuitable=air_exchange_unsuitable,
            moisture_exchange_unsuitable=moisture_exchange_unsuitable,
            outdoor_temperature_unfavorable=outdoor_temperature_unfavorable,
            cooling=cooling,
        )
        mitigation_reasons.extend(window_reasons)

        ventilation_request = VentilationFanRequest.NONE
        if (
            ventilation_demand in (VentilationDemand.REQUIRED, VentilationDemand.URGENT)
            or rapid
            or any(
                reason in {"very_high_co2", "high_humidity", "rapid_humidity_rise"}
                for reason in indoor_reasons
            )
        ):
            ventilation_request = VentilationFanRequest.HIGH
        elif ventilation_demand == VentilationDemand.RECOMMENDED:
            ventilation_request = VentilationFanRequest.LOW
        if humidity_ventilation and not co2_ventilation and not air_exchange_suitable:
            ventilation_request = VentilationFanRequest.NONE

        ventilation_strategy = self._ventilation_strategy(
            ventilation_demand,
            dominant_indoor_pollutant,
            air_exchange,
            humidity_ventilation,
            moisture_ventilation,
            pollutant_mitigation,
        )
        air_cleaning = self._air_cleaning_recommendation(
            pollutant_state,
            dominant_indoor_pollutant,
            air_exchange,
        )
        if ventilation_strategy == VentilationStrategy.FILTERED_MECHANICAL:
            mitigation_reasons.append("filtered_mechanical_preferred")
        if air_cleaning in (
            AirCleaningRecommendation.RECOMMENDED,
            AirCleaningRecommendation.STRONGLY_RECOMMENDED,
        ):
            mitigation_reasons.append("air_cleaning_preferred")

        circulation_request = CirculationFanRequest.NONE
        if self._circulation_presence():
            circulation_request = {
                ComfortState.WARM: CirculationFanRequest.LOW,
                ComfortState.HOT: CirculationFanRequest.MEDIUM,
                ComfortState.VERY_HOT: CirculationFanRequest.HIGH,
            }.get(comfort, CirculationFanRequest.NONE)

        health_state = (
            self.area.hass.states.get(self.health_entity)
            if self.health_entity
            else None
        )
        health_alert = bool(health_state and health_state.state == STATE_ON)
        if health_alert:
            indoor_reasons.append("health_alert")
        indoor_reasons = list(dict.fromkeys(indoor_reasons))
        mitigation_reasons = list(dict.fromkeys(mitigation_reasons))
        reasons = [*indoor_reasons, *mitigation_reasons]
        critical = (
            health_alert
            or air_quality == AirQualityState.CRITICAL
            or ventilation_demand == VentilationDemand.URGENT
        )
        required = (
            air_quality == AirQualityState.POOR
            or ventilation_demand == VentilationDemand.REQUIRED
            or mould_risk == MouldRiskState.HIGH
        )
        attention = (
            air_quality == AirQualityState.DEGRADED
            or any(reason.endswith("_current") for reason in air_reasons)
            or ventilation_demand == VentilationDemand.RECOMMENDED
            or mould_risk == MouldRiskState.ELEVATED
            or humidity_state
            in (HumidityState.ELEVATED, HumidityState.HIGH, HumidityState.VERY_HIGH)
            or comfort
            not in (
                ComfortState.COMFORTABLE,
                ComfortState.NOT_APPLICABLE,
                ComfortState.UNKNOWN,
            )
        )
        evaluated_dimensions = {
            "comfort": comfort
            not in (ComfortState.UNKNOWN, ComfortState.NOT_APPLICABLE),
            "humidity": humidity_state != HumidityState.UNKNOWN,
            "mould": mould_risk != MouldRiskState.UNKNOWN,
            "air_quality": air_quality != AirQualityState.UNKNOWN,
            "ventilation": ventilation_demand != VentilationDemand.UNKNOWN,
            "cooling": cooling != CoolingState.UNKNOWN,
        }
        overall = (
            EnvironmentState.ACTION_REQUIRED
            if critical or required
            else (
                EnvironmentState.ATTENTION
                if attention
                else (
                    EnvironmentState.GOOD
                    if any(evaluated_dimensions.values())
                    else EnvironmentState.UNKNOWN
                )
            )
        )
        capabilities = {
            "temperature": temperature is not None,
            "humidity": humidity is not None,
            "co2": "co2" in pollutants,
            "pm25": "pm25" in pollutants,
            "pm10": "pm10" in pollutants,
            "pm1": "pm1" in pollutants,
            "voc": "voc" in pollutants,
            "voc_parts": "voc_parts" in pollutants,
            "aqi": "aqi" in pollutants,
            "co": "co" in pollutants,
            "no2": "no2" in pollutants,
            "ozone": "ozone" in pollutants,
            "air_quality": bool(pollutants),
            "windows": bool(self._window_ids),
            "outdoor_temperature": outdoor is not None,
            "outdoor_humidity": outdoor_humidity is not None,
            "surface_temperature": surface_temperature is not None,
            "health": health_state is not None,
        }
        evaluation_quality = (
            "comprehensive"
            if temperature is not None
            and humidity is not None
            and (
                len(pollutants) >= 2
                or outdoor is not None
                or outdoor_humidity is not None
            )
            else (
                "extended"
                if temperature is not None and humidity is not None and bool(pollutants)
                else (
                    "basic"
                    if temperature is not None and humidity is not None
                    else "limited"
                )
            )
        )
        assessment = {
            "state": overall,
            "room_category": self.room_category,
            "thermal_profile": {
                "reference_temperature": self._manual_reference_temperature,
                "activity": self.thermal_profile.activity,
                "basis": self.thermal_profile.basis,
                "basis_type": "scientific_reference_with_operational_offsets",
            },
            "comfort": comfort,
            "temperature_state": comfort,
            "humidity_comfort_state": humidity_state,
            "combined_comfort": combined_comfort,
            "comfort_confidence": comfort_quality,
            "thermal_input_quality": (
                "enhanced"
                if temperature is not None and humidity is not None
                else "basic" if temperature is not None else "unavailable"
            ),
            "humidity": humidity_state,
            "mould_risk": mould_risk,
            "pollutant_state": pollutant_state,
            "air_quality": air_quality,
            # Keep the established attribute as a demand alias for automations.
            "ventilation": ventilation_demand,
            "ventilation_demand": ventilation_demand,
            "ventilation_activity": ventilation_activity,
            "ventilation_strategy": ventilation_strategy,
            "air_cleaning_recommendation": air_cleaning,
            "cooling": cooling,
            "temperature": round(temperature, 2) if temperature is not None else None,
            "relative_humidity": round(humidity, 2) if humidity is not None else None,
            "dew_point": round(dew_point, 2) if dew_point is not None else None,
            "absolute_humidity": (
                round(absolute_humidity, 2) if absolute_humidity is not None else None
            ),
            "humidity_ratio": (
                round(humidity_ratio, 2) if humidity_ratio is not None else None
            ),
            "enthalpy": round(enthalpy, 2) if enthalpy is not None else None,
            "humidex": round(humidex, 2) if humidex is not None else None,
            "apparent_temperature": (
                round(humidex, 2) if humidex is not None else None
            ),
            "mould_quality": mould_quality,
            "mould_warning_duration_seconds": int(mould_duration),
            "outdoor_temperature": round(outdoor, 2) if outdoor is not None else None,
            "outdoor_relative_humidity": (
                round(outdoor_humidity, 2) if outdoor_humidity is not None else None
            ),
            "outdoor_humidity_ratio": (
                round(outdoor_humidity_ratio, 2)
                if outdoor_humidity_ratio is not None
                else None
            ),
            "outdoor_enthalpy": (
                round(outdoor_enthalpy, 2) if outdoor_enthalpy is not None else None
            ),
            "moisture_ventilation": moisture_ventilation,
            "air_exchange_suitability": air_exchange,
            "pollutant_comparisons": pollutant_comparisons,
            "outdoor_pollutants": outdoor_pollutants,
            "outdoor_pollutant_assessments": outdoor_pollutant_assessments,
            "pollutants": pollutants,
            "pollutant_assessments": pollutant_assessments,
            "air_quality_coverage": self.air_quality_coverage(pollutant_assessments),
            "indoor_pollutant_measurements": pollutants,
            "indoor_pollutant_assessments": pollutant_assessments,
            "dominant_indoor_pollutant": dominant_indoor_pollutant,
            "indoor_source_entities": indoor_source_entities,
            "outdoor_source_entities": outdoor_source_entities,
            "source_entities": dict(self._source_entities),
            "ignored_sources": dict(self._ignored_sources),
            "window_recommendation": window,
            "ventilation_fan_request": ventilation_request,
            "circulation_fan_request": circulation_request,
            "capabilities": capabilities,
            "evaluation_quality": evaluation_quality,
            "evaluated_dimensions": sorted(
                key for key, evaluated in evaluated_dimensions.items() if evaluated
            ),
            "health_alert": health_alert,
            "indoor_reason_codes": indoor_reasons,
            "mitigation_reason_codes": mitigation_reasons,
            "reason_codes": reasons,
            "humidity_warning_duration_seconds": int(humidity_duration),
        }
        if surface_temperature is not None:
            assessment["surface_temperature"] = round(surface_temperature, 2)
        if surface_humidity is not None:
            assessment["surface_relative_humidity"] = round(surface_humidity, 2)
        dominant_decision, context = self._context(assessment)
        assessment["dominant_decision"] = dominant_decision
        assessment["context"] = context
        assessment.update(environment_recommendation(assessment))
        self.assessment = assessment
        self._trace_primary_status(trace=trace)
        if trace and dominant_decision != self._last_dominant_decision:
            self.area.trace_decision(
                feature="environment",
                trigger="area_input_changed",
                decision=dominant_decision,
                outcome="evaluated",
                reason_codes=assessment["reason_codes"],
            )
        self._last_dominant_decision = dominant_decision
        if previous_public != self._public_assessment_key(assessment):
            for subscriber in list(self._subscribers):
                subscriber()

    def _ignored_source_counts(self) -> dict[str, int]:
        """Summarize ignored sources without exposing entity identifiers."""
        reasons = (
            source.get("reason", "unknown")
            for source in self.assessment.get("ignored_sources", {}).values()
        )
        return {
            reason: sum(
                source.get("reason", "unknown") == reason
                for source in self.assessment.get("ignored_sources", {}).values()
            )
            for reason in sorted(set(reasons))
        }

    def _source_status(self) -> dict[str, dict[str, str | None]]:
        """Describe structural membership separately from runtime availability."""
        registry = async_get_entity_registry(self.area.hass)
        statuses: dict[str, dict[str, str | None]] = {}
        for source_key, entity_id in (
            ("temperature", self.primary_temperature_entity),
            ("humidity", self.primary_humidity_entity),
        ):
            if not entity_id:
                statuses[source_key] = {
                    "entity_id": None,
                    "status": "missing_configuration",
                }
                continue
            entry = registry.async_get(entity_id)
            state = self.area.hass.states.get(entity_id)
            if entry is None:
                status = "missing_configuration"
            elif state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
                status = "temporarily_unavailable"
            else:
                status = "available"
            statuses[source_key] = {"entity_id": entity_id, "status": status}
        return statuses

    def diagnostics(self) -> dict[str, Any]:
        """Return privacy-safe capabilities, outputs, and recommendations."""
        source_status = self._source_status()
        if self.is_exterior:
            return {
                "source_status": source_status,
                "capabilities": dict(self.assessment.get("capabilities", {})),
                "derived": {
                    key: self.assessment[key]
                    for key in (
                        "temperature",
                        "relative_humidity",
                        "dew_point",
                        "absolute_humidity",
                        "humidity_ratio",
                        "enthalpy",
                    )
                    if self.assessment.get(key) is not None
                },
                "assessment": {
                    key: str(self.assessment.get(key, "unknown"))
                    for key in (
                        "state",
                        "humidity",
                        "pollutant_state",
                        "air_quality",
                    )
                },
                "context": self.assessment.get("context", ""),
                "reason_codes": list(self.assessment.get("reason_codes", [])),
                "pollutant_assessments": self.assessment.get(
                    "pollutant_assessments", {}
                ),
                "air_quality_coverage": self.assessment.get("air_quality_coverage", {}),
                "source_summary": {
                    key: {"mode": value.get("mode", "unknown")}
                    for key, value in self.assessment.get("source_entities", {}).items()
                },
                "ignored_sources": self._ignored_source_counts(),
            }
        derived_keys = (
            "temperature",
            "relative_humidity",
            "dew_point",
            "absolute_humidity",
            "humidity_ratio",
            "enthalpy",
            "humidex",
            "apparent_temperature",
            "surface_temperature",
            "surface_relative_humidity",
            "outdoor_temperature",
            "outdoor_relative_humidity",
            "outdoor_humidity_ratio",
            "outdoor_enthalpy",
        )
        assessment_keys = (
            "state",
            "comfort",
            "comfort_confidence",
            "thermal_input_quality",
            "humidity",
            "mould_risk",
            "pollutant_state",
            "air_quality",
            "ventilation",
            "ventilation_demand",
            "ventilation_activity",
            "ventilation_strategy",
            "air_cleaning_recommendation",
            "cooling",
            "health_alert",
        )
        return {
            "source_status": source_status,
            "capabilities": dict(self.assessment.get("capabilities", {})),
            "derived": {
                key: self.assessment[key]
                for key in derived_keys
                if key in self.assessment and self.assessment[key] is not None
            },
            "assessment": {
                key: str(self.assessment.get(key, "unknown")) for key in assessment_keys
            },
            "recommendations": {
                "recommended_action": str(
                    self.assessment.get("recommended_action", "none")
                ),
                "secondary_actions": list(self.assessment.get("secondary_actions", [])),
                "reason_codes": list(
                    self.assessment.get("recommendation_reason_codes", [])
                ),
                "window": str(self.assessment.get("window_recommendation", "none")),
                "ventilation_strategy": str(
                    self.assessment.get("ventilation_strategy", "unknown")
                ),
                "air_cleaning": str(
                    self.assessment.get("air_cleaning_recommendation", "unknown")
                ),
                "ventilation_fan": str(
                    self.assessment.get("ventilation_fan_request", "none")
                ),
                "circulation_fan": str(
                    self.assessment.get("circulation_fan_request", "none")
                ),
            },
            "context": self.assessment.get("context", ""),
            "indoor_reason_codes": list(self.assessment.get("indoor_reason_codes", [])),
            "mitigation_reason_codes": list(
                self.assessment.get("mitigation_reason_codes", [])
            ),
            "reason_codes": list(self.assessment.get("reason_codes", [])),
            "source_summary": {
                key: {
                    "mode": value.get("mode", "unknown"),
                    "count": len(value.get("entities", [])),
                }
                for key, value in self.assessment.get("source_entities", {}).items()
            },
            "indoor_source_summary": {
                key: {
                    "mode": value.get("mode", "unknown"),
                    "count": len(value.get("entities", [])),
                }
                for key, value in self.assessment.get(
                    "indoor_source_entities", {}
                ).items()
            },
            "outdoor_source_summary": {
                key: {
                    "mode": value.get("mode", "unknown"),
                    "count": len(value.get("entities", [])),
                }
                for key, value in self.assessment.get(
                    "outdoor_source_entities", {}
                ).items()
            },
            "primary_sources": {
                key: {
                    "configured": bool(value.get("configured", False)),
                    "available": bool(value.get("available", False)),
                }
                for key, value in self.assessment.get("source_entities", {}).items()
                if key in ("temperature", "humidity")
            },
            "pollutant_assessments": self.assessment.get("pollutant_assessments", {}),
            "air_quality_coverage": self.assessment.get("air_quality_coverage", {}),
            "indoor_pollutant_assessments": self.assessment.get(
                "indoor_pollutant_assessments", {}
            ),
            "outdoor_pollutant_assessments": self.assessment.get(
                "outdoor_pollutant_assessments", {}
            ),
            "pollutant_comparisons": self.assessment.get("pollutant_comparisons", {}),
            "ignored_sources": self._ignored_source_counts(),
            "pollutant_sources": {
                key: len(value.get("entities", []))
                for key, value in self.assessment.get("source_entities", {}).items()
                if key in POLLUTANT_NAMES.values() and value.get("entities")
            },
            "humidity_warning_duration_seconds": self.assessment.get(
                "humidity_warning_duration_seconds", 0
            ),
        }

    def unload(self) -> None:
        """Release listeners, subscribers, and bounded histories."""
        if self._remove_evaluation_timer is not None:
            self._remove_evaluation_timer()
            self._remove_evaluation_timer = None
        if self._remove_outdoor_listener is not None:
            self._remove_outdoor_listener()
            self._remove_outdoor_listener = None
        for remove_listener in self._listeners:
            remove_listener()
        self._listeners.clear()
        self._subscribers.clear()
        self._humidity_history.clear()
        for history in self._pollutant_history.values():
            history.clear()
        self._last_pollutant_sample.clear()
