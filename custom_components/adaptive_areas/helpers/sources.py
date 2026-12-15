"""Shared entity-source discovery for Adaptive Areas features."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from math import isfinite
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import LIGHT_LUX
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.device_tracker.const import (
    DOMAIN as DEVICE_TRACKER_DOMAIN,
)
from homeassistant.components.media_player.const import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.components.remote import DOMAIN as REMOTE_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    STATE_OFF,
    STATE_ON,
    STATE_OPEN,
    STATE_PLAYING,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.area_registry import async_get as async_get_area_registry
from homeassistant.helpers.device_registry import (
    async_entries_for_area,
    async_get as async_get_device_registry,
)
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.helpers.entity_registry import (
    RegistryEntry,
    async_get as async_get_entity_registry,
)

from custom_components.adaptive_areas.helpers.light_ownership_runtime import (
    resolve_lamps,
)
from custom_components.adaptive_areas.helpers.entity_identity import (
    resolve_generated_entity_id,
)
from custom_components.adaptive_areas.runtime_data import iter_runtime_areas
from custom_components.adaptive_areas.const import (
    AREA_TYPE_META,
    CONF_AREA_ILLUMINANCE_SENSOR,
    CONF_BLE_TRACKER_ENTITIES,
    CONF_FEATURE_BLE_TRACKERS,
    CONF_ACCENT_LIGHTS,
    CONF_ACCENT_LIGHTS_ACTIVATION,
    CONF_EXCLUDE_ENTITIES,
    CONF_FEATURE_LIGHT,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACTIVATION,
    CONF_SLEEP_LIGHTS,
    CONF_SLEEP_LIGHTS_ACTIVATION,
    CONF_TASK_LIGHTS,
    CONF_TASK_LIGHTS_ACTIVATION,
    CONF_TYPE,
    LIGHT_GROUP_ACTIVATION_DEFAULTS,
    LIGHT_GROUP_ACTIVATION_DISABLED,
    CONF_GLOBAL_LIGHT_SENSOR,
    CONF_GLOBAL_OPTIONS,
    CONF_ID,
    CONF_INCLUDE_ENTITIES,
    CONF_PRESENCE_DEVICE_PLATFORMS,
    CONF_PRESENCE_SENSOR_DEVICE_CLASS,
    DEFAULT_PRESENCE_DEVICE_PLATFORMS,
    DEFAULT_PRESENCE_DEVICE_SENSOR_CLASS,
    DOMAIN,
    AdaptiveAreasFeatureInfoBLETrackers,
    AdaptiveAreasFeatureInfoPresenceHold,
    AdaptiveAreasFeatureInfoPresenceTracking,
    AdaptiveAreasFeatureInfoWaspInABox,
)

if TYPE_CHECKING:
    # Only an annotation: Home Assistant 2026.8 does not define ChildDeviceEntry yet.
    from homeassistant.helpers.device_registry import ChildDeviceEntry

    from custom_components.adaptive_areas.base.adaptive import AdaptiveArea

_PRESENCE_SOURCE_ACTIVE_STATES: dict[str, frozenset[str]] = {
    BINARY_SENSOR_DOMAIN: frozenset((STATE_ON, STATE_OPEN)),
    # `playing` is an activity indicator, not proof of presence. `on` alone (powered
    # but idle) is not an active presence source.
    MEDIA_PLAYER_DOMAIN: frozenset((STATE_PLAYING,)),
    # Remote `on` has no reliable presence semantics. Remotes are therefore never
    # discovered automatically; only an explicit include makes them a source.
    REMOTE_DOMAIN: frozenset((STATE_ON,)),
    # Presence Hold is an integration-owned source, not a discoverable platform.
    SWITCH_DOMAIN: frozenset((STATE_ON,)),
}

SUPPORTED_PHYSICAL_PRESENCE_SOURCE_DOMAINS = frozenset(
    (
        BINARY_SENSOR_DOMAIN,
        DEVICE_TRACKER_DOMAIN,
        MEDIA_PLAYER_DOMAIN,
        REMOTE_DOMAIN,
    )
)
_INACTIVE_TRACKER_STATES = frozenset(("not_home", "work", "school"))


@dataclass(frozen=True, slots=True)
class LightSourceSnapshot:
    """Read-only brightness and presence inputs of one regular Area."""

    area_id: str
    illuminance_entity_id: str | None
    illuminance_available: bool
    illuminance_value: float | None
    presence_source_entity_ids: tuple[str, ...]
    presence_available: bool
    presence_state: bool | None


def area_config_is_meta(hass: HomeAssistant, config: Mapping[str, Any]) -> bool:
    """Return whether one stored Area configuration describes a Meta Area.

    The stored type decides, never the ID alone: Home Assistant Areas and floors have
    separate ID spaces, so an Area can use the ID of a floor or of a Meta type. A
    configuration without a type is a Meta Area only if no such Area exists.
    """
    if CONF_TYPE in config:
        return bool(config[CONF_TYPE] == AREA_TYPE_META)
    return (
        async_get_area_registry(hass).async_get_area(str(config.get(CONF_ID))) is None
    )


def device_area_id(hass: HomeAssistant, device_id: str | None) -> str | None:
    """Return a device's own Area, or the one a child device inherits."""
    if device_id is None:
        return None
    device_registry = async_get_device_registry(hass)
    visited: set[str] = set()
    device: DeviceEntry | ChildDeviceEntry | None = device_registry.async_get(device_id)
    while device is not None and device.id not in visited:
        visited.add(device.id)
        if device.area_id is not None:
            return device.area_id
        parent_device_id = getattr(device, "parent_device_id", None)
        if parent_device_id is None:
            return None
        device = device_registry.async_get(parent_device_id)
    return None


