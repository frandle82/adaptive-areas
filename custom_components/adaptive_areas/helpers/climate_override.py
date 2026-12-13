"""Manual climate override: stored form, own commands and foreign commands.

A manual override blocks the automatic climate profile of an Area until the confirmed
presence changes or an administrator ends it. It is recognised from Home Assistant
climate actions only: every action on the thermostat whose Context Adaptive Areas did
not create itself counts, whoever sent it (user, automation or script). A change made
at the device reaches Home Assistant as a plain state report, which cannot be told
apart from the device's own schedule, so it is not treated as an override.

Stored in the attributes of the Area's Climate control switch, so it survives a reload
and a restart without a new storage file or a new entry version.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.climate.const import (
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HUMIDITY,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_SWING_HORIZONTAL_MODE,
    SERVICE_SET_SWING_MODE,
    SERVICE_SET_TEMPERATURE,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ENTITY_MATCH_ALL,
    SERVICE_TOGGLE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_referenced_entity_ids,
)
from homeassistant.util.hass_dict import HassKey

from custom_components.adaptive_areas.const import DOMAIN

# Climate actions that change what the thermostat does.
MANUAL_SERVICES = frozenset(
    {
        SERVICE_SET_FAN_MODE,
        SERVICE_SET_HUMIDITY,
        SERVICE_SET_HVAC_MODE,
        SERVICE_SET_PRESET_MODE,
        SERVICE_SET_SWING_HORIZONTAL_MODE,
        SERVICE_SET_SWING_MODE,
        SERVICE_SET_TEMPERATURE,
        SERVICE_TOGGLE,
        SERVICE_TURN_OFF,
        SERVICE_TURN_ON,
    }
)

SOURCE_CONTROL_CENTER = "control_center"
SOURCE_EXTERNAL = "external"

PRESENCE_OCCUPIED = "occupied"
PRESENCE_CLEAR = "clear"

ATTR_MANUAL_OVERRIDE = "manual_override"
ATTR_OVERRIDE_SOURCE = "manual_override_source"
ATTR_OVERRIDE_PRESENCE = "manual_override_presence"
ATTR_OVERRIDE_PROFILE = "manual_override_profile"
ATTR_OVERRIDE_ENTITY = "manual_override_entity"
OVERRIDE_ATTRIBUTES = (
    ATTR_MANUAL_OVERRIDE,
    ATTR_OVERRIDE_SOURCE,
    ATTR_OVERRIDE_PRESENCE,
    ATTR_OVERRIDE_PROFILE,
    ATTR_OVERRIDE_ENTITY,
)

_OWN_CONTEXTS: HassKey[deque[str]] = HassKey(f"{DOMAIN}_climate_contexts")
_OWN_CONTEXT_LIMIT = 256


@dataclass(frozen=True)
class ClimateOverride:
    """A manual climate decision that is still valid."""

    source: str
    entity_id: str
    # Confirmed presence it was made in; None until the presence is first known.
    presence: str | None = None
    # Area state of the profile applied in the Control Center.
    profile: str | None = None

    def as_attributes(self) -> dict[str, Any]:
        """Return the stored form."""
        return {
            ATTR_MANUAL_OVERRIDE: True,
            ATTR_OVERRIDE_SOURCE: self.source,
            ATTR_OVERRIDE_PRESENCE: self.presence,
            ATTR_OVERRIDE_PROFILE: self.profile,
            ATTR_OVERRIDE_ENTITY: self.entity_id,
        }


def restored_override(
    attributes: Mapping[str, Any], entity_id: str
) -> ClimateOverride | None:
    """Return the stored override of this thermostat, if it is complete."""
    if attributes.get(ATTR_MANUAL_OVERRIDE) is not True:
        return None
    source = attributes.get(ATTR_OVERRIDE_SOURCE)
    presence = attributes.get(ATTR_OVERRIDE_PRESENCE)
    profile = attributes.get(ATTR_OVERRIDE_PROFILE)
    if (
        source not in (SOURCE_CONTROL_CENTER, SOURCE_EXTERNAL)
        # Another thermostat was configured since.
        or attributes.get(ATTR_OVERRIDE_ENTITY) != entity_id
        or presence not in (None, PRESENCE_OCCUPIED, PRESENCE_CLEAR)
    ):
        return None
    return ClimateOverride(
        source, entity_id, presence, str(profile) if profile else None
    )


def own_climate_context(hass: HomeAssistant, context: Context | None = None) -> Context:
    """Register a Context as one of Adaptive Areas' own climate commands."""
    context = context or Context()
    hass.data.setdefault(_OWN_CONTEXTS, deque(maxlen=_OWN_CONTEXT_LIMIT)).append(
        context.id
    )
    return context


def is_own_climate_context(hass: HomeAssistant, context_id: str) -> bool:
    """Return whether Adaptive Areas sent the command with this Context itself."""
    return context_id in hass.data.get(_OWN_CONTEXTS, ())


def action_targets(
    hass: HomeAssistant, service_data: Mapping[str, Any], entity_id: str
) -> bool:
    """Return whether an action reaches the entity, however it was targeted."""
    requested = service_data.get(ATTR_ENTITY_ID)
    if requested == ENTITY_MATCH_ALL:
        return True
    selected = async_extract_referenced_entity_ids(
        hass, TargetSelection(dict(service_data))
    )
    return (
        entity_id in selected.referenced or entity_id in selected.indirectly_referenced
    )
