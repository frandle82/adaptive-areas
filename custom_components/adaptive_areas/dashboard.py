"""Read-only presentation data for the Adaptive Areas dashboard."""

from collections.abc import Callable, Iterable
from datetime import datetime
import logging
import re
from typing import Any

from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_FRIENDLY_NAME,
    ATTR_ICON,
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.components.climate.const import ATTR_PRESET_MODE
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.floor_registry import async_get as async_get_floor_registry

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import (
    AREA_STATE_BRIGHT,
    AREA_STATE_DARK,
    CONF_ACCENT_LIGHTS,
    CONF_FEATURE_LIGHT_GROUPS,
    LIGHT_GROUP_ACTIVATION,
    LIGHT_GROUP_ACTIVATION_DEFAULTS,
    LIGHT_GROUP_ACTIVATION_DISABLED,
    LightGroupCategory,
    SwitchGroupCategory,
    SWITCH_GROUP_CATEGORIES,
    SWITCH_GROUP_STATES,
    LIGHT_GROUP_CATEGORIES,
    CONF_ENABLED_FEATURES,
    CONF_EXCLUDE_ENTITIES,
    CONF_OVERHEAD_LIGHTS,
    CONF_SLEEP_LIGHTS,
    CONF_TASK_LIGHTS,
    CONF_FEATURE_LIGHT,
    CONF_FEATURE_CLIMATE_CONTROL,
    CONF_CLIMATE_CONTROL_ENTITY_ID,
    CONF_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
    DEFAULT_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
    AdaptiveAreasFeatureInfoLightGroups,
    AdaptiveAreasFeatureInfoSwitchGroups,
    AdaptiveAreasFeatures,
    AreaStates,
)
from custom_components.adaptive_areas.helpers.switch_reach import switch_reach
from custom_components.adaptive_areas.helpers.entity_identity import (
    resolve_generated_entity_id,
)
from custom_components.adaptive_areas.helpers.light_ownership_runtime import (
    physical_lamps,
    resolve_lamps,
)
from custom_components.adaptive_areas.helpers.light_ownership import (
    GROUP_MEMBER_KEYS,
)
from custom_components.adaptive_areas.light import (
    ATTR_MANUAL_OVERRIDE,
    meta_light_control,
)
from custom_components.adaptive_areas.helpers.climate_profile import (
    action_identity,
    is_available,
    unsupported_settings,
    wanted_settings,
)
from custom_components.adaptive_areas.helpers.area import (
    generated_entities_for_area,
    iter_runtime_areas,
)
from custom_components.adaptive_areas.helpers.light_transition import TransitionReason
from custom_components.adaptive_areas.helpers.sources import (
    area_absence_measurable,
    light_illuminance_entity_id,
    light_source_snapshot,
)

_LIGHT_GROUPS = {
    CONF_OVERHEAD_LIGHTS: "Overhead",
    CONF_TASK_LIGHTS: "Task",
    CONF_ACCENT_LIGHTS: "Accent",
    CONF_SLEEP_LIGHTS: "Sleep",
}
_LOGGER = logging.getLogger(__name__)


def _source_status(state: State | None) -> str:
    """Classify one source: missing, unavailable, unknown or available."""
    if state is None:
        return "missing"
    if state.state == STATE_UNAVAILABLE:
        return "unavailable"
    if state.state == STATE_UNKNOWN:
        return "unknown"
    return "available"


def _status_of(source: dict[str, Any]) -> str:
    """Return a source status; sources without it fall back to ``available``."""
    status = source.get("status")
    if isinstance(status, str):
        return status
    return "available" if source.get("available") else "unavailable"


def _dark_source_id(area: AdaptiveArea) -> str | None:
    """Return the numeric brightness sensor that the Area brightness is derived from.

    The same resolution as the Light decision and the Dark state (helpers/sources.py).
    """
    return light_illuminance_entity_id(area)


def _brightness_reason(dark_source: dict[str, Any] | None) -> str:
    """Explain where the dark/bright state comes from, without inventing a source."""
    if dark_source is None:
        return "not_configured"
    if dark_source.get("status") == "missing":
        return "source_missing"
    if not dark_source.get("available"):
        return "source_unavailable"
    return "configured_source"


def _state_data(state: State | None, entity_id: str) -> dict[str, Any]:
    """Return an explicit, JSON-safe view of one entity state.

    ``status`` distinguishes missing, unavailable and unknown sources, which
    ``available`` and ``state`` cannot (both are false/null for the last two).
    """
    if state is None:
        return {
            "entity_id": entity_id,
            "state": None,
            "available": False,
            "status": "missing",
        }
    return {
        "status": _source_status(state),
        "entity_id": entity_id,
        "name": state.attributes.get(ATTR_FRIENDLY_NAME, entity_id),
        "state": (
            None if state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) else state.state
        ),
        "available": state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN),
        "device_class": state.attributes.get(ATTR_DEVICE_CLASS),
        "unit": state.attributes.get(ATTR_UNIT_OF_MEASUREMENT),
    }


def _area_sources(area: AdaptiveArea) -> list[str]:
    """Return the known source IDs without discovering unrelated HA entities."""
    return sorted(
        entity["entity_id"]
        for entities in area.entities.values()
        for entity in entities
        if "entity_id" in entity
    )


def _generated_states(hass: HomeAssistant, area: AdaptiveArea) -> list[dict[str, Any]]:
    """Return states generated by this config entry."""
    return [
        _state_data(hass.states.get(entry.entity_id), entry.entity_id)
        for entry in sorted(
            generated_entities_for_area(hass, area), key=lambda entry: entry.entity_id
        )
    ]


def _aggregates(hass: HomeAssistant, area: AdaptiveArea) -> list[dict[str, Any]]:
    """Map aggregate entities and their known sources for the panel."""
    sources = _area_sources(area)
    result = []
    for aggregate in _generated_states(hass, area):
        state = hass.states.get(aggregate["entity_id"])
        if state is None or "source_count" not in state.attributes:
            continue
        device_class = state.attributes.get("source_device_class") or aggregate.get(
            "device_class"
        )
        aggregate_sources = [
            _state_data(hass.states.get(entity_id), entity_id)
            for entity_id in sources
            if (source_state := hass.states.get(entity_id)) is not None
            and source_state.attributes.get(ATTR_DEVICE_CLASS) == device_class
        ]
        result.append(
            {
                **aggregate,
                "source_count": state.attributes.get("source_count"),
                "available_count": state.attributes.get("available_count"),
                "unavailable_count": state.attributes.get("unavailable_count"),
                "sources": aggregate_sources,
            }
        )
    return result