def entity_area_id(hass: HomeAssistant, entry: RegistryEntry) -> str | None:
    """Return the effective Home Assistant Area of a registered entity.

    The entity's own Area wins; without one it inherits its device's Area. Home
    Assistant's `async_get_effective_area_id` has the same rule but is missing in
    the oldest supported release.
    """
    if entry.area_id is not None:
        return entry.area_id
    return device_area_id(hass, entry.device_id)


def area_registry_entries(
    hass: HomeAssistant, area_id: str | None
) -> list[RegistryEntry]:
    """Return the registered entities whose effective Area is `area_id`.

    Every entity belongs to at most one Area. Entities inherited through a device
    are returned without disabled ones; callers filter disabled entities anyway.
    Explicit user selections are not part of this; callers add them.
    """
    if area_id is None:
        return []
    entity_registry = async_get_entity_registry(hass)
    inherited = [
        entry
        for device in async_entries_for_area(async_get_device_registry(hass), area_id)
        for entry in entity_registry.entities.get_entries_for_device_id(device.id)
        if entry.area_id is None
    ]
    return inherited + list(entity_registry.entities.get_entries_for_area_id(area_id))


def device_belongs_to_area(
    hass: HomeAssistant,
    device_id: str | None,
    area_id: str | None,
) -> bool:
    """Return whether a device's own or inherited Area matches an Area."""
    return area_id is not None and device_area_id(hass, device_id) == area_id


def current_area_entity_ids(
    hass: HomeAssistant, config: dict[str, Any], loaded_entity_ids: Iterable[str]
) -> list[str]:
    """Drop loaded entities that the registry has meanwhile placed elsewhere.

    An Area loads its entity list once; without a reload it may still hold a moved
    entity. Explicit includes, entities without a registry entry and everything a
    Meta Area loaded are kept.
    """
    if config.get(CONF_TYPE) == AREA_TYPE_META:
        return list(loaded_entity_ids)
    registry = async_get_entity_registry(hass)
    explicit = set(config.get(CONF_INCLUDE_ENTITIES, []))
    return [
        entity_id
        for entity_id in loaded_entity_ids
        if entity_id in explicit
        or (entry := registry.async_get(entity_id)) is None
        or entity_area_id(hass, entry) == config.get(CONF_ID)
    ]


def configured_entity_usable(
    hass: HomeAssistant, config: dict[str, Any], entity_id: str
) -> bool:
    """Return whether an explicitly selected entity can be used, whatever its Area.

    A deliberate user selection is not limited to the Home Assistant Area. Excluded,
    disabled, generated and unknown entities are not used.
    """
    if entity_id in config.get(CONF_EXCLUDE_ENTITIES, []):
        return False
    entry = async_get_entity_registry(hass).async_get(entity_id)
    if entry is None:
        return hass.states.get(entity_id) is not None
    return not entry.disabled and entry.platform != DOMAIN


def is_presence_source_active(
    hass: HomeAssistant,
    entity_id: str,
    state: State | str | None,
    *,
    area_id: str | None = None,
) -> bool:
    """Return whether a source has an active state for its entity domain."""
    state_value = state.state if isinstance(state, State) else state
    if state_value is None:
        return False
    normalized_state = state_value.casefold()
    if normalized_state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return False
    domain = entity_id.partition(".")[0]
    if domain == DEVICE_TRACKER_DOMAIN:
        if normalized_state == "home":
            return True
        if normalized_state in _INACTIVE_TRACKER_STATES or area_id is None:
            return False
        if state_value == area_id:
            return True
        matched_area = async_get_area_registry(hass).async_get_area_by_name(state_value)
        return matched_area is not None and matched_area.id == area_id
    return state_value in _PRESENCE_SOURCE_ACTIVE_STATES.get(domain, frozenset())


