"""ConfigEntry-backed Area configuration used by the admin panel."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.area_registry import async_get as async_get_area_registry
from homeassistant.helpers.floor_registry import async_get as async_get_floor_registry

from custom_components.adaptive_areas.helpers.lifecycle import (
    CONF_LIFECYCLES,
    CONF_RETAINED_GENERATIONS,
    lifecycle_of,
    with_added_area,
    with_retained_generation,
    without_area,
)
from custom_components.adaptive_areas.const import (
    MetaAreaType,
    AREA_STATE_EXTENDED,
    AREA_STATE_OCCUPIED,
    AREA_STATE_SLEEP,
    CONF_FAN_GROUPS_REQUIRED_STATE,
    CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER,
    CONF_FEATURE_BLE_TRACKERS,
    CONF_FEATURE_FAN_GROUPS,
    CONF_FEATURE_HEALTH,
    CONF_FEATURE_PRESENCE_HOLD,
    CONF_FEATURE_ROOM_USAGE,
    CONF_FEATURE_WASP_IN_A_BOX,
    CONF_HEALTH_SENSOR_DEVICE_CLASSES,
    CONF_NOTIFY_STATES,
    CONF_WASP_IN_A_BOX_WASP_DEVICE_CLASSES,
    CONFIGURABLE_FEATURES,
    DISTRESS_SENSOR_CLASSES,
    FAN_GROUPS_ALLOWED_TRACKED_DEVICE_CLASS,
    WASP_IN_A_BOX_WASP_DEVICE_CLASSES,
    CONF_EXCLUDE_ENTITIES,
    CONF_RETAINED_FEATURES,
    CONF_AREA_ILLUMINANCE_SENSOR,
    AREA_TYPE_META,
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    CONF_CLIMATE_CONTROL_ENTITY_ID,
    CLIMATE_CONTROL_FEATURE_SCHEMA_ENTITY_SELECT,
    CLIMATE_CONTROL_PROFILE_KEYS,
    CONF_FEATURE_CLIMATE_CONTROL,
    CONF_FEATURE_LIGHT,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_GLOBAL_ENTRY,
    CONF_GLOBAL_OPTIONS,
    CONF_FEATURE_LIST,
    CONF_FEATURE_LIST_GLOBAL,
    CONF_FEATURE_LIST_META,
    CONF_FEATURE_SWITCH_GROUPS,
    AREA_STATE_ACCENT,
    CONF_SLEEP_SWITCHES_ACT_ON,
    CONF_SLEEP_SWITCHES_ACTION,
    CONF_SLEEP_SWITCHES_STATES,
    CONF_TASK_SWITCHES_ACT_ON,
    CONF_TASK_SWITCHES_ACTION,
    CONF_TASK_SWITCHES_STATES,
    LIGHT_GROUP_ACT_ON_OPTIONS,
    SWITCH_GROUP_ACTION_OPTIONS,
    CONF_ID,
    CONF_NAME,
    CONF_PRESENCE_DEVICE_PLATFORMS,
    CONF_SECONDARY_STATES,
    ALL_PRESENCE_DEVICE_PLATFORMS,
    DEFAULT_PRESENCE_DEVICE_PLATFORMS,
    CONF_TYPE,
    DOMAIN,
    META_AREA_SCHEMA,
    REGULAR_AREA_SCHEMA,
)
from custom_components.adaptive_areas.helpers.aggregate_selection import (
    aggregate_selection_dto,
    new_unsupported_aggregate_classes,
)
from custom_components.adaptive_areas.helpers.climate_profile import (
    profile_save_error,
)
from custom_components.adaptive_areas.helpers.light_ownership_runtime import (
    light_group_save_problem,
    new_excluded_hit,
)
from custom_components.adaptive_areas.helpers.retained_data import (
    async_copy_generation,
)
from custom_components.adaptive_areas.helpers.sources import is_illuminance_state
from custom_components.adaptive_areas.migration import get_global_entries


def _entry_options(entry: ConfigEntry) -> dict[str, Any]:
    """Return the persisted effective config without exposing mutable entry data."""
    return {**entry.data, **entry.options}


async def async_wait_for_entry_reload(entry: ConfigEntry) -> None:
    """Wait for the reload that an options update of ``entry`` started.

    The update listener reloads the entry under its setup lock; the listener task starts
    before the next loop turn. ``hass.async_block_till_done()`` must not be used here: it
    also waits for every unrelated task of Home Assistant, for example an automation in a
    ``delay`` or ``wait_for_trigger``, so the panel would get no answer for as long as
    that runs.
    """
    await asyncio.sleep(0)
    async with entry.setup_lock:
        pass


def get_global_options(entry: ConfigEntry) -> dict[str, Any]:
    """Return a detached, empty-safe view of GlobalEntry options."""
    options = entry.options.get(CONF_GLOBAL_OPTIONS, {})
    return dict(options) if isinstance(options, Mapping) else {}


def update_global_options(
    hass: HomeAssistant, entry: ConfigEntry, updates: Mapping[str, Any]
) -> None:
    """Persist a partial global-options update without touching Area settings."""
    options = {**get_global_options(entry), **updates}
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_GLOBAL_OPTIONS: options}
    )


def _schema_for(config: Mapping[str, Any]) -> vol.Schema:
    """Select the existing ConfigFlow schema for the requested Area type."""
    return (
        META_AREA_SCHEMA
        if config.get(CONF_TYPE) == AREA_TYPE_META
        else REGULAR_AREA_SCHEMA
    )


def _available_features(config: Mapping[str, Any]) -> list[str]:
    """Mirror the ConfigFlow feature availability without runtime inference."""
    if config.get(CONF_TYPE) != AREA_TYPE_META:
        features = CONF_FEATURE_LIST
    elif str(config.get(CONF_ID, "")).lower() == "global":
        features = CONF_FEATURE_LIST_GLOBAL
    else:
        features = CONF_FEATURE_LIST_META
    return list(features)


# Choices of the panel's feature sections. Same sources as the Options Flow steps
# `feature_conf_<feature>`, so both offer the same values.
_FEATURE_FORM_CHOICES: dict[str, dict[str, Sequence[str]]] = {
    # The aggregate types are chosen in their own panel section (aggregate_selection).
    CONF_FEATURE_AGGREGATION: {},
    CONF_FEATURE_ROOM_USAGE: {},
    CONF_FEATURE_FAN_GROUPS: {
        CONF_FAN_GROUPS_REQUIRED_STATE: [AREA_STATE_OCCUPIED, AREA_STATE_EXTENDED],
        CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS: list(
            FAN_GROUPS_ALLOWED_TRACKED_DEVICE_CLASS
        ),
    },
    CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER: {
        CONF_NOTIFY_STATES: [AREA_STATE_OCCUPIED, AREA_STATE_EXTENDED, AREA_STATE_SLEEP]
    },
    CONF_FEATURE_PRESENCE_HOLD: {},
    CONF_FEATURE_BLE_TRACKERS: {},
    CONF_FEATURE_WASP_IN_A_BOX: {
        CONF_WASP_IN_A_BOX_WASP_DEVICE_CLASSES: sorted(
            WASP_IN_A_BOX_WASP_DEVICE_CLASSES
        )
    },
    CONF_FEATURE_HEALTH: {CONF_HEALTH_SENSOR_DEVICE_CLASSES: DISTRESS_SENSOR_CLASSES},
    CONF_FEATURE_SWITCH_GROUPS: {
        key: choices
        for states, act_on, action in (
            (
                CONF_SLEEP_SWITCHES_STATES,
                CONF_SLEEP_SWITCHES_ACT_ON,
                CONF_SLEEP_SWITCHES_ACTION,
            ),
            (
                CONF_TASK_SWITCHES_STATES,
                CONF_TASK_SWITCHES_ACT_ON,
                CONF_TASK_SWITCHES_ACTION,
            ),
        )
        for key, choices in (
            (
                states,
                [
                    AREA_STATE_OCCUPIED,
                    AREA_STATE_EXTENDED,
                    AREA_STATE_SLEEP,
                    AREA_STATE_ACCENT,
                ],
            ),
            (act_on, LIGHT_GROUP_ACT_ON_OPTIONS),
            (action, SWITCH_GROUP_ACTION_OPTIONS),
        )
    },
}


def _plain(value: Any) -> Any:
    """Return a JSON value; device class enums become their string value."""
    if isinstance(value, list | tuple | set):
        return [_plain(item) for item in value]
    if isinstance(value, str):
        return str(value)
    return value


def feature_form_options() -> dict[str, dict[str, dict[str, Any]]]:
    """Return schema defaults and choices of the panel's feature sections."""
    return {
        feature: {
            "defaults": {
                key: _plain(value)
                for key, value in CONFIGURABLE_FEATURES[feature]({}).items()
            },
            "choices": {key: _plain(items) for key, items in choices.items()},
        }
        for feature, choices in _FEATURE_FORM_CHOICES.items()
    }