def _light_groups(hass: HomeAssistant, area: AdaptiveArea) -> list[dict[str, Any]]:
    """Map configured light groups; absent groups remain absent."""
    config = area.feature_config("light_groups")
    groups = []
    for key, label in _LIGHT_GROUPS.items():
        entity_ids = config.get(key, [])
        if not entity_ids:
            continue
        states = [hass.states.get(entity_id) for entity_id in entity_ids]
        groups.append(
            {
                "id": key,
                "name": label,
                "on": sum(
                    state is not None and state.state == STATE_ON for state in states
                ),
                "total": len(entity_ids),
                "sources": [
                    _state_data(hass.states.get(entity_id), entity_id)
                    for entity_id in entity_ids
                ],
            }
        )
    return groups


def _control(hass: HomeAssistant, entity_id: str) -> dict[str, Any]:
    """Map one explicitly configured light or integration switch control."""
    state = hass.states.get(entity_id)
    domain = entity_id.split(".", 1)[0]
    return {
        "entity_id": entity_id,
        "name": (
            state.attributes.get(ATTR_FRIENDLY_NAME, entity_id) if state else entity_id
        ),
        "domain": domain,
        "state": state.state if state else None,
        "available": state is not None
        and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN),
        "controllable": domain in {"light", "switch"},
        "actions": ["turn_on", "turn_off"],
        "icon": state.attributes.get(ATTR_ICON) if state else None,
    }


def _unseen(seen: set[str], entity_id: str) -> bool:
    """Remember the entity ID; return whether it was not known before."""
    if entity_id in seen:
        return False
    seen.add(entity_id)
    return True


def _controls(hass: HomeAssistant, area: AdaptiveArea) -> list[dict[str, Any]]:
    """Return deduplicated controls already assigned to a non-meta Area."""
    if area.is_meta():
        return []
    seen: set[str] = set()
    groups = []
    for group in _light_groups(hass, area):
        controls = [
            _control(hass, entity_id)
            for entity_id in area.feature_config("light_groups").get(group["id"], [])
            if _unseen(seen, entity_id)
        ]
        if controls:
            groups.append(
                {"id": group["id"], "name": group["name"], "controls": controls}
            )
    switches = [
        _control(hass, entry["entity_id"])
        for entry in area.adaptive_entities.get("switch", [])
        if _unseen(seen, entry["entity_id"])
    ]
    if switches:
        groups.append({"id": "switches", "name": "Controls", "controls": switches})
    return groups


_ENVIRONMENT_VALUES = (
    "temperature",
    "humidity",
    "comfort",
    "air_quality",
    "mould_risk",
    "notices",
)


# A generated environment state is shown when it carries a value or a notice.
_ENVIRONMENT_MARKERS = ("comfort", "humidity", "air_quality", "mould_risk", "notices")


def _environment(
    hass: HomeAssistant, area: AdaptiveArea, include_entities: bool = True
) -> dict[str, Any] | None:
    """Return the public environment presentation, if the feature has data.

    Non-administrators receive the values only: no entity fields of the generated
    entity and no ``used_sensors`` (a list of entity IDs).
    """
    for entity in _generated_states(hass, area):
        state = hass.states.get(entity["entity_id"])
        if state is None or not any(
            key in state.attributes for key in _ENVIRONMENT_MARKERS
        ):
            continue
        values = {
            key: state.attributes[key]
            for key in _ENVIRONMENT_VALUES
            if key in state.attributes
        }
        if not include_entities:
            return values
        return {
            **entity,
            **values,
            **(
                {"used_sensors": state.attributes["used_sensors"]}
                if "used_sensors" in state.attributes
                else {}
            ),
        }
    return None


def _source_coverage(hass: HomeAssistant, entity_ids: list[str]) -> dict[str, int]:
    """Return the availability of already configured area sources."""
    states = [
        _state_data(hass.states.get(entity_id), entity_id) for entity_id in entity_ids
    ]
    return {
        "available": sum(state["available"] for state in states),
        "total": len(states),
    }


def _room_usage(area: AdaptiveArea) -> dict[str, Any] | None:
    """Return current, already calculated usage values."""
    if area.room_usage is None:
        return None
    assessment = area.room_usage.assessment
    return {
        key: assessment[key]
        for key in (
            "presence_minutes_since_cleaning",
            "current_occupancy_duration_seconds",
        )
        if key in assessment
    }


def _cleaning(area: AdaptiveArea) -> dict[str, Any] | None:
    """Return the existing cleaning assessment without recomputing it."""
    if area.room_usage is None:
        return None
    assessment = area.room_usage.assessment
    return {
        key: str(assessment[key]) if key == "cleaning_state" else assessment[key]
        for key in ("cleaning_state", "due", "remaining_minutes_to_due")
        if key in assessment
    }


def _floor_name(hass: HomeAssistant, floor_id: str | None) -> str | None:
    """Return the floor name from the registry, or None when it is unknown."""
    if not floor_id:
        return None
    floor = async_get_floor_registry(hass).async_get_floor(floor_id)
    return floor.name if floor is not None else None


def _meta_members(hass: HomeAssistant, area: AdaptiveArea) -> list[str]:
    """Return the IDs of loaded physical Areas that a Meta-Area aggregates.

    Only Areas that are loaded are listed; a configured child that is not loaded
    is omitted rather than invented.
    """
    children = set(getattr(area, "child_areas", []) or [])
    return sorted(
        str(member.id)
        for member in _areas(hass)
        if not member.is_meta() and member.slug in children
    )


def _presence_state(
    hass: HomeAssistant, area: AdaptiveArea, coverage: dict[str, int]
) -> str:
    """Return occupied, clear or unknown for the dashboard.

    `is_occupied()` stays the decision of the existing automation (including a
    valid Presence Hold or a timeout). Without such a decision, a Physical Area
    is clear only if at least one of its own presence sources is available;
    otherwise the state is unknown and is never counted as clear. A Meta-Area is
    clear only if every loaded member is clear.
    """
    if area.is_occupied():
        return "occupied"
    if not area.is_meta():
        return "clear" if area_absence_measurable(area) else "unknown"
    member_ids = set(_meta_members(hass, area))
    if not member_ids:
        return "unknown"
    members = [
        member
        for member in _areas(hass)
        if not member.is_meta() and str(member.id) in member_ids
    ]
    states = [
        _presence_state(
            hass,
            member,
            _source_coverage(hass, member.get_presence_sensors()),
        )
        for member in members
    ]
    if len(states) != len(member_ids):
        return "unknown"
    if "occupied" in states:
        return "occupied"
    return "clear" if all(state == "clear" for state in states) else "unknown"