def entity_device_class(hass: HomeAssistant, entity_id: str) -> str | None:
    """Return an entity's current or registered device class."""
    state = hass.states.get(entity_id)
    device_class = (
        state.attributes.get(ATTR_DEVICE_CLASS) if state is not None else None
    )
    if device_class is not None:
        return str(device_class)
    entry = async_get_entity_registry(hass).async_get(entity_id)
    if entry is None:
        return None
    return entry.device_class or entry.original_device_class


def area_entity_ids(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    config: dict[str, Any],
    *,
    domain: str | None = None,
) -> set[str]:
    """Return usable registered Area entities plus explicit includes.

    A Meta Area (floor, interior, exterior, global) is not a Home Assistant Area:
    an HA Area that happens to share its ID is none of its sources.
    """
    entity_registry = async_get_entity_registry(hass)
    explicit = {
        entity_id
        for entity_id in config.get(CONF_INCLUDE_ENTITIES, [])
        if isinstance(entity_id, str)
    }
    area_id = None if config.get(CONF_TYPE) == AREA_TYPE_META else config.get(CONF_ID)
    candidates = {entry.entity_id for entry in area_registry_entries(hass, area_id)}
    candidates.update(explicit)
    excluded = set(config.get(CONF_EXCLUDE_ENTITIES, []))
    result: set[str] = set()
    for entity_id in candidates - excluded:
        entry = entity_registry.async_get(entity_id)
        if entry is None:
            # Explicitly included entities may exist only as state (for example
            # template entities without unique_id). The panel offers every state,
            # so an explicit include must not be dropped silently.
            if (
                entity_id in explicit
                and hass.states.get(entity_id) is not None
                and (domain is None or entity_id.partition(".")[0] == domain)
            ):
                result.add(entity_id)
            continue
        if domain is not None and entry.domain != domain:
            continue
        if entity_id not in explicit and (
            entry.disabled or entry.config_entry_id == config_entry.entry_id
        ):
            continue
        if entry.platform == DOMAIN and entry.config_entry_id == config_entry.entry_id:
            continue
        result.add(entity_id)
    return result


_AUTOMATIC_GROUPS = (
    (CONF_OVERHEAD_LIGHTS, CONF_OVERHEAD_LIGHTS_ACTIVATION),
    (CONF_SLEEP_LIGHTS, CONF_SLEEP_LIGHTS_ACTIVATION),
    (CONF_ACCENT_LIGHTS, CONF_ACCENT_LIGHTS_ACTIVATION),
    (CONF_TASK_LIGHTS, CONF_TASK_LIGHTS_ACTIVATION),
)


def automatic_member_activations(groups: Mapping[str, Any]) -> list[str]:
    """Return the configured members of the active (not disabled) automatic groups of one Area.

    `groups` is the light group feature mapping of one Area. Used by the Area and by the
    Area-wide ownership check, so both read the same activation rules.
    """
    groups = groups or {}
    listed: list[str] = []
    for member_key, activation_key in _AUTOMATIC_GROUPS:
        activation = groups.get(
            activation_key, LIGHT_GROUP_ACTIVATION_DEFAULTS[member_key]
        )
        if activation == LIGHT_GROUP_ACTIVATION_DISABLED:
            continue
        value = groups.get(member_key) or []
        if isinstance(value, str):
            value = [value]
        listed.extend(str(item) for item in value)
    return listed


def automatic_group_lights(area: AdaptiveArea) -> frozenset[str]:
    """Physical lights that an actively automated light group of this Area controls.

    Only groups whose activation is not disabled count. Members that cannot be resolved
    are included as well: an unclear owner must never receive an uncontrolled policy call.
    """
    groups = area.feature_config(CONF_FEATURE_LIGHT_GROUPS) or {}
    listed = automatic_member_activations(groups)
    if not listed:
        return frozenset()
    resolution = resolve_lamps(area.hass, listed)
    return resolution.lamps | resolution.doubtful


def is_illuminance_state(state: State) -> bool:
    """Accept illuminance device class or the exact lx unit; never convert others."""
    attributes = state.attributes
    return bool(
        attributes.get("device_class") == SensorDeviceClass.ILLUMINANCE
        or attributes.get("unit_of_measurement") == LIGHT_LUX
    )


