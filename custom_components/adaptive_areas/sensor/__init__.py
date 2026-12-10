"""Sensor controls for adaptive areas."""

from collections import Counter
from dataclasses import dataclass
from collections.abc import Callable
from datetime import datetime
import logging
from typing import Any

from homeassistant.helpers.device_registry import EVENT_DEVICE_REGISTRY_UPDATED
from homeassistant.helpers.entity_registry import EVENT_ENTITY_REGISTRY_UPDATED
from homeassistant.components.sensor.const import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    ATTR_UNIT_OF_MEASUREMENT,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.adaptive_areas.base.adaptive import (
    AdaptiveArea,
    AdaptiveMetaArea,
)
from custom_components.adaptive_areas.helpers.global_entities import (
    KIND_AGGREGATES,
    area_provides,
)
from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_EXCLUDE_ENTITIES,
    CONF_FEATURE_AGGREGATION,
    CONF_INCLUDE_ENTITIES,
    AdaptiveAreasFeatureInfoAggregates,
    AdaptiveAreasFeatureInfoEnvironment,
)
from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.helpers.aggregate_selection import (
    effective_aggregate_classes,
    minimum_source_count,
)
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from custom_components.adaptive_areas.helpers.sources import (
    area_entity_ids,
    current_area_entity_ids,
    entity_device_class,
)
from custom_components.adaptive_areas.sensor.base import (
    AreaEnergyAggregateSensor,
    AreaSensorGroupSensor,
)
from custom_components.adaptive_areas.util import cleanup_removed_entries
from custom_components.adaptive_areas.runtime_data import AdaptiveAreasConfigEntry

_LOGGER = logging.getLogger(__name__)


# Entities of this platform are event driven (no polling, no coordinator) and own no
# device or service connection. Limiting concurrent actions would only queue unrelated
# Areas and could deadlock a group that forwards to another Adaptive Areas entity.
PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class AggregateSourceGroup:
    """Discovered sources for one aggregate device class."""

    device_class: str
    entity_ids: list[str]
    unit_of_measurement: str


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: AdaptiveAreasConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the area sensor config entry."""
    for area in get_runtime_areas_for_entry(hass, config_entry):
        await _async_setup_area(hass, area, async_add_entities)


async def _async_setup_area(
    hass: HomeAssistant,
    area: AdaptiveArea,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up sensors for one runtime Area."""

    entities_to_add: list[Entity] = []

    aggregate_manager: AreaAggregateSensorManager | None = None
    if area.has_feature(CONF_FEATURE_AGGREGATION) and area_provides(
        area, KIND_AGGREGATES
    ):
        aggregate_manager = AreaAggregateSensorManager(area)
        entities_to_add.extend(aggregate_manager.create_sensors())

    if area.environment is not None:
        entities_to_add.append(EnvironmentSensor(area))

    if entities_to_add:
        async_add_entities(entities_to_add)

    if aggregate_manager is not None:
        aggregate_manager.async_start(async_add_entities)

    if SENSOR_DOMAIN in area.adaptive_entities:
        cleanup_removed_entries(
            area.hass, entities_to_add, area.adaptive_entities[SENSOR_DOMAIN]
        )


def aggregate_candidate_ids(area: AdaptiveArea) -> set[str]:
    """Return every sensor that may become a source, with or without a state yet."""
    entity_ids = area_entity_ids(
        area.hass, area.hass_config, area.config, domain=SENSOR_DOMAIN
    )
    entity_ids.update(
        current_area_entity_ids(
            area.hass,
            area.config,
            (
                entity[ATTR_ENTITY_ID]
                for entity in area.entities.get(SENSOR_DOMAIN, [])
                if isinstance(entity.get(ATTR_ENTITY_ID), str)
            ),
        )
    )
    return entity_ids