def validate_area_options(
    current: Mapping[str, Any], updates: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Validate panel edits with the exact persisted Area schemas."""
    candidate = {**current, **updates}
    candidate[CONF_SECONDARY_STATES] = {
        **current.get(CONF_SECONDARY_STATES, {}),
        **updates.get(CONF_SECONDARY_STATES, {}),
    }
    if CONF_ENABLED_FEATURES in updates:
        candidate[CONF_ENABLED_FEATURES] = updates[CONF_ENABLED_FEATURES]
    try:
        return _schema_for(candidate)(candidate), {}
    except vol.MultipleInvalid as err:
        return None, {
            str(issue.path[0]) if issue.path else "base": issue.msg
            for issue in err.errors
        }


CLIMATE_ENTITY_REQUIRED = "climate_entity_required"


def stamp_climate_units(
    hass: HomeAssistant, validated_features: Mapping[str, Any] | None
) -> None:
    """Store the unit of profile temperatures that were saved without one."""
    climate = (validated_features or {}).get(CONF_FEATURE_CLIMATE_CONTROL) or {}
    for key in CLIMATE_CONTROL_PROFILE_KEYS:
        profile = climate.get(key)
        if (
            profile
            and "temperature_unit" not in profile
            and any(
                name in profile
                for name in ("temperature", "target_temp_low", "target_temp_high")
            )
        ):
            profile["temperature_unit"] = hass.config.units.temperature_unit


def climate_profile_errors(
    hass: HomeAssistant,
    previous_climate: Mapping[str, Any] | None,
    validated_features: Mapping[str, Any] | None,
) -> dict[str, str]:
    """Reject new or changed individual climate profiles the thermostat cannot take.

    Unchanged profiles are not checked again, also after the thermostat was exchanged:
    they stay stored and are shown as unsupported.
    """
    climate = (validated_features or {}).get(CONF_FEATURE_CLIMATE_CONTROL) or {}
    entity_id = climate.get(CONF_CLIMATE_CONTROL_ENTITY_ID)
    state = hass.states.get(entity_id) if entity_id else None
    errors: dict[str, str] = {}
    for key in CLIMATE_CONTROL_PROFILE_KEYS:
        profile = climate.get(key)
        if not profile or (previous_climate or {}).get(key) == profile:
            continue
        if code := profile_save_error(
            profile, state, hass.config.units.temperature_unit
        ):
            errors[f"climate:{key}"] = code
    return errors


def climate_configuration_error(
    previous_features: Mapping[str, Any] | None,
    validated_features: Mapping[str, Any] | None,
) -> dict[str, str]:
    """Reject an enabled Climate control without a thermostat, as the options flow does.

    The resulting (validated, merged) configuration is checked, with the options flow's own
    thermostat schema. A Climate configuration that is stored unchanged is not checked again,
    so an older incomplete configuration never blocks unrelated changes of the same Area; the
    Repair reports it. A thermostat that is temporarily unavailable is not an error here.
    """
    climate = (validated_features or {}).get(CONF_FEATURE_CLIMATE_CONTROL)
    if climate is None:
        return {}
    if (previous_features or {}).get(CONF_FEATURE_CLIMATE_CONTROL) == climate:
        return {}
    try:
        CLIMATE_CONTROL_FEATURE_SCHEMA_ENTITY_SELECT(
            {
                key: value
                for key, value in climate.items()
                if key == CONF_CLIMATE_CONTROL_ENTITY_ID and value
            }
        )
    except vol.Invalid:
        return {f"climate:{CONF_CLIMATE_CONTROL_ENTITY_ID}": CLIMATE_ENTITY_REQUIRED}
    return {}


def area_configuration(
    entry: ConfigEntry, config: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Build the editable DTO from persisted settings, never runtime state."""
    config = dict(config) if config is not None else _entry_options(entry)
    validated, errors = validate_area_options(config, {})
    return {
        "entry_id": entry.entry_id,
        "area_id": str(config[CONF_ID]),
        "name": config[CONF_NAME],
        "type": config[CONF_TYPE],
        "options": validated if validated is not None else config,
        "available_features": _available_features(config),
        "aggregate_selection": aggregate_selection_dto(
            validated if validated is not None else config
        ),
        "validation_errors": errors,
    }


def area_configurations(entry: ConfigEntry) -> list[dict[str, Any]]:
    """Return every logical Area configuration owned by an entry."""
    areas = entry.options.get(CONF_AREAS, entry.data.get(CONF_AREAS))
    if entry.data.get(CONF_GLOBAL_ENTRY) and not isinstance(areas, dict):
        # A GlobalEntry without Areas owns no logical Area yet.
        return []
    if isinstance(areas, dict):
        return sorted(
            [
                area_configuration(entry, config)
                for config in areas.values()
                if isinstance(config, Mapping)
            ],
            key=lambda item: item["area_id"],
        )
    return [area_configuration(entry)]


def available_areas(hass: HomeAssistant) -> list[dict[str, str]]:
    """List unused Home Assistant Areas available for regular Adaptive Areas."""
    configured: set[str] = set()
    for entry in hass.config_entries.async_entries(DOMAIN):
        areas = entry.options.get(CONF_AREAS, entry.data.get(CONF_AREAS))
        if isinstance(areas, dict):
            configured.update(str(area_id) for area_id in areas)
        elif entry.data.get(CONF_ID):
            configured.add(str(entry.data[CONF_ID]))
    return [
        {"id": area.id, "name": area.name}
        for area in sorted(
            async_get_area_registry(hass).async_list_areas(),
            key=lambda area: area.name.casefold(),
        )
        if area.id not in configured
    ]


def _excluded_group_member_error(
    hass: HomeAssistant,
    config: Mapping[str, Any],
    stored: Mapping[str, Any] | None = None,
) -> dict[str, str] | None:
    """Refuse a save that newly lets a group member switch a known excluded lamp."""
    hit = new_excluded_hit(hass, config, stored)
    if hit is None:
        return None
    member, lamps = hit
    return {
        CONF_ENABLED_FEATURES: (
            f"Group member {member} would switch excluded lights: {', '.join(lamps)}"
        )
    }


async def async_create_area(
    hass: HomeAssistant,
    area_id: str,
    updates: Mapping[str, Any],
    details: dict[str, dict[str, str]] | None = None,
) -> tuple[ConfigEntry | None, dict[str, str]]:
    """Create one regular Area in the unique GlobalEntry container."""
    entries = get_global_entries(hass)
    if len(entries) != 1:
        return None, {"base": "Exactly one GlobalEntry is required"}
    entry = entries[0]
    area = async_get_area_registry(hass).async_get_area(area_id)
    if area is None:
        return None, {"area_id": "Unknown Home Assistant area"}
    areas = dict(entry.options.get(CONF_AREAS, entry.data.get(CONF_AREAS, {})))
    if area_id in areas:
        existing = areas[area_id]
        if isinstance(existing, Mapping) and existing.get(CONF_TYPE) == AREA_TYPE_META:
            # Areas and floors share one key space in the stored configuration; an
            # Area cannot use the ID of a configured floor or Meta Area (RC.4 decision).
            return None, {
                "area_id": "A floor or Meta Area with this ID is already configured"
            }
        return None, {"area_id": "Area is already configured"}
    if updates.get(CONF_TYPE) == AREA_TYPE_META:
        return None, {CONF_TYPE: "Home Assistant areas cannot be Meta Areas"}

    defaults, errors = validate_area_options({CONF_TYPE: "interior"}, updates)
    if defaults is None:
        return None, errors
    if errors := climate_configuration_error({}, defaults.get(CONF_ENABLED_FEATURES)):
        return None, errors
    stamp_climate_units(hass, defaults.get(CONF_ENABLED_FEATURES))
    if errors := climate_profile_errors(hass, {}, defaults.get(CONF_ENABLED_FEATURES)):
        return None, errors
    # A new Area follows the same light rules as a saved one: no excluded lamp through a
    # group and no light entity that does not exist.
    if CONF_FEATURE_LIGHT_GROUPS in (updates.get(CONF_ENABLED_FEATURES) or {}):
        if group_errors := _excluded_group_member_error(hass, defaults):
            return None, group_errors
        problem = light_group_save_problem(
            hass,
            f"{entry.entry_id}/{area_id}",
            defaults[CONF_ENABLED_FEATURES].get(CONF_FEATURE_LIGHT_GROUPS) or {},
        )
        if problem is not None:
            key, error, placeholders = problem
            if details is not None:
                details[key] = placeholders
            return None, {key: error}
    data = {**defaults, CONF_ID: area_id, CONF_NAME: area.name}
    areas[area_id] = data
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_AREAS: areas,
            CONF_LIFECYCLES: with_added_area(entry.options, area_id),
        },
    )
    await async_wait_for_entry_reload(entry)
    return entry, {}