def _automation_entry(switch: Any, can_read: Callable[[str], bool]) -> dict[str, Any]:
    """Describe one registered automation switch; never a copy of its state."""
    entity_id = getattr(switch, "entity_id", None) if switch is not None else None
    if not entity_id:
        return {"entity_id": None, "reason": "not_registered"}
    if not can_read(entity_id):
        return {"entity_id": None, "reason": "not_permitted"}
    return {"entity_id": entity_id}


def _automation(area: AdaptiveArea, can_read: Callable[[str], bool]) -> dict[str, Any]:
    """Return the automation switches of the active features of an Area.

    A missing key means the feature is not active (Meta Areas have no light control
    switch). The state is read by the panel from Home Assistant, not from this DTO.
    """
    out: dict[str, Any] = {}
    if area.has_feature(CONF_FEATURE_LIGHT_GROUPS) and not area.is_meta():
        out["light"] = _automation_entry(
            getattr(area, "light_control_switch", None), can_read
        )
    if area.has_feature(CONF_FEATURE_CLIMATE_CONTROL):
        climate = _automation_entry(
            getattr(area, "climate_control_switch", None), can_read
        )
        if climate.get("reason") == "not_registered" and not area.feature_config(
            CONF_FEATURE_CLIMATE_CONTROL
        ).get(CONF_CLIMATE_CONTROL_ENTITY_ID):
            climate["reason"] = "thermostat_not_configured"
        out["climate"] = climate
    return out


