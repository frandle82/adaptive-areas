"""Base classes for binary sensor component."""

from collections.abc import Callable
from typing import Any

from homeassistant.components.binary_sensor.const import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.components.group.binary_sensor import BinarySensorGroup
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, callback
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import AGGREGATE_MODE_ALL, EMPTY_STRING


class AreaSensorGroupBinarySensor(AdaptiveEntity, BinarySensorGroup):
    """Group binary sensor for the area."""

    def __init__(
        self,
        area: AdaptiveArea,
        device_class: str,
        entity_ids: list[str],
    ) -> None:
        """Initialize an area sensor group binary sensor."""

        AdaptiveEntity.__init__(
            self, area, domain=BINARY_SENSOR_DOMAIN, translation_key=device_class
        )
        BinarySensorGroup.__init__(
            self,
            device_class=(
                BinarySensorDeviceClass(device_class) if device_class else None
            ),
            name=EMPTY_STRING,
            unique_id=self._attr_unique_id,
            entity_ids=entity_ids,
            mode=device_class in AGGREGATE_MODE_ALL,
        )
        delattr(self, "_attr_name")
        # Home Assistant's group listener covers the sources given here; sources added
        # later get one own listener, replaced whenever the sources change.
        self._initial_entity_ids = frozenset(self._entity_ids)
        self._remove_added_listener: Callable[[], None] | None = None

    def async_set_entity_ids(self, entity_ids: list[str]) -> None:
        """Update sources, listen to sources added after setup and publish the result."""
        self._entity_ids = list(dict.fromkeys(entity_ids))
        self._attr_extra_state_attributes = {ATTR_ENTITY_ID: list(self._entity_ids)}
        if self.hass is None:
            return
        self._refresh_added_listener()
        self.async_update_group_state()
        self.async_write_ha_state()

    @callback
    def _refresh_added_listener(self) -> None:
        """Keep exactly one listener for the sources added after setup."""
        if self._remove_added_listener is not None:
            self._remove_added_listener()
            self._remove_added_listener = None
        added = [
            entity_id
            for entity_id in self._entity_ids
            if entity_id not in self._initial_entity_ids
        ]
        if added:
            self._remove_added_listener = async_track_state_change_event(
                self.hass, added, self._async_group_state_changed
            )

    async def async_will_remove_from_hass(self) -> None:
        """Release the listener for sources added after setup."""
        if self._remove_added_listener is not None:
            self._remove_added_listener()
            self._remove_added_listener = None
        await super().async_will_remove_from_hass()

    @callback
    def _async_group_state_changed(self, event: Event[Any]) -> None:
        """Recalculate and publish the group after a source added later changes."""
        self.async_update_group_state()
        self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return group attributes plus source availability counts."""
        attributes = dict(super().extra_state_attributes or {})
        available = sum(
            (state := self.hass.states.get(entity_id)) is not None
            and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)
            for entity_id in self._entity_ids
        )
        attributes.update(
            {
                "source_count": len(self._entity_ids),
                "available_count": available,
                "unavailable_count": len(self._entity_ids) - available,
            }
        )
        return attributes