def _new_unsupported_presence_platforms(
    current: Mapping[str, Any], updates: Mapping[str, Any]
) -> list[str]:
    """Return unsupported presence domains that this save would newly add.

    A value already stored stays accepted, so unchanged entries keep saving.
    A value the user removed is not in the stored state anymore and is rejected
    when it is selected again.
    """
    if CONF_PRESENCE_DEVICE_PLATFORMS not in updates:
        return []
    requested = updates[CONF_PRESENCE_DEVICE_PLATFORMS]
    if not isinstance(requested, list):
        requested = [requested] if requested is not None else []
    stored = set(
        current.get(CONF_PRESENCE_DEVICE_PLATFORMS, DEFAULT_PRESENCE_DEVICE_PLATFORMS)
        or []
    )
    return sorted(
        str(domain)
        for domain in set(requested)
        if domain not in ALL_PRESENCE_DEVICE_PLATFORMS and domain not in stored
    )


ILLUMINANCE_SENSOR_EXPECTED = "expected_illuminance_sensor"
ILLUMINANCE_SENSOR_UNKNOWN = "unknown_illuminance_sensor"
ILLUMINANCE_SENSOR_MESSAGES = {
    ILLUMINANCE_SENSOR_EXPECTED: "Expected an illuminance sensor",
    ILLUMINANCE_SENSOR_UNKNOWN: "Unknown illuminance sensor",
}


