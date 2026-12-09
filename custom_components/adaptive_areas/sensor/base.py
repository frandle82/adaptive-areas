"""Base classes for sensor component."""

import logging
import math
from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.components.group.sensor import SensorGroup
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor.const import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.const import (
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfEnergy,
)
from homeassistant.core import Event, EventStateChangedData, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.helpers.energy_data import (
    ENERGY_STORAGE_KEY,
    CYCLE_STARTED,
    ENERGY_STORAGE_VERSION,
    EnergyData,
    async_assess,
    async_mark,
    async_write,
    was_registered,
)
from custom_components.adaptive_areas.repairs import (
    async_clear_energy_data,
    async_report_energy_data,
)
from custom_components.adaptive_areas.helpers.aggregate_catalog import (
    sensor_aggregation_method,
)
from custom_components.adaptive_areas.const import (
    AGGREGATE_MODE_TOTAL_INCREASING_SENSOR,
    AGGREGATE_MODE_TOTAL_SENSOR,
    DEFAULT_SENSOR_PRECISION,
    EMPTY_STRING,
    AdaptiveAreasFeatureInfoAggregates,
)

_LOGGER = logging.getLogger(__name__)

_ENERGY_RESET_TOLERANCE = 1e-6
_ENERGY_TO_KWH = {
    UnitOfEnergy.JOULE: 1 / 3_600_000,
    UnitOfEnergy.KILO_JOULE: 1 / 3_600,
    UnitOfEnergy.MEGA_JOULE: 1 / 3.6,
    UnitOfEnergy.GIGA_JOULE: 1 / 0.0036,
    UnitOfEnergy.MILLIWATT_HOUR: 1e-6,
    UnitOfEnergy.WATT_HOUR: 1e-3,
    UnitOfEnergy.KILO_WATT_HOUR: 1.0,
    UnitOfEnergy.MEGA_WATT_HOUR: 1_000.0,
    UnitOfEnergy.GIGA_WATT_HOUR: 1_000_000.0,
    UnitOfEnergy.TERA_WATT_HOUR: 1_000_000_000.0,
}