def aggregate_source_candidates(
    area: AdaptiveArea, allowed: list[str]
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Return the suitable sources and their units per allowed device class.

    A suitable source has the device class and a unit of measurement. The minimum
    number of sources is not applied here; the panel counts sources with this too.
    """
    eligible_entities: dict[str, list[str]] = {}
    unit_of_measurement_map: dict[str, list[str]] = {}

    entity_ids = aggregate_candidate_ids(area)

    for entity_id in sorted(entity_ids):
        device_class = entity_device_class(area.hass, entity_id)
        if device_class is None or device_class not in allowed:
            _LOGGER.debug(
                "Entity %s does not have device_class defined",
                entity_id,
            )
            continue

        entity_state = area.hass.states.get(entity_id)
        if (
            entity_state is None
            or ATTR_UNIT_OF_MEASUREMENT not in entity_state.attributes
            or not entity_state.attributes[ATTR_UNIT_OF_MEASUREMENT]
        ):
            _LOGGER.debug(
                "Entity %s does not have unit_of_measurement defined",
                entity_id,
            )
            continue

        # Dictionary of sensors by device class.
        if device_class not in eligible_entities:
            eligible_entities[device_class] = []

        # Dictionary of seen unit of measurements by device class.
        if device_class not in unit_of_measurement_map:
            unit_of_measurement_map[device_class] = []

        unit_of_measurement_map[device_class].append(
            entity_state.attributes[ATTR_UNIT_OF_MEASUREMENT]
        )
        eligible_entities[device_class].append(entity_id)

    return eligible_entities, unit_of_measurement_map


def discover_aggregate_source_groups(area: AdaptiveArea) -> list[AggregateSourceGroup]:
    """Discover aggregate source groups for the area."""
    if not area.has_feature(CONF_FEATURE_AGGREGATION):
        return []

    # Selected classes plus the classes enabled features depend on.
    allowed = effective_aggregate_classes(
        area.config.get(CONF_ENABLED_FEATURES), SENSOR_DOMAIN
    )
    eligible_entities, unit_of_measurement_map = aggregate_source_candidates(
        area, allowed
    )

    groups: list[AggregateSourceGroup] = []
    for device_class, entities in eligible_entities.items():
        # Configured minimum, or one source for an aggregate another feature needs.
        if len(entities) < minimum_source_count(
            area.config.get(CONF_ENABLED_FEATURES), SENSOR_DOMAIN, device_class
        ):
            continue

        _LOGGER.debug(
            "%s: Creating aggregate sensor for device_class '%s' with %d entities",
            area.slug,
            device_class,
            len(entities),
        )

        try:
            # Infer most-popular unit of measurement
            unit_of_measurements = Counter(unit_of_measurement_map[device_class])
            most_common_unit_of_measurement = unit_of_measurements.most_common(1)[0][0]

            groups.append(
                AggregateSourceGroup(
                    device_class=device_class,
                    entity_ids=entities,
                    unit_of_measurement=most_common_unit_of_measurement,
                ),
            )
        except Exception as e:  # pylint: disable=broad-exception-caught
            _LOGGER.error(
                "%s: Error discovering '%s' aggregate sensor: %s",
                area.slug,
                device_class,
                str(e),
            )

    return groups


def create_aggregate_sensors(area: AdaptiveArea) -> list[Entity]:
    """Create the aggregate sensors for the area."""
    aggregates: list[Entity] = []
    for group in discover_aggregate_source_groups(area):
        aggregates.append(_create_aggregate_sensor(area, group))
    return aggregates


class AreaAggregateSensor(AreaSensorGroupSensor):
    """Aggregate sensor for the area."""

    feature_info = AdaptiveAreasFeatureInfoAggregates()


def _create_aggregate_sensor(
    area: AdaptiveArea, group: AggregateSourceGroup
) -> AreaAggregateSensor | AreaEnergyAggregateSensor:
    """Create the appropriate implementation for an aggregate group."""
    sensor_class = (
        AreaEnergyAggregateSensor
        if group.device_class == SensorDeviceClass.ENERGY
        else AreaAggregateSensor
    )
    return sensor_class(
        area=area,
        device_class=group.device_class,
        entity_ids=group.entity_ids,
        unit_of_measurement=group.unit_of_measurement,
    )


class AreaAggregateSensorManager:
    """Refresh area aggregate sensors when source metadata becomes available."""

    def __init__(self, area: AdaptiveArea) -> None:
        """Initialize the aggregate sensor manager."""
        self.area = area
        self._sensors: dict[str, AreaAggregateSensor | AreaEnergyAggregateSensor] = {}
        self._known_source_ids: set[str] = set()
        self._remove_source_listener: Callable[[], None] | None = None
        self._remove_refresh_timer: Callable[[], None] | None = None
        self._pending_add_entities: AddConfigEntryEntitiesCallback | None = None
        self._pending_prune_missing = False

    def create_sensors(self) -> list[AreaAggregateSensor | AreaEnergyAggregateSensor]:
        """Create initial aggregate sensors."""
        sensors = []
        for group in discover_aggregate_source_groups(self.area):
            sensor = _create_aggregate_sensor(self.area, group)
            self._sensors[group.device_class] = sensor
            self._known_source_ids.update(group.entity_ids)
            sensors.append(sensor)
        self._refresh_known_source_ids()
        return sensors

    @callback
    def async_start(self, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
        """Start listening for source discovery changes."""
        self._refresh_source_listener()
        self.area.hass_config.async_on_unload(self._cleanup)
        self.area.hass_config.async_on_unload(
            self.area.hass.bus.async_listen(
                EVENT_ENTITY_REGISTRY_UPDATED,
                self._registry_changed,
            )
        )
        self.area.hass_config.async_on_unload(
            self.area.hass.bus.async_listen(
                EVENT_DEVICE_REGISTRY_UPDATED,
                self._registry_changed,
            )
        )
        if isinstance(self.area, AdaptiveMetaArea):
            # The children of a Meta Area are loaded after their entities register,
            # which can be after the registry event: look again once they are known.
            self.area.hass_config.async_on_unload(
                self.area.async_add_sources_listener(self._sources_loaded)
            )
        self._schedule_refresh(async_add_entities)

    @callback
    def _sources_loaded(self) -> None:
        """Watch the sources a Meta Area has just learned about."""
        self._refresh_known_source_ids()
        self._schedule_refresh(prune_missing=False)

    @callback
    def _refresh_known_source_ids(self) -> None:
        """Refresh all registry-known Area sensor candidates."""
        # The same candidates discovery looks at: a sensor that has no state yet is
        # watched too, so its first state completes the aggregate.
        known = aggregate_candidate_ids(self.area)
        if known == self._known_source_ids and self._remove_source_listener:
            return
        self._known_source_ids = known
        self._refresh_source_listener()

    @callback
    def _refresh_source_listener(self) -> None:
        """Listen only to current Area sensor candidates."""
        if self._remove_source_listener is not None:
            self._remove_source_listener()
            self._remove_source_listener = None
        if self._known_source_ids:
            self._remove_source_listener = async_track_state_change_event(
                self.area.hass, sorted(self._known_source_ids), self._state_changed
            )

    @callback
    def _cleanup(self) -> None:
        """Cancel dynamic listeners and pending discovery work."""
        if self._remove_source_listener is not None:
            self._remove_source_listener()
            self._remove_source_listener = None
        if self._remove_refresh_timer is not None:
            self._remove_refresh_timer()
            self._remove_refresh_timer = None

    @callback
    def _state_changed(self, event: Event[Any]) -> None:
        """Refresh discovery when a known candidate gains useful metadata."""
        entity_id = event.data.get(ATTR_ENTITY_ID)
        if entity_id not in self._known_source_ids:
            return
        old_state = event.data.get("old_state")
        new_state = event.data.get("new_state")
        if new_state is None:
            return
        if (
            old_state is not None
            # A source that was not readable and now is, may be a known source that
            # starts late: look again even when its attributes did not change.
            and old_state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        ) and (
            old_state.attributes.get(ATTR_DEVICE_CLASS)
            == new_state.attributes.get(ATTR_DEVICE_CLASS)
            and old_state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
            == new_state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        ):
            return
        if new_state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return
        self._schedule_refresh(prune_missing=False)

    @callback
    def _registry_changed(self, _event: Event[Any]) -> None:
        """Refresh discovery after registry membership may have changed."""
        self._refresh_known_source_ids()
        self._forget_removed_sources(_event)
        self._schedule_refresh(prune_missing=True)

    @callback
    def _forget_removed_sources(self, event: Event[Any]) -> None:
        """Follow renames and drop stored energy readings of sources whose removal is proven.

        A source without a state is not removed. Proof is a deleted registry entry, a
        configured exclusion, or (for an Area, not a Meta Area, whose list is loaded
        later) an update that moved its registry entry elsewhere or disabled it. A
        newly created entry is no proof: its Area is assigned right afterwards.
        """
        sensor = self._sensors.get(SensorDeviceClass.ENERGY)
        if not isinstance(sensor, AreaEnergyAggregateSensor):
            return
        old_id = event.data.get("old_entity_id")
        new_id = event.data.get(ATTR_ENTITY_ID)
        if isinstance(old_id, str) and isinstance(new_id, str):
            sensor.async_rename_source(old_id, new_id)
        removed: set[str] = set()
        entity_id = event.data.get(ATTR_ENTITY_ID)
        if event.data.get("action") == "remove" and isinstance(entity_id, str):
            removed.add(entity_id)
        excluded = set(self.area.config.get(CONF_EXCLUDE_ENTITIES, []))
        stored = set(sensor.stored_source_ids)
        removed |= stored & excluded
        changes = event.data.get("changes")
        moved = (
            event.data.get("action") == "update"
            and isinstance(changes, dict)
            and bool({"area_id", "disabled_by"} & set(changes))
        )
        # Only the entity of this very event can have been moved: another entity's
        # update says nothing about a source that merely has no Area yet.
        if (
            moved
            and isinstance(entity_id, str)
            and entity_id in stored
            and not isinstance(self.area, AdaptiveMetaArea)
        ):
            registry = er.async_get(self.area.hass)
            explicit = set(self.area.config.get(CONF_INCLUDE_ENTITIES, []))
            if (
                entity_id not in aggregate_candidate_ids(self.area)
                and entity_id not in explicit
                and registry.async_get(entity_id) is not None
            ):
                removed.add(entity_id)
        if removed:
            sensor.async_forget_sources(removed & stored)

    @callback
    def _schedule_refresh(
        self,
        async_add_entities: AddConfigEntryEntitiesCallback | None = None,
        *,
        prune_missing: bool = False,
    ) -> None:
        """Coalesce registry and metadata bursts into one discovery pass."""
        if async_add_entities is not None:
            self._pending_add_entities = async_add_entities
        self._pending_prune_missing |= prune_missing
        if self._remove_refresh_timer is not None:
            return

        @callback
        def _run(_now: datetime | None = None) -> None:
            self._remove_refresh_timer = None
            # Kept for the lifetime of the platform (like the binary sensor manager):
            # an aggregate discovered later, for example the first source of a type
            # another feature needs, must be added too.
            add_entities = self._pending_add_entities
            prune = self._pending_prune_missing
            self._pending_prune_missing = False
            self.async_refresh(add_entities, prune_missing=prune)

        handle = self.area.hass.loop.call_soon(_run)
        self._remove_refresh_timer = handle.cancel

    @callback
    def async_refresh(
        self,
        async_add_entities: AddConfigEntryEntitiesCallback | None = None,
        *,
        prune_missing: bool = False,
    ) -> None:
        """Refresh existing aggregate sensors and add newly discovered ones."""
        new_sensors: list[AreaAggregateSensor | AreaEnergyAggregateSensor] = []
        seen_device_classes: set[str] = set()
        for group in discover_aggregate_source_groups(self.area):
            seen_device_classes.add(group.device_class)
            self._known_source_ids.update(group.entity_ids)
            if group.device_class in self._sensors:
                entity_ids = group.entity_ids
                if not prune_missing:
                    entity_ids = sorted(
                        {
                            *self._sensors[group.device_class].source_entity_ids,
                            *group.entity_ids,
                        }
                    )
                self._sensors[group.device_class].async_set_entity_ids(entity_ids)
                continue
            sensor = _create_aggregate_sensor(self.area, group)
            self._sensors[group.device_class] = sensor
            new_sensors.append(sensor)
        if prune_missing:
            for device_class, sensor in self._sensors.items():
                if device_class not in seen_device_classes:
                    sensor.async_set_entity_ids([])
        if new_sensors and async_add_entities is not None:
            async_add_entities(new_sensors)


class EnvironmentSensor(AdaptiveEntity, SensorEntity):
    """Expose Area Climate assessment under stable environment IDs."""

    feature_info = AdaptiveAreasFeatureInfoEnvironment()
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["off", "on"]

    def __init__(self, area: AdaptiveArea) -> None:
        """Initialize the Environment sensor."""
        AdaptiveEntity.__init__(self, area, domain=SENSOR_DOMAIN)
        SensorEntity.__init__(self)
        self._last_public_state: tuple[str, tuple[tuple[str, object], ...]] | None = (
            None
        )

    async def async_added_to_hass(self) -> None:
        """Subscribe to assessment transitions."""
        await super().async_added_to_hass()
        assert self.area.environment is not None
        self.async_on_remove(
            self.area.environment.register_listener(self._assessment_changed)
        )
        self._assessment_changed()

    def _build_public_environment_state(  # noqa: C901
        self, assessment: dict[str, Any]
    ) -> tuple[str, dict[str, object]]:
        """Map the internal assessment to a small qualitative public state."""
        german = str(self.hass.config.language).startswith("de")
        values = {
            "comfortable": "angenehm" if german else "comfortable",
            "cold": "zu kalt" if german else "too cold",
            "cool": "kühl" if german else "cool",
            "warm": "zu warm" if german else "too warm",
            "hot": "zu warm" if german else "too warm",
            "very_hot": "zu warm" if german else "too warm",
            "very_dry": "zu niedrig" if german else "too low",
            "dry": "zu niedrig" if german else "too low",
            "normal": "normal",
            "elevated": "erhöht" if german else "elevated",
            "high": "zu hoch" if german else "too high",
            "very_high": "sehr hoch" if german else "very high",
            "good": "gut" if german else "good",
            "degraded": "eingeschränkt" if german else "limited",
            "poor": "schlecht" if german else "poor",
            "critical": "kritisch" if german else "critical",
            "low": "gering" if german else "low",
        }
        comfort = str(assessment.get("comfort", ""))
        humidity = str(assessment.get("humidity", ""))
        air_quality = str(
            assessment.get("air_quality", assessment.get("pollutant_state", ""))
        )
        pollutant_state = str(assessment.get("pollutant_state", ""))
        mould_risk = str(assessment.get("mould_risk", ""))
        recommendation_codes = [
            str(assessment.get("recommended_action", "none")),
            *[str(action) for action in assessment.get("secondary_actions", [])],
        ]
        reason_code_list = [str(code) for code in assessment.get("reason_codes", [])]
        reason_codes = set(reason_code_list)
        mitigation_reason_codes = {
            str(code) for code in assessment.get("mitigation_reason_codes", [])
        }
        prioritized_notices: list[tuple[int, str]] = []

        def add_notice(priority: int, notice: str) -> None:
            if notice not in {value for _rank, value in prioritized_notices}:
                prioritized_notices.append((priority, notice))

        notice_map = {
            "humidity_high": (
                "Luftfeuchtigkeit zu hoch" if german else "Humidity too high"
            ),
            "humidity_very_high": (
                "Luftfeuchtigkeit sehr hoch" if german else "Humidity very high"
            ),
            "humidity_dry": (
                "Luftfeuchtigkeit zu niedrig" if german else "Humidity too low"
            ),
            "high_co2": "CO₂ erhöht" if german else "CO₂ elevated",
            "co2_critical": "CO₂ sehr hoch" if german else "CO₂ very high",
            "high_pm25": "Feinstaub erhöht" if german else "PM2.5 elevated",
            "high_pm10": "Feinstaub erhöht" if german else "PM10 elevated",
            "high_voc": "VOC erhöht" if german else "VOC elevated",
            "high_humidity": (
                "Lüften empfohlen: Die Luftfeuchtigkeit ist zu hoch."
                if german
                else "Ventilation recommended: Humidity is too high."
            ),
            "prolonged_high_humidity": (
                "Lüften empfohlen: Die Luftfeuchtigkeit ist anhaltend hoch."
                if german
                else "Ventilation recommended: Humidity has remained high."
            ),
            "rapid_humidity_rise": (
                "Lüften empfohlen: Die Luftfeuchtigkeit steigt schnell."
                if german
                else "Ventilation recommended: Humidity is rising rapidly."
            ),
            "mould_risk_elevated": (
                "Schimmelrisiko erhöht" if german else "Elevated mould risk"
            ),
            "mould_risk_high": "Schimmelrisiko hoch" if german else "High mould risk",
            "primary_temperature_sensor_unavailable": (
                "Temperaturdaten fehlen" if german else "Temperature data missing"
            ),
            "primary_humidity_sensor_unavailable": (
                "Luftfeuchtedaten fehlen" if german else "Humidity data missing"
            ),
        }
        pollutant_names = {
            "co2": "CO₂",
            "pm25": "PM2.5",
            "pm10": "PM10",
            "no2": "Stickstoffdioxid" if german else "nitrogen dioxide",
            "co": "Kohlenmonoxid" if german else "carbon monoxide",
            "ozone": "Ozon" if german else "ozone",
            "voc": "VOC",
            "voc_parts": "VOC",
            "aqi": "AQI",
            "pm1": "PM1",
        }
        pollutant_reasons = {
            "high_co2": "co2",
            "very_high_co2": "co2",
            "co2_hysteresis": "co2",
            "high_pm25": "pm25",
            "high_pm25_current": "pm25",
            "high_pm10": "pm10",
            "high_pm10_current": "pm10",
            "high_no2": "no2",
            "high_no2_current": "no2",
            "high_co": "co",
            "high_co_current": "co",
            "high_ozone": "ozone",
            "high_ozone_current": "ozone",
            "high_voc": "voc",
            "high_aqi": "aqi",
        }

        pollutant_causes = list(
            dict.fromkeys(
                pollutant_reasons[code]
                for code in reason_code_list
                if code in pollutant_reasons
            )
        )
        dominant = str(assessment.get("dominant_indoor_pollutant", ""))
        if dominant in pollutant_causes:
            pollutant_causes.remove(dominant)
            pollutant_causes.insert(0, dominant)
        cause_labels = [pollutant_names[cause] for cause in pollutant_causes[:2]]
        very_high_causes = {
            pollutant_reasons[code]
            for code in reason_code_list
            if code.startswith("very_high_") and code in pollutant_reasons
        }
        air_quality_problem = air_quality in {"degraded", "poor", "critical"}
        if air_quality_problem and cause_labels:
            quality_label = {
                "degraded": "eingeschränkt" if german else "limited",
                "poor": "schlecht" if german else "poor",
                "critical": "kritisch" if german else "critical",
            }[air_quality]
            if len(cause_labels) == 1:
                cause_text = (
                    f"{cause_labels[0]} ist "
                    f"{'sehr hoch' if pollutant_causes[0] in very_high_causes else 'erhöht'}."
                    if german
                    else f"{cause_labels[0]} is "
                    f"{'very high' if pollutant_causes[0] in very_high_causes else 'elevated'}."
                )
            else:
                cause_text = (
                    f"{' und '.join(cause_labels)} sind erhöht."
                    if german
                    else f"{' and '.join(cause_labels)} are elevated."
                )
            if german:
                add_notice(
                    10,
                    f"Luftqualität {quality_label}: {cause_text}",
                )
            else:
                add_notice(
                    10,
                    f"Air quality {quality_label}: {cause_text}",
                )
        elif cause_labels:
            if len(cause_labels) == 1:
                cause_text = (
                    f"{cause_labels[0]} ist "
                    f"{'sehr hoch' if pollutant_causes[0] in very_high_causes else 'erhöht'}."
                    if german
                    else f"{cause_labels[0]} is "
                    f"{'very high' if pollutant_causes[0] in very_high_causes else 'elevated'}."
                )
            else:
                cause_text = (
                    f"{' und '.join(cause_labels)} sind erhöht."
                    if german
                    else f"{' and '.join(cause_labels)} are elevated."
                )
            add_notice(
                20,
                cause_text,
            )

        for code in reason_code_list:
            if code in notice_map and code not in pollutant_reasons:
                priority = (
                    40 if code in {"mould_risk_elevated", "mould_risk_high"} else 50
                )
                add_notice(priority, notice_map[code])

        mould_notice = {
            "mould_risk_elevated": (
                "Schimmelrisiko erhöht" if german else "Elevated mould risk"
            ),
            "mould_risk_high": "Schimmelrisiko hoch" if german else "High mould risk",
        }
        mould_code = next(
            (
                code
                for code in ("mould_risk_high", "mould_risk_elevated")
                if code in reason_codes
            ),
            None,
        )
        humidity_reason = next(
            (
                code
                for code in (
                    "prolonged_high_humidity",
                    "high_humidity",
                    "rapid_humidity_rise",
                )
                if code in reason_codes
            ),
            None,
        )
        if humidity_reason and mould_code:
            add_notice(
                40,
                (
                    "Luftfeuchtigkeit ist anhaltend zu hoch; Schimmelrisiko erhöht."
                    if german
                    else "Humidity has remained high; mould risk is elevated."
                ),
            )
        elif mould_code:
            add_notice(40, mould_notice[mould_code])
        elif humidity_reason:
            add_notice(50, notice_map[humidity_reason])

        for code in reason_code_list:
            if code.startswith("primary_") and code in notice_map:
                add_notice(80, notice_map[code])

        if "outdoor_air_drier" in mitigation_reason_codes:
            add_notice(
                70,
                (
                    "Lüften empfohlen: Die Außenluft unterstützt den Feuchteabbau."
                    if german
                    else "Ventilation recommended: Outdoor air supports moisture removal."
                ),
            )
        recommended_action = str(assessment.get("recommended_action", "none"))
        if recommended_action == "short_ventilate":
            add_notice(
                30,
                (
                    "CO₂ ist sehr hoch, die Außenluft jedoch belastet; nur kurz lüften."
                    if german
                    else "CO₂ is very high, but outdoor air is polluted; ventilate only briefly."
                ),
            )
        elif (
            recommended_action in {"ventilate", "reduce_humidity"}
            and not humidity_reason
            and not prioritized_notices
        ):
            add_notice(
                30,
                (
                    "Lüften empfohlen: Die Innenluft sollte ausgetauscht werden."
                    if german
                    else "Ventilation recommended: Indoor air should be exchanged."
                ),
            )
        elif recommended_action == "close_windows" and not mitigation_reason_codes:
            add_notice(
                70,
                (
                    "Fenster besser geschlossen halten: Der Luftaustausch ist derzeit ungünstig."
                    if german
                    else "Keep the windows closed: Air exchange is currently unfavorable."
                ),
            )
        elif {
            "outdoor_air_more_humid",
            "outdoor_air_quality_unknown",
        } & mitigation_reason_codes:
            add_notice(
                70,
                (
                    "Lüften derzeit ungünstig: Die Außenluft unterstützt den Feuchteabbau nicht."
                    if german
                    else "Ventilation is currently unfavorable: Outdoor air does not support moisture removal."
                ),
            )
        coverage = assessment.get("air_quality_coverage", {})
        expected = [str(value) for value in coverage.get("expected", [])]
        available = [str(value) for value in coverage.get("available", [])]
        unavailable = [
            str(value) for value in coverage.get("temporarily_unavailable", [])
        ]

        def _pollutant_list(capabilities: list[str]) -> str:
            labels = [
                pollutant_names.get(capability, capability)
                for capability in capabilities
            ]
            if len(labels) < 2:
                return "".join(labels)
            conjunction = " und " if german else " and "
            return f"{', '.join(labels[:-1])}{conjunction}{labels[-1]}"

        if unavailable and available:
            if german:
                add_notice(
                    90,
                    "Luftqualität eingeschränkt bewertet: "
                    f"Bewertung anhand von {_pollutant_list(available)}; "
                    f"{_pollutant_list(unavailable)} ist derzeit nicht verfügbar.",
                )
            else:
                add_notice(
                    90,
                    "Air quality assessed with limited coverage: "
                    f"assessment based on {_pollutant_list(available)}; "
                    f"{_pollutant_list(unavailable)} currently unavailable.",
                )
        elif expected and not available:
            if german:
                add_notice(
                    90,
                    "Luftqualität derzeit nicht bewertbar: "
                    f"{_pollutant_list(expected)} sind nicht verfügbar.",
                )
            else:
                add_notice(
                    90,
                    "Air quality currently unavailable: "
                    f"{_pollutant_list(expected)} are unavailable.",
                )
        notices = [
            notice
            for _index, (_priority, notice) in sorted(
                enumerate(prioritized_notices), key=lambda item: item[1][0]
            )[:3]
        ]
        problem = (
            comfort in {"cold", "warm", "hot", "very_hot"}
            or humidity in {"very_dry", "dry", "high", "very_high"}
            or air_quality in {"degraded", "poor", "critical"}
            or pollutant_state in {"elevated", "poor", "critical"}
            or mould_risk in {"elevated", "high"}
            or any(code not in {"none", "monitor"} for code in recommendation_codes)
            or any(
                any(token in code for token in ("high", "critical", "elevated", "poor"))
                for code in reason_codes
            )
        )
        attributes: dict[str, object] = {}
        for key, value in (
            ("comfort", values.get(comfort)),
            ("humidity", values.get(humidity)),
            ("air_quality", values.get(air_quality)),
            ("mould_risk", values.get(mould_risk)),
        ):
            if value is not None:
                attributes[key] = value
        if notices:
            attributes["notices"] = notices
        assert self.area.environment is not None
        used_sensors = self.area.environment.public_used_sensors()
        if used_sensors:
            attributes["used_sensors"] = used_sensors
        return ("on" if problem else "off"), attributes

    def _assessment_changed(self) -> None:
        """Publish only the qualitative, user-facing environment statement."""
        if self.area.environment is None:
            return
        state, attributes = self._build_public_environment_state(
            self.area.environment.assessment
        )
        public = (state, tuple(sorted(attributes.items())))
        if public == self._last_public_state:
            return
        self._last_public_state = public
        self._attr_native_value = state
        self._attr_extra_state_attributes = attributes
        self.async_write_ha_state()