def illuminance_sensor_error(
    hass: HomeAssistant, value: Any, stored: Any = ""
) -> str | None:
    """Return an error code for a new Area brightness sensor, or None when it is valid.

    Only a changed value is checked: a stored sensor that is temporarily unavailable keeps
    the other settings savable. Empty means: use the global light sensor (valid).
    """
    if not value or value == stored:
        return None
    if not isinstance(value, str) or not value.startswith("sensor."):
        return ILLUMINANCE_SENSOR_EXPECTED
    state = hass.states.get(value)
    if state is None:
        return ILLUMINANCE_SENSOR_UNKNOWN
    if not is_illuminance_state(state):
        return ILLUMINANCE_SENSOR_EXPECTED
    return None


def _with_retained_features(
    current: Mapping[str, Any], updates: Mapping[str, Any]
) -> dict[str, Any]:
    """Park the configuration of disabled features and restore it on re-enabling.

    The enabled features keep their runtime meaning: a parked feature is inactive. An
    empty Light configuration is explicit because all of its values are optional; other
    features enabled again without values get their parked settings back. A submitted
    non-empty configuration replaces the parked one. Nothing is deleted silently.
    """
    if CONF_ENABLED_FEATURES not in updates:
        return dict(updates)
    previous = current.get(CONF_ENABLED_FEATURES) or {}
    submitted = dict(updates[CONF_ENABLED_FEATURES] or {})
    retained = dict(current.get(CONF_RETAINED_FEATURES) or {})
    # Switch group fields that are not submitted keep their stored value; removing a
    # member or emptying a group is an explicit, submitted list.
    if CONF_FEATURE_SWITCH_GROUPS in submitted:
        stored_groups = previous.get(CONF_FEATURE_SWITCH_GROUPS) or retained.get(
            CONF_FEATURE_SWITCH_GROUPS
        )
        if stored_groups:
            submitted[CONF_FEATURE_SWITCH_GROUPS] = {
                **stored_groups,
                **(submitted[CONF_FEATURE_SWITCH_GROUPS] or {}),
            }
            retained.pop(CONF_FEATURE_SWITCH_GROUPS, None)
    for key, config in previous.items():
        if key not in submitted:
            retained[key] = config
    for key in list(submitted):
        if (
            submitted[key] in (None, {})
            and key in retained
            and key != CONF_FEATURE_LIGHT
        ):
            submitted[key] = retained.pop(key)
        else:
            retained.pop(key, None)
    return {
        **updates,
        CONF_ENABLED_FEATURES: submitted,
        CONF_RETAINED_FEATURES: retained,
    }