class AreaSensorGroupSensor(AdaptiveEntity, SensorGroup):
    """Sensor for the adaptive area, group sensor with all the stuff in it."""

    def __init__(
        self,
        area: AdaptiveArea,
        device_class: str,
        entity_ids: list[str],
        unit_of_measurement: str,
    ) -> None:
        """Initialize an area sensor group sensor."""

        AdaptiveEntity.__init__(
            self, area=area, domain=SENSOR_DOMAIN, translation_key=device_class
        )

        final_unit_of_measurement = None

        # Resolve unit of measurement
        unit_attr_name = f"{device_class}_unit"
        if hasattr(area.hass.config.units, unit_attr_name):
            final_unit_of_measurement = getattr(area.hass.config.units, unit_attr_name)
        else:
            final_unit_of_measurement = unit_of_measurement

        self._attr_suggested_display_precision = DEFAULT_SENSOR_PRECISION

        sensor_device_class: SensorDeviceClass | None = (
            SensorDeviceClass(device_class) if device_class else None
        )
        self.device_class = sensor_device_class

        state_class = SensorStateClass.MEASUREMENT

        if device_class in AGGREGATE_MODE_TOTAL_INCREASING_SENSOR:
            state_class = SensorStateClass.TOTAL_INCREASING
        elif device_class in AGGREGATE_MODE_TOTAL_SENSOR:
            state_class = SensorStateClass.TOTAL

        SensorGroup.__init__(
            self,
            hass=area.hass,
            device_class=sensor_device_class,
            entity_ids=entity_ids,
            ignore_non_numeric=True,
            # The method per device class is defined in helpers/aggregate_catalog.py.
            # Units are checked and converted by Home Assistant's sensor group;
            # unknown and unavailable sources are skipped.
            sensor_type=sensor_aggregation_method(device_class),
            state_class=state_class,
            unit_of_measurement=final_unit_of_measurement,
            name=EMPTY_STRING,
            unique_id=self._attr_unique_id,
        )
        delattr(self, "_attr_name")
        # The values Home Assistant's sensor group calculated the aggregate from:
        # valid sources only, converted into the aggregate unit. `minimum`, `maximum`
        # and `spread` use them, so they match the aggregate value and unit. A
        # non-finite reading (NaN, infinity) is left out: Home Assistant refuses to
        # write a non-finite sensor value, which kept the aggregate at an old value.
        self._calculated_values: list[float] = []
        calculate = self._state_calc

        def _calculate_and_keep(
            sensor_values: list[tuple[str, float, Any]],
        ) -> Any:
            finite = [item for item in sensor_values if math.isfinite(item[1])]
            self._calculated_values = [value for _, value, _ in finite]
            if not finite:
                return {}, None
            return calculate(finite)

        self._state_calc = _calculate_and_keep
        self._remove_member_listener: Callable[[], None] | None = None
        self._added_to_hass = False
        self._last_published_signature: tuple[Any, str] | None = None

    async def async_added_to_hass(self) -> None:
        """Register listeners after Home Assistant has fully added the entity."""
        await AdaptiveEntity.async_added_to_hass(self)
        self._added_to_hass = True
        self._refresh_member_listener()
        self.async_on_remove(self._async_remove_member_listener)
        self.async_update_group_state()

    async def async_will_remove_from_hass(self) -> None:
        """Release dynamic listeners before Home Assistant removes the entity."""
        self._added_to_hass = False
        self._async_remove_member_listener()

    @callback
    def _async_remove_member_listener(self) -> None:
        """Remove the active member listener."""
        if self._remove_member_listener is not None:
            self._remove_member_listener()
            self._remove_member_listener = None

    @callback
    def _refresh_member_listener(self) -> None:
        """Refresh the state listener for the current group members."""
        self._async_remove_member_listener()
        if not self._added_to_hass:
            return

        @callback
        def _async_state_changed_listener(event: Event[EventStateChangedData]) -> None:
            """Handle child updates."""
            if not self._added_to_hass:
                return
            self.async_set_context(event.context)
            self.async_update_group_state()
            self.async_write_ha_state()

        # SensorGroup's built-in listener cannot be replaced when group members
        # change. Keep one refreshable listener owned by Adaptive Areas instead.
        self._remove_member_listener = async_track_state_change_event(
            self.hass, self._entity_ids, _async_state_changed_listener
        )

    @callback
    def async_update_group_state(self) -> None:
        """Recalculate the group; without valid sources there are no statistics."""
        self._calculated_values = []
        SensorGroup.async_update_group_state(self)

    @callback
    def async_set_entity_ids(self, entity_ids: list[str]) -> bool:
        """Update group members and refresh listeners."""
        ordered_entity_ids = sorted(dict.fromkeys(entity_ids))
        if ordered_entity_ids == self._entity_ids:
            return False
        self._entity_ids = ordered_entity_ids
        if self._added_to_hass:
            self._refresh_member_listener()
            self.async_update_group_state()
            self.async_write_ha_state()
        return True

    @property
    def source_entity_ids(self) -> list[str]:
        """Return current group source entity IDs."""
        return list(self._entity_ids)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return unchanged group attributes plus source quality metadata."""
        attributes = dict(super().extra_state_attributes)
        available_states = [
            state
            for entity_id in self._entity_ids
            if (state := self.hass.states.get(entity_id)) is not None
            and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)
        ]
        numeric_values = list(self._calculated_values)
        minimum = min(numeric_values) if numeric_values else None
        maximum = max(numeric_values) if numeric_values else None
        attributes.update(
            {
                "source_count": len(self._entity_ids),
                "available_count": len(available_states),
                "unavailable_count": len(self._entity_ids) - len(available_states),
                "minimum": minimum,
                "maximum": maximum,
                "spread": (
                    maximum - minimum
                    if minimum is not None and maximum is not None
                    else None
                ),
                "source_units": sorted(
                    {
                        str(unit)
                        for state in available_states
                        if (unit := state.attributes.get("unit_of_measurement"))
                    }
                ),
                "source_device_class": (
                    str(self.device_class) if self.device_class is not None else None
                ),
            }
        )
        return attributes


class AreaEnergyAggregateSensor(AdaptiveEntity, SensorEntity):
    """Persistent, monotonic energy aggregate for an Adaptive Area."""

    feature_info = AdaptiveAreasFeatureInfoAggregates()

    def __init__(
        self,
        area: AdaptiveArea,
        device_class: str,
        entity_ids: list[str],
        unit_of_measurement: str,
    ) -> None:
        """Initialize the energy aggregate."""
        AdaptiveEntity.__init__(
            self, area=area, domain=SENSOR_DOMAIN, translation_key=device_class
        )
        SensorEntity.__init__(self)
        self._entity_ids = sorted(dict.fromkeys(entity_ids))
        self._source_values: dict[str, float] = {}
        # Last readings of sources that are stored but not (or no longer) readable
        # sources of this aggregate. Kept until their removal is proven, so a source
        # that only starts late is not mistaken for a new one.
        self._pending_values: dict[str, float] = {}
        # Entity registry ID (stable across a rename; a new entity under a reused
        # entity ID has another one) of every source whose entry was seen. Optional
        # in the store: files without it are read as before and get it stamped.
        self._identities: dict[str, str] = {}
        self._identity_changes = 0
        self._aggregate_total = 0.0
        self._reset_count = 0
        self._last_reset_source: str | None = None
        self._restored = False
        self._has_persisted_state = False
        self._initialized = False
        self._last_published_total: float | None = None
        self._remove_member_listener: Callable[[], None] | None = None
        self._cycle_started: str | None = None
        # Asked before the entity is added, which registers it.
        self._registered_before = was_registered(area.hass, str(self.unique_id))
        self._store: Store[dict[str, Any]] = Store(
            area.hass,
            ENERGY_STORAGE_VERSION,
            area.storage_key(ENERGY_STORAGE_KEY),
        )
        self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_state_class = SensorStateClass.TOTAL
        # The total and every stored source value are kWh (`_to_kwh`), so the
        # published value is kWh too. Home Assistant converts it for display and for
        # long-term statistics recorded in another energy unit. Before 1.7.0-rc.12 the
        # most common source unit was used here, which mislabelled the kWh value.
        # `unit_of_measurement` (the discovered source unit) is not used.
        self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
        self._attr_suggested_display_precision = DEFAULT_SENSOR_PRECISION

    @staticmethod
    def _to_kwh(value: float, unit: str) -> float | None:
        """Normalize a source value to kWh."""
        try:
            factor = _ENERGY_TO_KWH[UnitOfEnergy(unit)]
        except KeyError, ValueError:
            return None
        return value * factor

    def _normalize_state(self, state: State | None) -> float | None:
        """Return a finite source value in kWh."""
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return None
        try:
            value = float(state.state)
        except TypeError, ValueError:
            return None
        if not math.isfinite(value):
            return None
        unit = state.attributes.get("unit_of_measurement")
        return self._to_kwh(value, str(unit)) if unit else None

    async def async_added_to_hass(self) -> None:
        """Restore tracking state before subscribing to source events."""
        await AdaptiveEntity.async_added_to_hass(self)
        key = self._store.key
        state, stored = await async_assess(
            self.hass,
            self._store,
            own_storage=self.area.has_own_storage,
            registered_before=self._registered_before,
        )
        if state not in (EnergyData.VALID, EnergyData.FIRST):
            # No total, no listener and no save: the recorder gets nothing and the
            # file stays as it is until it is restored or the user starts anew.
            self._attr_available = False
            _LOGGER.error(
                "Energy total of Area %s is %s (%s); the sensor stays unavailable",
                self.area.name,
                state,
                key,
            )
            async_report_energy_data(self.hass, self.area, key, state)
            return
        async_clear_energy_data(self.hass, key)
        if stored is not None:
            self._restore(stored)
            self._reconcile_identities()
        else:
            # The first count starts at 0 with the current readings as baseline, in a
            # new cycle: the entity ID may carry statistics already.
            self._cycle_started = dt_util.utcnow().isoformat()
        self._process_current_states(initializing=True)
        if self._cycle_started is not None:
            self._attr_last_reset = dt_util.parse_datetime(self._cycle_started)
        if stored is None and not await async_write(
            self.hass, self._store, self._serialize()
        ):
            # Nothing is stored, so nothing is counted or marked.
            self._attr_available = False
            _LOGGER.error("Energy total of Area %s cannot be written", self.area.name)
            async_report_energy_data(self.hass, self.area, key, EnergyData.UNCLEAR)
            return
        self._initialized = True
        self._refresh_member_listener()
        if stored is not None:
            self._store.async_delay_save(self._serialize, 1)
        # Marked only now that the data is on disk: from here on its absence is a loss.
        await async_mark(self.hass, key)
        self._publish()

    def _restore(self, stored: dict[str, Any]) -> None:
        """Take over a validated total and the known source readings."""
        self._has_persisted_state = True
        self._restored = True
        self._aggregate_total = float(stored["total"])
        cycle_started = stored.get(CYCLE_STARTED)
        self._cycle_started = cycle_started if isinstance(cycle_started, str) else None
        sources = stored.get("sources", {})
        if not isinstance(sources, dict):
            return
        for entity_id, source in sources.items():
            if not isinstance(source, dict):
                continue
            try:
                value = float(source["last_value_kwh"])
            except KeyError, TypeError, ValueError:
                continue
            if not math.isfinite(value):
                continue
            registry_id = source.get("registry_id")
            if isinstance(registry_id, str):
                self._identities[entity_id] = registry_id
            if entity_id in self._entity_ids:
                self._source_values[entity_id] = value
            else:
                self._pending_values[entity_id] = value

    async def async_will_remove_from_hass(self) -> None:
        """Release the source listener and write what is still pending."""
        self._remove_member_listener and self._remove_member_listener()
        self._remove_member_listener = None
        if self._initialized:
            # A delayed save would otherwise be missed by the next reader.
            await self._store.async_save(self._serialize())
        async_clear_energy_data(self.hass, self._store.key)

    @callback
    def _refresh_member_listener(self) -> None:
        """Keep exactly one listener for the current source set."""
        if self._remove_member_listener is not None:
            self._remove_member_listener()
        self._remove_member_listener = async_track_state_change_event(
            self.hass, self._entity_ids, self._source_changed
        )

    @callback
    def _source_changed(self, event: Event[EventStateChangedData]) -> None:
        """Apply one source state transition."""
        if not self._initialized:
            return
        entity_id = event.data.get("entity_id")
        if entity_id not in self._entity_ids:
            return
        new_value = self._normalize_state(event.data.get("new_state"))
        if new_value is None:
            self._publish()
            return
        changed = self._apply_value(entity_id, new_value)
        if changed:
            self._store.async_delay_save(self._serialize, 1)
        self._publish()

    def _apply_value(self, entity_id: str, new_value: float) -> bool:
        """Apply one normalized source value to the monotonic total."""
        old_value = self._source_values.get(entity_id)
        if old_value is None:
            self._source_values[entity_id] = new_value
            self._note_identity(entity_id)
            return True
        elif new_value >= old_value - _ENERGY_RESET_TOLERANCE:
            delta = max(0.0, new_value - old_value)
            if delta == 0:
                return False
            self._aggregate_total += delta
            self._source_values[entity_id] = new_value
            return True
        else:
            self._reset_count += 1
            self._last_reset_source = entity_id
            self._source_values[entity_id] = new_value
            self._aggregate_total += new_value
            return True

    def _process_current_states(self, *, initializing: bool = False) -> None:
        """Initialize or reconcile currently available source states."""
        for entity_id in self._entity_ids:
            value = self._normalize_state(self.hass.states.get(entity_id))
            if value is None:
                continue
            if entity_id not in self._source_values:
                self._source_values[entity_id] = value
                self._note_identity(entity_id)
            elif initializing:
                self._apply_value(entity_id, value)
            else:
                self._source_changed(
                    Event[Any](
                        "state_changed",
                        {
                            "entity_id": entity_id,
                            "new_state": self.hass.states.get(entity_id),
                        },
                    )
                )

    def _serialize(self) -> dict[str, Any]:
        """Return the compact persistent representation."""
        cycle = {CYCLE_STARTED: self._cycle_started} if self._cycle_started else {}
        return {
            **cycle,
            "total": self._aggregate_total,
            "sources": {
                entity_id: {
                    "last_value_kwh": value,
                    **(
                        {"registry_id": self._identities[entity_id]}
                        if entity_id in self._identities
                        else {}
                    ),
                }
                for entity_id, value in {
                    **self._pending_values,
                    **self._source_values,
                }.items()
            },
        }

    @property
    def stored_source_ids(self) -> list[str]:
        """Return every source with a stored reading, readable now or not."""
        return [*self._source_values, *self._pending_values]

    @property
    def source_entity_ids(self) -> list[str]:
        """Return current group source IDs for dynamic discovery."""
        return list(self._entity_ids)

    @callback
    def async_set_entity_ids(self, entity_ids: list[str]) -> bool:
        """Refresh sources without subtracting removed historical energy."""
        ordered = sorted(dict.fromkeys(entity_ids))
        if ordered == self._entity_ids:
            return False
        for removed in set(self._entity_ids) - set(ordered):
            # Not readable (any more) is no proof that the source is gone.
            value = self._source_values.pop(removed, None)
            if value is not None:
                self._pending_values[removed] = value
        for added in ordered:
            value = self._pending_values.pop(added, None)
            if value is not None:
                self._source_values.setdefault(added, value)
        self._entity_ids = ordered
        if self._initialized and self._reconcile_identities():
            self._store.async_delay_save(self._serialize, 1)
        if self._initialized:
            self._refresh_member_listener()
            self._process_current_states()
            self._store.async_delay_save(self._serialize, 1)
            self._publish()
            # The source counts change even when the total does not.
            self.async_write_ha_state()
        return True

    def _note_identity(self, entity_id: str) -> bool:
        """Remember the registry ID of a source; return whether it was new."""
        entry = er.async_get(self.hass).async_get(entity_id)
        if entry is None or self._identities.get(entity_id) == entry.id:
            return False
        self._identities[entity_id] = entry.id
        return True

    def _move_source(self, old: str, new: str) -> None:
        """Hand the stored reading of a renamed source over to its new entity ID."""
        value = self._source_values.pop(old, None)
        if value is None:
            value = self._pending_values.pop(old, None)
        else:
            self._pending_values.pop(old, None)
        if value is not None:
            target = (
                self._source_values if new in self._entity_ids else self._pending_values
            )
            target[new] = value
        identity = self._identities.pop(old, None)
        if identity is not None:
            self._identities[new] = identity

    @callback
    def async_rename_source(self, old: str, new: str) -> None:
        """Follow a renamed entity: same registry ID, no new baseline, no gap."""
        if old == new or old not in self.stored_source_ids:
            return
        self._move_source(old, new)
        if self._initialized:
            self._store.async_delay_save(self._serialize, 1)

    def _reconcile_identities(self) -> bool:
        """Compare stored identities with the registry; return whether data changed.

        - Same registry ID under the entity ID: the same source.
        - Another registry ID under it: a different source reuses the entity ID. The
          old reading is dropped; the new source starts from its current reading.
        - The entity ID has no entry but its registry ID lives under another entity ID:
          the entity was renamed while Adaptive Areas was not running.
        - No entry at all, or no stored identity: nothing is concluded (a stored
          reading without identity keeps counting for its entity ID, as before, and
          is stamped as soon as the entry is seen).
        """
        registry = er.async_get(self.hass)
        changed = False
        by_id: dict[str, str] | None = None
        for entity_id in list(self.stored_source_ids):
            entry = registry.async_get(entity_id)
            known = self._identities.get(entity_id)
            if entry is None:
                if known is None:
                    continue
                if by_id is None:
                    by_id = {
                        item.id: item.entity_id for item in registry.entities.values()
                    }
                renamed = by_id.get(known)
                if renamed is not None and renamed != entity_id:
                    self._move_source(entity_id, renamed)
                    changed = True
                continue
            if known is None:
                self._identities[entity_id] = entry.id
                changed = True
            elif known != entry.id:
                _LOGGER.warning(
                    "Energy source %s of Area %s is another entity than before; its "
                    "stored reading is dropped and the source starts anew",
                    entity_id,
                    self.area.name,
                )
                self._source_values.pop(entity_id, None)
                self._pending_values.pop(entity_id, None)
                self._identities[entity_id] = entry.id
                self._identity_changes += 1
                changed = True
        return changed

    @callback
    def async_forget_sources(self, entity_ids: Iterable[str]) -> None:
        """Drop the stored readings of sources that are proven to be removed.

        The counted total stays. A source added again later starts with its current
        reading as baseline, like any new source.
        """
        changed = False
        for entity_id in entity_ids:
            changed |= self._pending_values.pop(entity_id, None) is not None
            changed |= self._source_values.pop(entity_id, None) is not None
            self._identities.pop(entity_id, None)
        if changed and self._initialized:
            self._store.async_delay_save(self._serialize, 1)

    def _publish(self) -> None:
        """Publish the current monotonic aggregate and diagnostics."""
        if self._last_published_total == self._aggregate_total:
            return
        self._attr_native_value = self._aggregate_total
        self._last_published_total = self._aggregate_total
        self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose source availability without storing per-source details."""
        available = sum(
            self._normalize_state(self.hass.states.get(entity_id)) is not None
            for entity_id in self._entity_ids
        )
        return {
            "source_count": len(self._entity_ids),
            "available_count": available,
            "unavailable_count": len(self._entity_ids) - available,
            "tracked_source_count": len(self._source_values),
            "reset_count": self._reset_count,
            "last_reset_source": self._last_reset_source,
            "restored": self._restored,
            "source_identity_changes": self._identity_changes,
        }