def build_area_summary(
    hass: HomeAssistant,
    area: AdaptiveArea,
    include_entities: bool = True,
    can_read: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Build the compact stable DTO used by the overview and update events.

    Entity identifiers (controls) are only included for administrators. The automation
    switches are included when the user may read them (``can_read``; by default the
    same rule as ``include_entities``). Source coverage is always an aggregate.
    """
    if can_read is None:
        can_read = lambda _entity_id: include_entities  # noqa: E731
    aggregates = _aggregates(hass, area)
    illuminance = next(
        (item for item in aggregates if item.get("device_class") == "illuminance"), None
    )
    groups = _light_groups(hass, area)
    presence_sources = area.get_presence_sensors()
    sources = _area_sources(area)
    brightness_state = (
        AREA_STATE_BRIGHT
        if area.has_state(AREA_STATE_BRIGHT)
        else AREA_STATE_DARK if area.has_state(AREA_STATE_DARK) else None
    )
    aggregate_warnings = sum(
        aggregate.get("source_count") == 0 for aggregate in aggregates
    )
    # The dark state is derived from the same numeric source: no separate consistency case.
    secondary_state_warnings = 0
    warning_count = aggregate_warnings
    return {
        "id": str(area.id),
        "name": area.name,
        "type": "meta" if area.is_meta() else "area",
        # Floor metadata from the Home Assistant registry; null means no floor or
        # an unknown floor. Floor IDs and names are not entity identifiers.
        "floor_id": area.floor_id,
        "floor_name": _floor_name(hass, area.floor_id),
        **(
            {
                "members": _meta_members(hass, area),
                # Configured children; fewer loaded members mean the Meta-Area is partial.
                "members_total": len(getattr(area, "child_areas", []) or []),
            }
            if area.is_meta()
            else {}
        ),
        "occupied": area.is_occupied(),
        "active_states": sorted(str(state) for state in area.states),
        "presence": {
            "state": _presence_state(
                hass, area, _source_coverage(hass, presence_sources)
            ),
            **_source_coverage(hass, presence_sources),
            # The Area state entity (administrators only): the panel reads its native
            # Home Assistant history for the 24-hour room usage.
            **(
                {"entity_id": area.area_state_entity_id() or None}
                if include_entities
                else {}
            ),
        },
        "brightness": (
            {
                "state": brightness_state,
                "illuminance": illuminance.get("state") if illuminance else None,
                "unit": illuminance.get("unit") if illuminance else None,
            }
            if illuminance
            or area.has_state(AREA_STATE_BRIGHT)
            or area.has_state(AREA_STATE_DARK)
            else None
        ),
        "warning_count": warning_count,
        # Attribution by source: aggregates belong to the aggregates feature, the dark
        # source belongs to the secondary states (no feature flag). Kept additive.
        "warning_details": {
            "aggregates": aggregate_warnings,
            "secondary_states": secondary_state_warnings,
        },
        "lights": (
            {
                "on": sum(group["on"] for group in groups),
                "total": sum(group["total"] for group in groups),
                # Lights whose state is not reported; they are neither on nor off.
                "unavailable": sum(
                    not source["available"]
                    for group in groups
                    for source in group["sources"]
                ),
                # Group names and per-group counts are light runtime detail: administrators only.
                **(
                    {
                        "groups": [
                            {key: group[key] for key in ("id", "name", "on", "total")}
                            for group in groups
                        ]
                    }
                    if include_entities
                    else {}
                ),
            }
            if groups
            else None
        ),
        "environment": _environment(hass, area, include_entities),
        "room_usage": _room_usage(area),
        "cleaning": _cleaning(area),
        "sources": _source_coverage(hass, sources),
        "enabled_features": sorted(area.config.get(CONF_ENABLED_FEATURES, {})),
        **({"controls": _controls(hass, area)} if include_entities else {}),
        **_card_controls(hass, area, can_read),
        # Existing numeric aggregates shown on the Area card (administrators only); the
        # panel reads their current Home Assistant states. Nothing is aggregated here.
        **(
            {"measurements": _card_measurements(aggregates)} if include_entities else {}
        ),
        "automation": _automation(area, can_read),
    }


def _card_controls(
    hass: HomeAssistant, area: AdaptiveArea, can_read: Callable[[str], bool]
) -> dict[str, Any]:
    """Name the entities whose live state the Area card shows.

    A key is missing when the feature is not active, not configured or the user may
    not read the entity. No state is copied; the panel reads it from Home Assistant.
    """
    out: dict[str, Any] = {}
    if area.has_feature(CONF_FEATURE_CLIMATE_CONTROL):
        thermostat = area.feature_config(CONF_FEATURE_CLIMATE_CONTROL).get(
            CONF_CLIMATE_CONTROL_ENTITY_ID
        )
        if thermostat and can_read(thermostat):
            out["climate"] = {"entity_id": thermostat}
    switch_groups = [
        group["entity_id"]
        for group in switch_group_controls(hass, area)
        if group["category"] != SwitchGroupCategory.ALL and can_read(group["entity_id"])
    ]
    if switch_groups:
        out["switch_groups"] = switch_groups
    return out


def _card_measurements(aggregates: list[dict[str, Any]]) -> dict[str, str]:
    """Return the entity IDs of the Area's sensor aggregates by device class."""
    return {
        str(item["device_class"]): str(item["entity_id"])
        for item in aggregates
        if str(item.get("entity_id", "")).startswith("sensor.")
        and item.get("device_class")
    }


def _aggregate_without_entities(aggregate: dict[str, Any]) -> dict[str, Any]:
    """Return an aggregate for non-administrators: counts only, no entity IDs."""
    sources = aggregate.get("sources", [])
    return {
        key: value
        for key, value in aggregate.items()
        if key not in ("entity_id", "sources")
    } | {
        "sources": {
            "total": len(sources),
            "available": sum(bool(source.get("available")) for source in sources),
        }
    }


def _lamps_of_other_areas(
    hass: HomeAssistant, area: AdaptiveArea
) -> dict[str, set[str]]:
    """Map each lamp configured in light groups of other Areas to their names."""
    used: dict[str, set[str]] = {}
    for other in _areas(hass):
        # Meta Areas aggregate the lamps of their members; that is not sharing.
        if (
            other.id == area.id
            or other.is_meta()
            or not other.has_feature(CONF_FEATURE_LIGHT_GROUPS)
        ):
            continue
        feature = other.feature_config(CONF_FEATURE_LIGHT_GROUPS) or {}
        configured = [
            item for key in GROUP_MEMBER_KEYS for item in feature.get(key) or []
        ]
        excluded = set(other.config.get(CONF_EXCLUDE_ENTITIES) or [])
        for lamp in physical_lamps(hass, configured) - excluded:
            used.setdefault(lamp, set()).add(other.name)
    return used


def light_group_controls(
    hass: HomeAssistant, area: AdaptiveArea
) -> list[dict[str, Any]]:
    """Return the light groups of a regular Area that can be switched by hand.

    Only groups that exist at runtime are listed. State, availability and manual override
    are not copied: the panel reads them from the group entity itself. Meta Areas have
    none, their combined group would switch other Areas.
    """
    if area.is_meta() or not area.has_feature(CONF_FEATURE_LIGHT_GROUPS):
        return []
    feature = area.feature_config(CONF_FEATURE_LIGHT_GROUPS) or {}
    claims = meta_light_control(hass).holders()
    elsewhere = _lamps_of_other_areas(hass, area)
    controls: list[dict[str, Any]] = []
    for category in (*LIGHT_GROUP_CATEGORIES, LightGroupCategory.ALL):
        entity_id = _light_group_entity_id(hass, area, category)
        state = _live_state(hass, entity_id)
        if state is None:
            continue
        lamps = physical_lamps(hass, state.attributes.get("lights", []))
        claimed = {claims[lamp].action.value for lamp in lamps if lamp in claims}
        reach = resolve_lamps(hass, [entity_id])
        controls.append(
            {
                "category": str(category),
                "entity_id": entity_id,
                "activation": (
                    None
                    if category == LightGroupCategory.ALL
                    else feature.get(
                        LIGHT_GROUP_ACTIVATION[category],
                        LIGHT_GROUP_ACTIVATION_DEFAULTS[category],
                    )
                ),
                # What a Meta Area currently claims for lamps of this group.
                "meta_claim": (
                    None
                    if not claimed
                    else claimed.pop() if len(claimed) == 1 else "mixed"
                ),
                # A recognised group inside does not tell what it would switch.
                "blocked": bool(reach.unknown_groups or reach.unreadable),
                "shared": [
                    {"entity_id": lamp, "areas": sorted(elsewhere[lamp])}
                    for lamp in sorted(reach.lamps & elsewhere.keys())
                ],
            }
        )
    return controls


def switch_group_controls(
    hass: HomeAssistant, area: AdaptiveArea
) -> list[dict[str, Any]]:
    """Return the switch groups of a regular Area that exist at runtime.

    State, held and contradictory members are not copied: the panel reads them from
    the group entity itself.
    """
    if area.is_meta() or not area.has_feature(AdaptiveAreasFeatures.SWITCH_GROUPS):
        return []

    def _entity_id(key: str) -> str:
        return resolve_generated_entity_id(
            hass,
            AdaptiveAreasFeatureInfoSwitchGroups,
            SWITCH_DOMAIN,
            area.slug,
            key,
        )

    feature = area.feature_config(AdaptiveAreasFeatures.SWITCH_GROUPS) or {}
    controls: list[dict[str, Any]] = []
    for category in (*SWITCH_GROUP_CATEGORIES, SwitchGroupCategory.ALL):
        entity_id = _entity_id(
            "switch_group" if category == SwitchGroupCategory.ALL else str(category)
        )
        state = _live_state(hass, entity_id)
        if state is None:
            continue
        # What the automation does with this group at all.
        if category != SwitchGroupCategory.ALL and feature.get(
            SWITCH_GROUP_STATES[category]
        ):
            automatic = "active"
        else:
            automatic = (
                "clear_only" if state.attributes.get("inverse_action", True) else "none"
            )
        controls.append(
            {
                "category": str(category),
                "entity_id": entity_id,
                "automatic": automatic,
                "control_entity_id": _entity_id("switch_group_control"),
                # What a nested group would switch must be known.
                "blocked": switch_reach(hass, state.attributes.get("switches", []))[1],
            }
        )
    return controls


def build_area_detail(
    hass: HomeAssistant, area: AdaptiveArea, include_entities: bool = True
) -> dict[str, Any]:
    """Build a read-only area DTO from current runtime data.

    Non-administrators receive aggregated counts instead of entity identifiers
    and no light-group or control detail.
    """
    summary = build_area_summary(hass, area, include_entities)
    aggregates = _aggregates(hass, area)
    dark_source_id = _dark_source_id(area)
    if not include_entities:
        return {
            **summary,
            "presence": {
                "occupied": area.is_occupied(),
                "state": _presence_state(
                    hass,
                    area,
                    _source_coverage(hass, area.get_presence_sensors()),
                ),
                "sources": _source_coverage(hass, area.get_presence_sensors()),
            },
            "brightness_detail": {
                "state": summary["brightness"],
                "reason": "not_available_without_entities",
                "default_dark": False,
            },
            "aggregates": [_aggregate_without_entities(item) for item in aggregates],
            "environment": _environment(hass, area, include_entities=False),
            "sources": _source_coverage(hass, _area_sources(area)),
        }
    dark_source_data = (
        _state_data(hass.states.get(dark_source_id), dark_source_id)
        if dark_source_id
        else None
    )
    return {
        **summary,
        "presence": {
            "occupied": area.is_occupied(),
            "state": _presence_state(
                hass, area, _source_coverage(hass, area.get_presence_sensors())
            ),
            # Sorted like the other source lists: the order of the presence sensors
            # follows the setup order of the Areas, which varies between starts.
            "sources": [
                _state_data(hass.states.get(source), source)
                for source in sorted(area.get_presence_sensors())
            ],
        },
        "brightness_detail": {
            "state": summary["brightness"],
            "dark_source": dark_source_data,
            "reason": _brightness_reason(dark_source_data),
            "default_dark": dark_source_id is None and area.has_state(AREA_STATE_DARK),
        },
        "light_groups": _light_groups(hass, area),
        "light_group_controls": light_group_controls(hass, area),
        "switch_group_controls": switch_group_controls(hass, area),
        "aggregates": aggregates,
        "environment": _environment(hass, area),
        "sources": [
            _state_data(hass.states.get(source), source)
            for source in _area_sources(area)
        ],
        "controls": summary["controls"],
    }


# Allowlists for the decision trace export. Unknown values are replaced by "other"
# so that dynamic or future values never reach the panel unfiltered.
TRACE_FEATURES = frozenset(
    {
        "presence",
        "light_groups",
        "climate_control",
        "fan_control",
        "switch_groups",
        "media_player_control",
        "area_aware_media_player",
        "environment",
        "room_usage",
    }
)
TRACE_TRIGGERS = frozenset(
    {
        "area_state_changed",
        "presence_activity",
        "aggregate_sensor_changed",
        "play_media",
        "state_recalculated",
        "primary_environment_source_changed",
        "area_input_changed",
        "environment_changed",
        # Climate control: the thermostat became available again.
        "climate_available",
        # Climate control: a refused profile became possible on the thermostat.
        "climate_capabilities_changed",
        # Switch groups: a command from outside their automation.
        "manual",
        # Light groups: setup/reload, automation switched on, own group state, restore.
        "initial",
        "automation_enabled",
        "group_state_changed",
        "manual_command",
        "external_change",
        "presence_changed",
        "override_ended",
        # Hierarchical Meta Area light control (helpers/meta_light_control.py).
        "meta_state_changed",
        "child_state_changed",
        "membership_changed",
        "lamp_available",
        "group_added",
        "registered",
        "unregistered",
    }
)
TRACE_DECISIONS = frozenset(
    {
        "no_action",
        "turn_on",
        "turn_off",
        "set_preset",
        "apply_profile",
        "play_media",
        "presence_started",
        "presence_stopped",
        "state_transition",
        "manual_override_started",
        "manual_override_ended",
        "manual_profile",
    }
)
TRACE_OUTCOMES = frozenset(
    {
        "observed",
        "evaluated",
        "considered",
        "skipped",
        "executed",
        "failed",
        "tracked",
        "claimed",
        "suppressed",
        "released",
    }
)
TRACE_REASON_CODES = frozenset(
    {
        "action_executed",
        "action_failed",
        "action_partial",
        "climate_already_set",
        "entity_unavailable",
        "profile_keep",
        "presence_unknown",
        "unsupported_setting",
        "activation_disabled",
        "activation_state_matched",
        "activation_state_not_matched",
        "already_off",
        "already_on",
        "area_state_matched",
        "blocking_state_active",
        "cleaning_presence_started",
        "cleaning_presence_stopped",
        "control_action_in_progress",
        "control_disabled",
        "inverse_action_disabled",
        "darkness_requirement_not_met",
        "eligible_area_active",
        "manual_override_active",
        "no_eligible_areas",
        "no_eligible_entities",
        "no_environment_fan_request",
        "occupancy_threshold_not_met",
        "presence_cleared",
        "required_state_not_matched",
        "threshold_not_met",
        "clear_timeout_expired",
        "presence_control_on",
        "secondary_state_change",
        "extended_state_entered",
        "presence_detected",
        "presence_source_on",
        "motion_detected",
        "ble_presence",
        "wasp_presence",
        "meta_child_occupied",
        "meta_child_cleared",
        "dark_state_active",
        "bright_state_active",
        "sleep_state_active",
        "accent_state_active",
        "area_state_changed",
        "extended_state_inactive",
        "sleep_state_inactive",
        "accented_state_inactive",
        # Light group command execution (light.py, _run_group_command/_async_schedule_command).
        "stale_decision",
        "held_by_other_group",
        "excluded_lamp_left_out",
        "superseded_by_active_group",
        "superseded_by_switch_off",
        "conflicting_group_actions",
        "switch_membership_unknown",
        "conflict_resolved",
        "absence_confirmed",
        "already_in_target_state",
        "switch_unavailable",
        "manual_command",
        "manual_command_failed",
        "manual_command_partly_failed",
        "legacy_group_members_unknown",
        "legacy_group_excluded_lamp",
        "legacy_group_manual_override",
        "legacy_group_meta_claim",
        "legacy_group_gateway_unknown",
        "command_pending",
        "failed_not_retried",
        "group_unavailable",
        "initial_pending",
        "control_switch_unknown",
        # Manual override lifecycle: origin class of the change, restore.
        "manual_on",
        "manual_off",
        "origin_user_account",
        "origin_parent_context",
        "origin_unattributed",
        # Hierarchical Meta Area light control: claims, held-back wishes, unknown groups.
        "meta_claim_on_state",
        "meta_claim_off_state",
        "meta_claim_released",
        "claim_transferred",
        "call_in_flight",
        "outranked_by_higher_level",
        "lost_to_same_level",
        "manual_override_holds_lamp",
        "membership_unresolved",
        "lamp_unavailable",
        # Manual climate control and its override (switch/climate_control.py).
        "manual_requested",
        "command_sent",
        "command_unconfirmed",
        "external_change",
        "presence_changed",
        "override_released",
        "superseded",
        "control_disabled",
        "presence_unknown",
        "climate_already_set",
        "entity_unavailable",
        "profile_keep",
        "unsupported_setting",
        "action_executed",
        "action_failed",
        "action_partial",
        "area_state_matched",
        "manual_override_active",
        # Every reason of the shared light transition decision, without drift.
        *(reason.value for reason in TransitionReason),
    }
)
TRACE_STATES = frozenset(
    {"clear", "occupied", "extended", "dark", "bright", "sleep", "accented"}
)
_EXCEPTION_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
# Light group categories a trace entry may name (no entity ids).
TRACE_GROUPS = frozenset(
    [
        *(
            str(category)
            for category in [*LIGHT_GROUP_CATEGORIES, LightGroupCategory.ALL]
        ),
        "hierarchy",
    ]
)
_TRACE_MAX_TARGETS = 1000


def _allowed(value: Any, allowed: frozenset[str]) -> str:
    return value if isinstance(value, str) and value in allowed else "other"


def _trace_timestamp(value: Any) -> str | None:
    """Return the timestamp only when it is a valid ISO-8601 UTC value."""
    if not isinstance(value, str):
        return None
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value


def _trace_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Map one stored trace entry to the public DTO through allowlists."""
    raw_states = entry.get("area_state") or []
    raw_reasons = entry.get("reason_codes") or []
    raw_count = entry.get("target_count", 0)
    exception = entry.get("exception_class")
    return {
        "timestamp": _trace_timestamp(entry.get("timestamp")),
        "feature": _allowed(entry.get("feature"), TRACE_FEATURES),
        "trigger": _allowed(entry.get("trigger"), TRACE_TRIGGERS),
        "area_state": [
            state
            for state in (raw_states if isinstance(raw_states, list) else [])
            if state in TRACE_STATES
        ][:10],
        "decision": _allowed(entry.get("decision"), TRACE_DECISIONS),
        "outcome": _allowed(entry.get("outcome"), TRACE_OUTCOMES),
        "reason_codes": [
            code
            for code in (raw_reasons if isinstance(raw_reasons, list) else [])
            if code in TRACE_REASON_CODES
        ][:5],
        "target_count": (
            min(raw_count, _TRACE_MAX_TARGETS)
            if isinstance(raw_count, int) and raw_count >= 0
            else 0
        ),
        "from": entry.get("from") if entry.get("from") in TRACE_STATES else None,
        "to": entry.get("to") if entry.get("to") in TRACE_STATES else None,
        "exception_class": (
            exception
            if isinstance(exception, str) and _EXCEPTION_NAME.match(exception)
            else None
        ),
        "group": _allowed_group(entry.get("group")),
    }


def _allowed_group(value: Any) -> str | None:
    """Return a light group category of a trace entry, or None."""
    return value if isinstance(value, str) and value in TRACE_GROUPS else None


def _last_group_decision(area: AdaptiveArea, category: str) -> dict[str, Any] | None:
    """Return the newest traced decision of one light group, or None.

    Read from the Area's bounded in-memory trace; an older decision may have left it.
    """
    trace = getattr(area, "decision_trace", None)
    if trace is None:
        return None
    for entry in reversed(trace.export()):
        if entry.get("feature") == "light_groups" and entry.get("group") == category:
            public = _trace_entry(entry)
            return {
                key: public[key]
                for key in (
                    "timestamp",
                    "trigger",
                    "decision",
                    "outcome",
                    "reason_codes",
                )
            }
    return None


def _group_runtime(
    area: AdaptiveArea, category: str, state: State | None
) -> dict[str, Any]:
    """Runtime view of one group from its own attributes and the trace (no new state)."""
    attributes = state.attributes if state is not None else {}
    return {
        "controlling": (
            attributes.get("controlling")
            if isinstance(attributes.get("controlling"), bool)
            else None
        ),
        "manual_override": (
            attributes.get(ATTR_MANUAL_OVERRIDE)
            if isinstance(attributes.get(ATTR_MANUAL_OVERRIDE), bool)
            else None
        ),
        "last_decision": _last_group_decision(area, str(category)),
    }


def build_decision_trace(area: AdaptiveArea, limit: int = 20) -> dict[str, Any]:
    """Return the newest decisions of one area from its in-memory ring buffer.

    The buffer keeps at most DEFAULT_TRACE_LENGTH entries. Nothing is persisted.
    """
    limit = max(1, min(int(limit), 20))
    entries = area.decision_trace.export()[-limit:]
    entries.reverse()
    return {
        "area_id": str(area.id),
        "limit": limit,
        "entries": [_trace_entry(entry) for entry in entries],
    }


def _light_group_entity_id(
    hass: HomeAssistant, area: AdaptiveArea, category: str
) -> str:
    """Return the registered entity ID of one of the Area's light groups."""
    return resolve_generated_entity_id(
        hass,
        AdaptiveAreasFeatureInfoLightGroups,
        LIGHT_DOMAIN,
        area.slug,
        str(category),
    )


def _live_state(hass: HomeAssistant, entity_id: str) -> State | None:
    """Return the state of a loaded entity, or None.

    A registry entry without a loaded entity keeps a restored placeholder state
    (`restored: true`). Such a group does not exist at runtime and is not controllable.
    """
    state = hass.states.get(entity_id)
    if state is None or state.attributes.get("restored") is True:
        return None
    return state


def light_group_diagnostics(
    hass: HomeAssistant, area: AdaptiveArea
) -> list[dict[str, Any]]:
    """Read-only view of the native light groups of one Area.

    Uses the existing group entities and their attributes, and the existing helpers that
    decide which lights are group-owned. It computes no control decision of its own.
    """
    feature = area.feature_config(CONF_FEATURE_LIGHT_GROUPS) or {}
    groups: list[dict[str, Any]] = []
    for category in LIGHT_GROUP_CATEGORIES:
        configured = [str(item) for item in (feature.get(category) or [])]
        entity_id = _light_group_entity_id(hass, area, category)
        state = _live_state(hass, entity_id)
        activation = feature.get(
            LIGHT_GROUP_ACTIVATION[category],
            LIGHT_GROUP_ACTIVATION_DEFAULTS[category],
        )
        groups.append(
            {
                "category": category,
                "activation": activation,
                "configured_count": len(configured),
                "entity_id": entity_id if state is not None else None,
                "state": state.state if state is not None else None,
                "members": (
                    list(state.attributes.get("lights", []))
                    if state is not None
                    else []
                ),
                "members_resolved": state is not None,
                **_group_runtime(area, category, state),
            }
        )
    all_entity_id = _light_group_entity_id(hass, area, LightGroupCategory.ALL)
    all_state = _live_state(hass, all_entity_id)
    all_members = [
        str(item)
        for category in LIGHT_GROUP_CATEGORIES
        for item in (feature.get(category) or [])
    ]
    groups.append(
        {
            "category": LightGroupCategory.ALL,
            "activation": None,
            "configured_count": len(dict.fromkeys(all_members)),
            "entity_id": all_entity_id if all_state is not None else None,
            "state": all_state.state if all_state is not None else None,
            "members": (
                list(all_state.attributes.get("lights", []))
                if all_state is not None
                else []
            ),
            "members_resolved": all_state is not None,
            **_group_runtime(area, LightGroupCategory.ALL, all_state),
        }
    )
    return groups


def build_light_runtime_status(
    hass: HomeAssistant, area: AdaptiveArea
) -> dict[str, Any]:
    """Build a read-only snapshot of the Light section of one Area form.

    Shows the presence and brightness inputs, the thresholds and the automatic group control
    (native light groups, see control_path). Lights that belong to no group are not controlled
    automatically and are therefore not listed as a control path.
    """
    if not area.has_feature(CONF_FEATURE_LIGHT):
        return {"area_id": str(area.id), "light": {"enabled": False}}

    light_feature = area.feature_config(CONF_FEATURE_LIGHT) or {}
    thresholds = {
        "turn_on_below": light_feature.get("turn_on_below"),
        "turn_off_above": light_feature.get("turn_off_above"),
    }
    groups = light_group_diagnostics(hass, area)
    group_active = any(
        group["category"] != LightGroupCategory.ALL
        and group["entity_id"] is not None
        and group["activation"] != LIGHT_GROUP_ACTIVATION_DISABLED
        and group["configured_count"] > 0
        for group in groups
    )
    manual_groups = [
        group["entity_id"]
        for group in groups
        if group["entity_id"] is not None
        and _group_manual_override(hass, group["entity_id"])
    ]
    snapshot = light_source_snapshot(area)
    if snapshot is None:
        presence: dict[str, bool | None] = {"available": False, "occupied": None}
        illuminance: dict[str, bool | str | float | None] = {
            "configured": False,
            "entity_id": None,
            "available": False,
            "value": None,
        }
    else:
        presence = {
            "available": snapshot.presence_available,
            "occupied": snapshot.presence_state,
        }
        illuminance = {
            "configured": snapshot.illuminance_entity_id is not None,
            "entity_id": snapshot.illuminance_entity_id,
            "available": snapshot.illuminance_available,
            "value": snapshot.illuminance_value,
        }
    return {
        "area_id": str(area.id),
        "light": {
            "enabled": True,
            "presence": presence,
            "illuminance": illuminance,
            "thresholds": thresholds,
            # A group is overridden after a manual change of its members (CLEAR ends it).
            "override": {
                "mode": "MANUAL" if manual_groups else "NONE",
                "groups": manual_groups,
            },
            "control_path": {
                "group_active": group_active,
                "groups": groups,
                # The Area's actual light control switch, as the groups read it.
                "control_switch": _light_control_switch(area),
            },
        },
    }


def _light_control_switch(area: AdaptiveArea) -> dict[str, Any]:
    """Return the registered light control switch of an Area and whether it is on."""
    switch = getattr(area, "light_control_switch", None)
    return {
        "entity_id": switch.entity_id if switch is not None else None,
        "enabled": bool(switch is not None and switch.is_on),
    }


def _group_manual_override(hass: HomeAssistant, entity_id: str) -> bool:
    """Return whether a native light group reports a manual override."""
    state = hass.states.get(entity_id)
    return state is not None and state.attributes.get(ATTR_MANUAL_OVERRIDE) is True


def build_climate_runtime_status(
    hass: HomeAssistant, area: AdaptiveArea
) -> dict[str, Any]:
    """Build a read-only Climate Control runtime snapshot for one Area."""
    enabled = area.has_feature(CONF_FEATURE_CLIMATE_CONTROL)
    config = area.feature_config(CONF_FEATURE_CLIMATE_CONTROL) if enabled else {}
    target_entity = config.get(CONF_CLIMATE_CONTROL_ENTITY_ID)
    target_state = hass.states.get(target_entity) if target_entity else None
    target_available = target_state is not None and target_state.state not in (
        STATE_UNAVAILABLE,
        STATE_UNKNOWN,
    )
    relevant_states = [
        str(state)
        for state in area.states
        if state
        in {
            AreaStates.CLEAR,
            AreaStates.SLEEP,
            AreaStates.EXTENDED,
            AreaStates.OCCUPIED,
        }
    ]
    controller = getattr(area, "climate_control_switch", None) if enabled else None
    controller_on = bool(controller and controller.is_on)
    decision = controller.runtime_decision() if controller else None
    profile = decision.profile if decision else None
    unit = hass.config.units.temperature_unit
    action = wanted_settings(profile, unit) if profile else {}
    reason = decision.reason if decision else None
    if (
        profile
        and action
        and controller is not None
        and controller.handled_identity == action_identity(profile, unit)
        and (controller.last_result or {}).get("outcome") in ("executed", "unchanged")
    ):
        reason = "unchanged"
    override = controller.override if controller else None
    if override is not None:
        reason = "manual_override"
    return {
        "area_id": str(area.id),
        "enabled": enabled,
        "controller_on": controller_on,
        "automation_entity": getattr(controller, "entity_id", None),
        "manual_override": (
            {"source": override.source, "profile": override.profile}
            if override
            else None
        ),
        "profiles": _manual_climate_profiles(controller, target_state, unit),
        "target_entity": target_entity,
        "target_available": target_available,
        "area_states": relevant_states,
        "current_preset": (
            target_state.attributes.get(ATTR_PRESET_MODE)
            if target_available and target_state is not None
            else None
        ),
        "occupancy_threshold": (
            config.get(
                CONF_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
                DEFAULT_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
            )
            if enabled
            else None
        ),
        "occupancy_pending": bool(controller and controller.occupancy_pending),
        "decision": (
            str(decision.state) if action and decision is not None else "no_action"
        ),
        "configured_preset": action.get("preset"),
        "active_state": (
            str(decision.state) if profile and decision is not None else None
        ),
        "control_type": profile.control_type if profile else None,
        "action": action,
        "temperature_unit": unit,
        "reason": reason,
        "last_result": controller.last_result if controller else None,
        "shared_with": _areas_sharing_thermostat(hass, area, target_entity),
    }


def _manual_climate_profiles(
    controller: Any, target_state: State | None, unit: str
) -> list[dict[str, Any]]:
    """Return the profiles that send something, for manual use in the panel."""
    if controller is None:
        return []
    out: list[dict[str, Any]] = []
    for state, profile in controller.profiles().items():
        action = wanted_settings(profile, unit)
        if not action:
            continue
        out.append(
            {
                "state": str(state),
                "control_type": profile.control_type,
                "action": action,
                "supported": bool(
                    target_state is not None
                    and is_available(target_state)
                    and not unsupported_settings(action, target_state)
                ),
            }
        )
    return out


def _areas_sharing_thermostat(
    hass: HomeAssistant, area: AdaptiveArea, target_entity: str | None
) -> list[str]:
    """Return the other loaded Areas whose Climate control uses the same entity."""
    if not target_entity:
        return []
    return sorted(
        str(other.name)
        for other in _areas(hass)
        if str(other.id) != str(area.id)
        and other.has_feature(CONF_FEATURE_CLIMATE_CONTROL)
        and other.feature_config(CONF_FEATURE_CLIMATE_CONTROL).get(
            CONF_CLIMATE_CONTROL_ENTITY_ID
        )
        == target_entity
    )


def _areas(hass: HomeAssistant) -> Iterable[AdaptiveArea]:
    """Yield loaded areas only."""
    yield from iter_runtime_areas(hass)


def _count_presence(summaries: list[dict[str, Any]], state: str) -> int:
    """Count physical Areas with the given presence state (Meta-Areas excluded)."""
    return sum(
        1
        for summary in summaries
        if summary.get("type") != "meta"
        and (summary.get("presence") or {}).get("state") == state
    )


def build_overview(
    hass: HomeAssistant,
    include_entities: bool = True,
    can_read: Callable[[str], bool] | None = None,
) -> dict[str, Any]:
    """Build the complete lightweight overview without global entity discovery."""
    areas = sorted(_areas(hass), key=lambda area: area.name.casefold())
    summaries = [
        build_area_summary(hass, area, include_entities, can_read) for area in areas
    ]
    return {
        "areas": summaries,
        "enabled_feature_tabs": sorted(
            {
                feature
                for summary in summaries
                for feature in summary["enabled_features"]
            }
        ),
        "counts": {
            "areas": sum(not area.is_meta() for area in areas),
            "meta_areas": sum(area.is_meta() for area in areas),
            # Legacy semantics (automation decision, includes Meta-Areas); kept unchanged.
            "occupied": sum(area.is_occupied() for area in areas),
            # Physical Areas only, same presence semantics as the Area cards.
            "physical_occupied": _count_presence(summaries, "occupied"),
            "physical_clear": _count_presence(summaries, "clear"),
            "physical_unknown": _count_presence(summaries, "unknown"),
            "dark": sum(area.has_state(AREA_STATE_DARK) for area in areas),
            "bright": sum(area.has_state(AREA_STATE_BRIGHT) for area in areas),
            "lights_on": sum((item["lights"] or {}).get("on", 0) for item in summaries),
        },
    }


def build_diagnostics(hass: HomeAssistant, version: str | None) -> dict[str, Any]:
    """Report simple read-only dashboard diagnostics."""
    areas = list(_areas(hass))
    issues = []
    adaptive_entity_count = 0
    unavailable = 0
    unknown_sources = 0
    for area in areas:
        try:
            detail = build_area_detail(hass, area)
        except Exception:  # Diagnostics must not hide every other Area.
            _LOGGER.exception(
                "Unable to build dashboard diagnostics for area %s", area.id
            )
            issues.append(
                {
                    # The diagnostics of this Area could not be built: an actual error.
                    "severity": "error",
                    "area_id": str(area.id),
                    "code": "diagnostics_unavailable",
                    "message": "Some diagnostics are unavailable.",
                }
            )
            continue
        adaptive_entity_count += len(_generated_states(hass, area))
        # Unknown sources are not technical faults: they are counted separately.
        unavailable += sum(
            _status_of(source) in ("unavailable", "missing")
            for source in detail["sources"]
        )
        unknown_sources += sum(
            _status_of(source) == "unknown" for source in detail["sources"]
        )
        for aggregate in detail["aggregates"]:
            if aggregate["source_count"] == 0:
                issues.append(
                    {
                        # An aggregate whose sources were removed: information, the
                        # aggregate simply has nothing to combine.
                        "severity": "info",
                        "area_id": detail["id"],
                        "code": "empty_aggregate",
                        "message": "Aggregate has no sources.",
                    }
                )

        issues.extend(
            {
                "severity": "warning",
                "area_id": detail["id"],
                "code": "unavailable_source",
                "message": "A source is unavailable.",
            }
            for source in detail["sources"]
            if _status_of(source) in ("unavailable", "missing")
        )
        # Informational only: an unknown state is not reported as a fault.
        issues.extend(
            {
                "severity": "info",
                "area_id": detail["id"],
                "code": "unknown_source",
                "message": "A source state is unknown.",
            }
            for source in detail["sources"]
            if _status_of(source) == "unknown"
        )
    return {
        "version": version,
        "area_count": sum(not area.is_meta() for area in areas),
        "meta_area_count": sum(area.is_meta() for area in areas),
        "adaptive_entity_count": adaptive_entity_count,
        "unavailable_source_count": unavailable,
        "unknown_source_count": unknown_sources,
        # False while any source state is unknown or an Area's diagnostics failed:
        # an empty issue list then says nothing about completeness.
        "data_complete": unknown_sources == 0
        and not any(issue["code"] == "diagnostics_unavailable" for issue in issues),
        "empty_aggregate_count": sum(
            issue["code"] == "empty_aggregate" for issue in issues
        ),
        "warning_count": sum(issue["severity"] == "warning" for issue in issues),
        "error_count": sum(issue["severity"] == "error" for issue in issues),
        "issues": issues,
    }