async def async_update_area(
    hass: HomeAssistant,
    area_id: str | ConfigEntry,
    updates: Mapping[str, Any],
    details: dict[str, dict[str, str]] | None = None,
) -> dict[str, str]:
    """Atomically update one logical Area and reload its container once.

    Errors map a field to an error key. For an unknown light entity, `details` (when given)
    receives the placeholders of the message (the light) for that field.
    """
    legacy_entry = area_id if isinstance(area_id, ConfigEntry) else None
    if legacy_entry is not None:
        entry = legacy_entry
        current = _entry_options(entry)
    else:
        entries = get_global_entries(hass)
        if len(entries) != 1:
            return {"base": "Exactly one GlobalEntry is required"}
        entry = entries[0]
        areas = dict(entry.options.get(CONF_AREAS, entry.data.get(CONF_AREAS, {})))
        stored_area = areas.get(area_id)
        if not isinstance(stored_area, Mapping):
            return {"area_id": "Adaptive Area not found"}
        current = dict(stored_area)
    if updates.get(CONF_TYPE, current[CONF_TYPE]) != current[CONF_TYPE] and (
        updates.get(CONF_TYPE, current[CONF_TYPE]) == AREA_TYPE_META
        or current[CONF_TYPE] == AREA_TYPE_META
    ):
        return {CONF_TYPE: "Area type cannot change to or from Meta"}
    unsupported = set(updates.get(CONF_ENABLED_FEATURES, {})) - set(
        _available_features(current)
    )
    if unsupported:
        return {CONF_ENABLED_FEATURES: "Unsupported feature selection"}
    # Aggregate types outside the catalog are no longer offered: a stored legacy type
    # may stay or be removed, but a save never adds one.
    if refused := new_unsupported_aggregate_classes(current, updates):
        return {
            CONF_ENABLED_FEATURES: "Unsupported aggregate sensor type: "
            + ", ".join(refused)
        }
    updates = _with_retained_features(current, updates)
    if CONF_AREA_ILLUMINANCE_SENSOR in updates:
        code = illuminance_sensor_error(
            hass,
            updates[CONF_AREA_ILLUMINANCE_SENSOR],
            current.get(CONF_AREA_ILLUMINANCE_SENSOR, ""),
        )
        if code is not None:
            return {CONF_AREA_ILLUMINANCE_SENSOR: ILLUMINANCE_SENSOR_MESSAGES[code]}
    if new_domains := _new_unsupported_presence_platforms(current, updates):
        return {
            CONF_PRESENCE_DEVICE_PLATFORMS: "Unsupported presence domain: "
            + ", ".join(new_domains)
        }
    validated, errors = validate_area_options(current, updates)
    if validated is None:
        return errors
    # Compare with the stored configuration in its validated form: an unchanged feature then
    # compares equal although the schema fills defaults.
    stored, _stored_errors = validate_area_options(current, {})
    stored = stored if stored is not None else current
    if errors := climate_configuration_error(
        stored.get(CONF_ENABLED_FEATURES),
        validated.get(CONF_ENABLED_FEATURES),
    ):
        return errors
    stamp_climate_units(hass, validated.get(CONF_ENABLED_FEATURES))
    previous_climate = (stored.get(CONF_ENABLED_FEATURES) or {}).get(
        CONF_FEATURE_CLIMATE_CONTROL
    ) or (current.get(CONF_RETAINED_FEATURES) or {}).get(CONF_FEATURE_CLIMATE_CONTROL)
    if errors := climate_profile_errors(
        hass, previous_climate, validated.get(CONF_ENABLED_FEATURES)
    ):
        return errors
    # Identity belongs to the container key and is deliberately not panel-editable.
    validated.pop(CONF_ID, None)
    validated.pop(CONF_NAME, None)
    # Only what this save changes is judged: a newly added light entity that does not exist,
    # or a group member that newly switches an excluded lamp. Shared lamps are allowed. The
    # panel sends the whole feature map on every save. Refused saves leave the stored config
    # untouched.
    submitted = updates.get(CONF_ENABLED_FEATURES) or {}
    if CONF_FEATURE_LIGHT_GROUPS in submitted or CONF_EXCLUDE_ENTITIES in updates:
        if group_errors := _excluded_group_member_error(hass, validated, stored):
            return group_errors
    if CONF_FEATURE_LIGHT_GROUPS in submitted:
        own_groups = (
            validated.get(CONF_ENABLED_FEATURES, {}).get(CONF_FEATURE_LIGHT_GROUPS)
            or {}
        )
        own_area_id = current.get(CONF_ID) or (
            area_id if isinstance(area_id, str) else entry.unique_id
        )
        problem = light_group_save_problem(
            hass, f"{entry.entry_id}/{own_area_id}", own_groups
        )
    else:
        problem = None
    if problem is not None:
        key, error, placeholders = problem
        if details is not None:
            details[key] = placeholders
        return {key: error}
    was_loaded = entry.state is ConfigEntryState.LOADED
    if legacy_entry is not None:
        hass.config_entries.async_update_entry(entry, options=validated)
    else:
        areas[area_id] = {
            **validated,
            CONF_ID: area_id,
            CONF_NAME: current[CONF_NAME],
        }
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_AREAS: areas}
        )
    await async_wait_for_entry_reload(entry)
    if was_loaded and entry.state is not ConfigEntryState.LOADED:
        # The options are stored, but the runtime did not come back: never report that
        # as a completed save.
        return {"base": f"GlobalEntry reload failed ({entry.state.value})"}
    return {}