def light_illuminance_entity_id(area: AdaptiveArea) -> str | None:
    """Return the numeric lux sensor of this Area (Light decision and Dark state).

    Priority (no fallback between them): the Area's own `illuminance_entity`; if none is
    configured, the global light sensor; otherwise None (UNKNOWN). A configured Area sensor
    that is unavailable stays the source: the global sensor is never used as a fallback.
    """
    own = area.config.get(CONF_AREA_ILLUMINANCE_SENSOR)
    if isinstance(own, str) and own:
        return own
    global_options = area.hass_config.options.get(CONF_GLOBAL_OPTIONS, {})
    global_sensor = (
        global_options.get(CONF_GLOBAL_LIGHT_SENSOR)
        if isinstance(global_options, dict)
        else None
    )
    return global_sensor if isinstance(global_sensor, str) and global_sensor else None


def light_source_snapshot(area: AdaptiveArea) -> LightSourceSnapshot | None:
    """Resolve read-only Light inputs for one regular Area with the new feature."""
    if area.is_meta() or not area.has_feature(CONF_FEATURE_LIGHT):
        return None

    illuminance_entity_id = light_illuminance_entity_id(area)
    illuminance_state = (
        area.hass.states.get(illuminance_entity_id)
        if illuminance_entity_id is not None
        else None
    )
    presence_source_entity_ids = tuple(sorted(set(area.get_presence_sensors())))
    presence_available = area_presence_available(area)
    return LightSourceSnapshot(
        area_id=area.id,
        illuminance_entity_id=illuminance_entity_id,
        illuminance_available=_state_available(illuminance_state),
        illuminance_value=_numeric_state_value(illuminance_state),
        presence_source_entity_ids=presence_source_entity_ids,
        presence_available=presence_available,
        presence_state=shared_presence_state(area) if presence_available else None,
    )


def area_presence_available(area: AdaptiveArea) -> bool:
    """Return True when at least one presence source of the Area has a usable state."""
    return any(
        _state_available(area.hass.states.get(entity_id))
        for entity_id in sorted(set(area.get_presence_sensors()))
    )


def _generated_presence_sources(area: AdaptiveArea) -> set[str]:
    """Return the presence sources the integration generates for an Area itself."""
    return {
        resolve_generated_entity_id(area.hass, feature, domain, area.slug)
        for feature, domain in (
            (AdaptiveAreasFeatureInfoPresenceHold, SWITCH_DOMAIN),
            (AdaptiveAreasFeatureInfoWaspInABox, BINARY_SENSOR_DOMAIN),
            (AdaptiveAreasFeatureInfoBLETrackers, BINARY_SENSOR_DOMAIN),
        )
    }


def _measuring_sources(area: AdaptiveArea) -> set[str]:
    """Return the sources of a regular Area that measure presence themselves.

    Presence Hold, Wasp in a Box and the BLE monitor report `off` also while nothing is
    measured; the BLE monitor counts through the sensors it reads.
    """
    measuring = set(area.get_presence_sensors()) - _generated_presence_sources(area)
    if area.has_feature(CONF_FEATURE_BLE_TRACKERS):
        measuring.update(
            area.feature_config(CONF_FEATURE_BLE_TRACKERS).get(
                CONF_BLE_TRACKER_ENTITIES, []
            )
        )
    return measuring


def area_absence_measurable(area: AdaptiveArea) -> bool:
    """Return True when a measuring source of a regular Area has a usable state.

    Used for the published presence only: the light control keeps
    area_presence_available().
    """
    return any(
        _state_available(area.hass.states.get(entity_id))
        for entity_id in _measuring_sources(area)
    )


def area_absence_unconfirmed(area: AdaptiveArea) -> bool:
    """Return True when an Area has presence sources to measure with and none tells now.

    Then a clear Area is a clear timeout that ran out, not a departure that was measured.
    A regular Area without any measuring source (only Presence Hold, or nothing) is not
    unconfirmed: it never had a measurement to lose and keeps its behaviour. A Meta Area
    is unconfirmed while no member is present and at least one member cannot tell: a
    member that reports `off` does not outvote another that is lost.
    """
    if area.is_meta():
        return _meta_absence_unconfirmed(area)
    measuring = _measuring_sources(area)
    return bool(measuring) and not any(
        _state_available(area.hass.states.get(item)) for item in measuring
    )