_TYPE_META_IDS = tuple(
    str(meta_type) for meta_type in MetaAreaType if meta_type != MetaAreaType.FLOOR
)


def _stored_areas(hass: HomeAssistant) -> dict[str, Mapping[str, Any]]:
    """Return every configured logical Area, GlobalEntry and legacy entries alike."""
    stored: dict[str, Mapping[str, Any]] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        areas = entry.options.get(CONF_AREAS, entry.data.get(CONF_AREAS))
        if isinstance(areas, dict):
            stored.update(
                (str(area_id), config)
                for area_id, config in areas.items()
                if isinstance(config, Mapping)
            )
        elif entry.data.get(CONF_ID):
            stored[str(entry.data[CONF_ID])] = {**entry.data, **entry.options}
    return stored


def meta_area_members(hass: HomeAssistant, meta_id: str) -> list[dict[str, str]]:
    """Return the configured regular Areas that a Meta Area aggregates.

    The rule of `AdaptiveMetaArea.get_child_areas`, applied to the stored
    configuration: a floor takes the Areas assigned to it in Home Assistant,
    `interior` and `exterior` take the Areas of that type, `global` takes all.
    """
    area_registry = async_get_area_registry(hass)
    members: list[dict[str, str]] = []
    for area_id, config in _stored_areas(hass).items():
        if config.get(CONF_TYPE) == AREA_TYPE_META:
            continue
        area = area_registry.async_get_area(area_id)
        if area is None:
            continue
        if meta_id in _TYPE_META_IDS:
            if meta_id != MetaAreaType.GLOBAL and config.get(CONF_TYPE) != meta_id:
                continue
        elif area.floor_id != meta_id:
            continue
        members.append({"id": area.id, "name": area.name})
    return sorted(members, key=lambda member: member["id"])


def meta_area_name(hass: HomeAssistant, meta_id: str) -> str | None:
    """Return the current name of a Meta Area; None if its floor is gone."""
    if meta_id in _TYPE_META_IDS:
        return meta_id.capitalize()
    floor = async_get_floor_registry(hass).async_get_floor(meta_id)
    return floor.name if floor else None


def available_meta_areas(hass: HomeAssistant) -> list[dict[str, Any]]:
    """List the Meta Areas that can be created: unused ID and at least one member."""
    if len(get_global_entries(hass)) != 1:
        return []
    configured = _stored_areas(hass)
    area_registry = async_get_area_registry(hass)
    candidates = [(meta_id, meta_id) for meta_id in _TYPE_META_IDS]
    candidates += [
        (floor.floor_id, "floor")
        for floor in sorted(
            async_get_floor_registry(hass).async_list_floors(),
            key=lambda floor: floor.name.casefold(),
        )
        if floor.floor_id not in _TYPE_META_IDS
    ]
    available: list[dict[str, Any]] = []
    for meta_id, kind in candidates:
        # Areas, floors and Meta types share one key space in the stored options.
        if meta_id in configured or area_registry.async_get_area(meta_id):
            continue
        if members := meta_area_members(hass, meta_id):
            available.append(
                {
                    "id": meta_id,
                    "name": meta_area_name(hass, meta_id),
                    "kind": kind,
                    "members": members,
                }
            )
    return available