def _meta_absence_unconfirmed(area: AdaptiveArea) -> bool:
    """Return True when no member of a Meta Area is present and one cannot tell.

    A member that publishes `unknown` is only lost if it has measuring sources and none
    works: a member without any (only Presence Hold, or nothing) never measured and
    keeps its behaviour, like a regular Area of that kind.
    """
    slugs = list(getattr(area, "child_areas", []))
    members = {
        slug: resolve_generated_entity_id(
            area.hass,
            AdaptiveAreasFeatureInfoPresenceTracking,
            BINARY_SENSOR_DOMAIN,
            slug,
        )
        for slug in slugs
    }
    states = {
        slug: area.hass.states.get(entity_id)
        for slug, entity_id in members.items()
        if entity_id
    }
    if any(state is not None and state.state == STATE_ON for state in states.values()):
        return False
    children = {
        child.slug: child
        for child in iter_runtime_areas(area.hass)
        if not child.is_meta() and child.slug in states
    }
    for slug, state in states.items():
        if state is not None and state.state == STATE_OFF:
            continue
        child = children.get(slug)
        if child is not None and not area_absence_unconfirmed(child):
            continue
        return True
    return False


def area_presence_known(area: AdaptiveArea) -> bool:
    """Return whether the occupancy of an Area may drive an automatic decision.

    The occupancy needs a usable source (area_presence_available) that is not merely a
    generated helper beside lost measuring sources. A Presence Hold, Wasp in a Box or
    BLE monitor that is active is an explicit statement of presence and is kept.
    """
    if not area_presence_available(area):
        return False
    if not area_absence_unconfirmed(area):
        return True
    return area.is_occupied() and any(
        is_presence_source_active(
            area.hass, entity_id, area.hass.states.get(entity_id), area_id=area.id
        )
        for entity_id in _generated_presence_sources(area)
    )


def area_absence_confirmed(area: AdaptiveArea) -> bool:
    """Return True when an unoccupied Area is known to be empty, not merely unmeasured.

    The rule behind the published `off` of the presence sensor: a regular Area needs a
    usable measuring source, a Meta Area needs every member to report absence.
    """
    if not area.is_meta():
        return area_absence_measurable(area)
    members = [area.hass.states.get(item) for item in area.get_presence_sensors()]
    return bool(members) and all(
        member is not None and member.state == STATE_OFF for member in members
    )


def shared_presence_state(area: AdaptiveArea) -> bool:
    """Return the Area occupancy that Policy and light groups both read.

    The value is the Area state `occupied` after its update. It is only meaningful
    together with area_presence_available(); callers must check availability first.
    """
    return area.is_occupied()


def _state_available(state: State | None) -> bool:
    """Return availability without excluding a configured/discovered source."""
    return state is not None and state.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)


def _numeric_state_value(state: State | None) -> float | None:
    """Return a finite numeric source value without unit conversion or policy."""
    if state is None or not _state_available(state):
        return None
    try:
        value = float(state.state)
    except TypeError, ValueError:
        return None
    return value if isfinite(value) else None


def physical_presence_source_ids(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    config: dict[str, Any],
    *,
    loaded_entity_ids: Iterable[str] = (),
) -> list[str]:
    """Return physical entities accepted by Adaptive Area presence tracking."""
    platforms = config.get(
        CONF_PRESENCE_DEVICE_PLATFORMS, DEFAULT_PRESENCE_DEVICE_PLATFORMS
    )
    device_classes = config.get(
        CONF_PRESENCE_SENSOR_DEVICE_CLASS, DEFAULT_PRESENCE_DEVICE_SENSOR_CLASS
    )
    # An explicit include is a deliberate user choice: it bypasses only the
    # binary_sensor device-class filter. Exclusions were already applied by
    # area_entity_ids(), and unknown/unavailable states are never active.
    explicit = {
        entity_id
        for entity_id in config.get(CONF_INCLUDE_ENTITIES, [])
        if isinstance(entity_id, str)
    }
    result: list[str] = []
    excluded = set(config.get(CONF_EXCLUDE_ENTITIES, []))
    candidates = area_entity_ids(hass, config_entry, config)
    candidates.update(
        entity_id
        for entity_id in current_area_entity_ids(hass, config, loaded_entity_ids)
        if entity_id not in excluded
    )
    for entity_id in sorted(candidates):
        domain = entity_id.partition(".")[0]
        if (
            domain not in platforms
            or domain not in SUPPORTED_PHYSICAL_PRESENCE_SOURCE_DOMAINS
        ):
            continue
        if entity_id not in explicit and domain == REMOTE_DOMAIN:
            # No explicit presence semantics for remotes: automatic discovery never
            # turns a remote into a presence source.
            continue
        if (
            domain == "binary_sensor"
            and entity_id not in explicit
            and entity_device_class(hass, entity_id) not in device_classes
        ):
            continue
        result.append(entity_id)
    return result