async def async_create_meta_area(
    hass: HomeAssistant, meta_id: str
) -> tuple[ConfigEntry | None, dict[str, str]]:
    """Create one Meta Area in the GlobalEntry, with every feature disabled.

    No options are taken: a new Meta Area cannot switch anything. It is configured
    afterwards like every Area. Members are derived and never stored.
    """
    entries = get_global_entries(hass)
    if len(entries) != 1:
        return None, {"base": "Exactly one GlobalEntry is required"}
    entry = entries[0]
    candidate = next(
        (item for item in available_meta_areas(hass) if item["id"] == meta_id), None
    )
    if candidate is None:
        return None, {
            "area_id": "Meta Area is unknown, already configured or has no members"
        }
    defaults, errors = validate_area_options({CONF_TYPE: AREA_TYPE_META}, {})
    if defaults is None:
        return None, errors
    areas = dict(entry.options.get(CONF_AREAS, entry.data.get(CONF_AREAS, {})))
    areas[meta_id] = {**defaults, CONF_ID: meta_id, CONF_NAME: candidate["name"]}
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_AREAS: areas,
            CONF_LIFECYCLES: with_added_area(entry.options, meta_id),
        },
    )
    await async_wait_for_entry_reload(entry)
    return entry, {}


async def async_delete_area(hass: HomeAssistant, area_id: str) -> dict[str, str]:
    """Remove one logical Area while retaining the GlobalEntry.

    The update reloads the GlobalEntry once. Its setup removes the device and the
    generated entities of every Area that is no longer configured, identified by the
    stable Area ID (see `_remove_orphaned_area_devices`). Other Areas, physical devices
    and foreign entities are untouched. A failed unload or setup is reported, never
    treated as a completed deletion.
    """
    entries = get_global_entries(hass)
    if len(entries) != 1:
        return {"base": "Exactly one GlobalEntry is required"}
    entry = entries[0]
    areas = dict(entry.options.get(CONF_AREAS, entry.data.get(CONF_AREAS, {})))
    if area_id not in areas:
        return {"area_id": "Adaptive Area not found"}
    was_loaded = entry.state is ConfigEntryState.LOADED
    areas.pop(area_id)
    record = dict(lifecycle_of(entry.options, area_id))
    hass.config_entries.async_update_entry(
        entry,
        options={
            **entry.options,
            CONF_AREAS: areas,
            CONF_LIFECYCLES: without_area(entry.options, area_id),
            CONF_RETAINED_GENERATIONS: with_retained_generation(entry.options, area_id),
        },
    )
    await async_wait_for_entry_reload(entry)
    if was_loaded and entry.state is not ConfigEntryState.LOADED:
        return {"base": f"GlobalEntry reload failed ({entry.state.value})"}
    # The trackers are unloaded and have written their data. A failed copy is logged
    # and changes nothing: the originals are kept either way.
    await async_copy_generation(hass, area_id, record)
    return {}
