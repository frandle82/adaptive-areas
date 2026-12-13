"""WebSocket commands for the Adaptive Areas dashboard."""

from collections.abc import Callable
import logging
from typing import Any

import voluptuous as vol

from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.components import websocket_api
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.components.climate.const import ClimateEntityFeature
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.loader import async_get_integration

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.dashboard import (
    _areas,
    _area_sources,
    _controls,
    _generated_states,
    build_area_detail,
    build_decision_trace,
    build_climate_runtime_status,
    build_light_runtime_status,
    build_area_summary,
    build_diagnostics,
    build_overview,
    light_group_controls,
    switch_group_controls,
)
from custom_components.adaptive_areas.aggregate_sources import aggregate_source_counts
from custom_components.adaptive_areas.helpers.aggregate_selection import (
    aggregate_selection_dto,
)
from custom_components.adaptive_areas.area_config import (
    area_configuration,
    area_configurations,
    async_create_area,
    async_create_meta_area,
    async_delete_area,
    async_update_area,
    async_wait_for_entry_reload,
    available_areas,
    available_meta_areas,
    feature_form_options,
    get_global_options,
    meta_area_members,
    meta_area_name,
    update_global_options,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from custom_components.adaptive_areas.helpers.entity_identity import (
    resolve_generated_entity_id,
)
from custom_components.adaptive_areas.helpers.sources import is_illuminance_state
from custom_components.adaptive_areas.const import (
    AREA_TYPE_META,
    AdaptiveAreasFeatureInfoSwitchGroups,
    AdaptiveAreasFeatures,
    CONF_GLOBAL_ENTITIES,
    CONF_GLOBAL_ENTITIES_ENABLED,
    CONF_GLOBAL_LIGHT_SENSOR,
    CONF_META_LIGHT_HIERARCHY,
    CONF_WEATHER_ENTITY,
    DOMAIN,
    SIGNAL_AREAS_CHANGED,
)
from custom_components.adaptive_areas.dashboard_texts import load_dashboard_texts
from custom_components.adaptive_areas.global_entry import get_global_entries
from custom_components.adaptive_areas.helpers.light_hierarchy import (
    meta_light_hierarchy_enabled,
)
from custom_components.adaptive_areas.helpers.global_entities import (
    global_entities_overview,
    read_global_entity_settings,
    validate_global_entity_options,
)

_LOGGER = logging.getLogger(__name__)


def _validate_global_options(
    hass: HomeAssistant, updates: dict[str, Any]
) -> dict[str, str]:
    """Validate only global-option fields explicitly supplied by the client."""
    errors = {}
    weather = updates.get(CONF_WEATHER_ENTITY)
    if CONF_WEATHER_ENTITY in updates and weather is not None:
        if not isinstance(weather, str) or not weather.startswith("weather."):
            errors[CONF_WEATHER_ENTITY] = "Expected an existing weather entity"
        elif hass.states.get(weather) is None:
            errors[CONF_WEATHER_ENTITY] = "Unknown weather entity"
    errors.update(validate_global_entity_options(updates))
    if CONF_META_LIGHT_HIERARCHY in updates and not isinstance(
        updates[CONF_META_LIGHT_HIERARCHY], bool
    ):
        errors[CONF_META_LIGHT_HIERARCHY] = "Expected true or false"
    light_sensor = updates.get(CONF_GLOBAL_LIGHT_SENSOR)
    if CONF_GLOBAL_LIGHT_SENSOR in updates and light_sensor is not None:
        state = hass.states.get(light_sensor) if isinstance(light_sensor, str) else None
        if not isinstance(light_sensor, str) or not light_sensor.startswith("sensor."):
            errors[CONF_GLOBAL_LIGHT_SENSOR] = "Expected an illuminance sensor"
        elif state is None:
            errors[CONF_GLOBAL_LIGHT_SENSOR] = "Unknown illuminance sensor"
        elif not is_illuminance_state(state):
            errors[CONF_GLOBAL_LIGHT_SENSOR] = "Expected an illuminance sensor"
    return errors


def _global_options_view(options: dict[str, Any]) -> dict[str, Any]:
    """Return the global options the panel edits, with the entity setting resolved."""
    settings = read_global_entity_settings(options)
    return {
        CONF_WEATHER_ENTITY: options.get(CONF_WEATHER_ENTITY),
        CONF_GLOBAL_LIGHT_SENSOR: options.get(CONF_GLOBAL_LIGHT_SENSOR),
        CONF_GLOBAL_ENTITIES_ENABLED: settings.enabled,
        CONF_GLOBAL_ENTITIES: settings.effective_selection(),
        CONF_META_LIGHT_HIERARCHY: meta_light_hierarchy_enabled(options),
    }


def _is_admin(connection: ActiveConnection) -> bool:
    """Fail closed: only an explicit administrator receives entity-level detail."""
    return bool(getattr(getattr(connection, "user", None), "is_admin", False))


def _entity_reader(connection: ActiveConnection) -> Callable[[str], bool]:
    """Return the native read check of the user (the same one HA applies to states)."""
    if _is_admin(connection):
        return lambda _entity_id: True
    permissions = getattr(getattr(connection, "user", None), "permissions", None)
    if permissions is None:
        return lambda _entity_id: False

    def can_read(entity_id: str) -> bool:
        try:
            return bool(permissions.check_entity(entity_id, POLICY_READ))
        except Exception:  # noqa: BLE001 - fail closed on an unexpected policy
            return False

    return can_read


def _get_area(hass: HomeAssistant, area_id: str) -> AdaptiveArea:
    for area in _areas(hass):
        if str(area.id) == area_id:
            return area
    raise HomeAssistantError("Adaptive Area not found")


def _get_entry(hass: HomeAssistant, entry_id: str) -> ConfigEntry[Any]:
    """Return an Adaptive Areas ConfigEntry or reject foreign IDs."""
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise HomeAssistantError("Adaptive Area config entry not found")
    return entry


@websocket_command({vol.Required("type"): "adaptive_areas/get_overview"})
@async_response
async def websocket_get_overview(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the compact dashboard overview; entity detail only for administrators."""
    connection.send_result(
        msg["id"],
        build_overview(
            hass,
            include_entities=_is_admin(connection),
            can_read=_entity_reader(connection),
        ),
    )


@websocket_command(
    {vol.Required("type"): "adaptive_areas/get_area", vol.Required("area_id"): str}
)
@async_response
async def websocket_get_area(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return one detailed read-only area snapshot."""
    connection.send_result(
        msg["id"],
        build_area_detail(
            hass,
            _get_area(hass, msg["area_id"]),
            include_entities=_is_admin(connection),
        ),
    )


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/get_decision_trace",
        vol.Required("area_id"): str,
        vol.Optional("limit", default=20): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=20)
        ),
    }
)
@async_response
async def websocket_get_decision_trace(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the in-memory decision trace of one area (administrators only)."""
    connection.send_result(
        msg["id"],
        build_decision_trace(_get_area(hass, msg["area_id"]), msg["limit"]),
    )


@require_admin
@websocket_command({vol.Required("type"): "adaptive_areas/get_diagnostics"})
@async_response
async def websocket_get_diagnostics(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return compact dashboard diagnostics."""
    integration = await async_get_integration(hass, "adaptive_areas")
    connection.send_result(msg["id"], build_diagnostics(hass, integration.version))


def switch_group_control_states(hass: HomeAssistant) -> dict[str, str]:
    """Return {area_id: "on" | "off"} of the Switch group control of loaded Areas.

    Areas without the feature, without a registered control or with an unavailable or
    unknown control are missing; the panel then shows no notice.
    """
    states: dict[str, str] = {}
    for area in iter_runtime_areas(hass):
        if area.is_meta() or not area.has_feature(AdaptiveAreasFeatures.SWITCH_GROUPS):
            continue
        entity_id = resolve_generated_entity_id(
            hass,
            AdaptiveAreasFeatureInfoSwitchGroups,
            SWITCH_DOMAIN,
            area.slug,
            "switch_group_control",
        )
        state = hass.states.get(entity_id) if entity_id else None
        if state is not None and state.state in (STATE_ON, STATE_OFF):
            states[str(area.id)] = state.state
    return states


@require_admin
@websocket_command({vol.Required("type"): "adaptive_areas/get_area_configuration"})
@async_response
async def websocket_get_area_configuration(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return persisted Area configurations and unused HA Areas for admin editing."""
    configurations = sorted(
        (
            configuration
            for entry in hass.config_entries.async_entries(DOMAIN)
            for configuration in area_configurations(entry)
        ),
        key=lambda configuration: configuration["area_id"],
    )
    for configuration in configurations:
        if configuration["type"] == AREA_TYPE_META:
            # Derived, never stored: members and the current floor name.
            meta_id = configuration["area_id"]
            configuration["members"] = meta_area_members(hass, meta_id)
            configuration["name"] = (
                meta_area_name(hass, meta_id) or configuration["name"]
            )
    connection.send_result(
        msg["id"],
        {
            "areas": configurations,
            "available_areas": available_areas(hass),
            "available_meta_areas": available_meta_areas(hass),
            "feature_options": feature_form_options(),
            # Feature bits of Home Assistant, so the panel never hard-codes them.
            "climate_feature_flags": {
                str(feature.name).lower(): int(feature)
                for feature in ClimateEntityFeature
            },
            # Catalog and rules for an Area that does not exist yet.
            "aggregate_selection": aggregate_selection_dto({}),
            # Suitable sources per loaded Area and device class (runtime, read-only).
            "aggregate_sources": aggregate_source_counts(hass),
            # State of the "Switch group control" switch per loaded Area (runtime, read-only).
            "switch_group_control": switch_group_control_states(hass),
        },
    )


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/get_light_runtime_status",
        vol.Required("area_id"): str,
    }
)
@async_response
async def websocket_get_light_runtime_status(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the current, non-mutating Light runtime snapshot for one Area."""
    connection.send_result(
        msg["id"], build_light_runtime_status(hass, _get_area(hass, msg["area_id"]))
    )


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/get_climate_runtime_status",
        vol.Required("area_id"): str,
    }
)
@async_response
async def websocket_get_climate_runtime_status(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the current, non-mutating Climate runtime snapshot for one Area."""
    connection.send_result(
        msg["id"], build_climate_runtime_status(hass, _get_area(hass, msg["area_id"]))
    )


def _climate_controller(hass: HomeAssistant, area_id: str) -> Any:
    """Return the loaded Climate control of an Area; the client names no entity."""
    area = next((item for item in _areas(hass) if str(item.id) == area_id), None)
    if area is None:
        raise _switch_refused("climate_area_not_found")
    controller = getattr(area, "climate_control_switch", None)
    if controller is None:
        raise _switch_refused("climate_control_not_available")
    return controller


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/apply_climate_profile",
        vol.Required("area_id"): str,
        vol.Required("profile"): str,
    }
)
@async_response
async def websocket_apply_climate_profile(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Apply one configured climate profile by hand (administrators only).

    The client names an Area and the Area state of the profile. The native climate
    actions are called with the user's Context and the profile is held as manual
    override. The result says what was sent, not what the thermostat reports.
    """
    controller = _climate_controller(hass, msg["area_id"])
    result = await controller.async_apply_manual_profile(
        msg["profile"], connection.context(msg)
    )
    connection.send_result(msg["id"], result)


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/end_climate_override",
        vol.Required("area_id"): str,
    }
)
@async_response
async def websocket_end_climate_override(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """End the manual climate override of an Area (administrators only)."""
    controller = _climate_controller(hass, msg["area_id"])
    ended = await controller.async_end_manual_override()
    connection.send_result(msg["id"], {"ended": ended})


def _switch_refused(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/switch_light_group",
        vol.Required("area_id"): str,
        vol.Required("category"): str,
        vol.Required("on"): bool,
    }
)
@async_response
async def websocket_switch_light_group(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Switch one light group of an Area by hand (administrators only).

    The client names an Area and a group category, never an entity. The native light
    action is called with the user's Context, so the group handles it like the same
    action from anywhere else in Home Assistant: it is a manual intervention. The result
    only says that the action was carried out, not what the lamps report.
    """
    area = next((item for item in _areas(hass) if str(item.id) == msg["area_id"]), None)
    if area is None:
        raise _switch_refused("light_group_area_not_found")
    group = next(
        (
            item
            for item in light_group_controls(hass, area)
            if item["category"] == msg["category"]
        ),
        None,
    )
    if group is None:
        raise _switch_refused("light_group_not_found")
    entity_id = group["entity_id"]
    state = hass.states.get(entity_id)
    if state is None or state.state == STATE_UNAVAILABLE:
        raise _switch_refused("light_group_unavailable")
    if group["blocked"]:
        raise _switch_refused("light_group_members_unknown")
    try:
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON if msg["on"] else SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
            context=connection.context(msg),
        )
    except Exception as err:
        _LOGGER.warning("Switching light group %s failed: %s", entity_id, err)
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="light_group_command_failed"
        ) from err
    connection.send_result(msg["id"], {"sent": True})


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/switch_switch_group",
        vol.Required("area_id"): str,
        vol.Required("category"): str,
        vol.Required("on"): bool,
    }
)
@async_response
async def websocket_switch_switch_group(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Switch one switch group of an Area by hand (administrators only).

    The client names an Area and a group category, never an entity. The native switch
    action is called with the user's Context, which the group treats as a manual
    choice. The result only says that the action was carried out, not what the
    switches report.
    """
    area = next((item for item in _areas(hass) if str(item.id) == msg["area_id"]), None)
    if area is None:
        raise _switch_refused("switch_group_area_not_found")
    group = next(
        (
            item
            for item in switch_group_controls(hass, area)
            if item["category"] == msg["category"]
        ),
        None,
    )
    if group is None:
        raise _switch_refused("switch_group_not_found")
    entity_id = group["entity_id"]
    state = hass.states.get(entity_id)
    if state is None or state.state == STATE_UNAVAILABLE:
        raise _switch_refused("switch_group_unavailable")
    if group["blocked"]:
        raise _switch_refused("switch_group_members_unknown")
    try:
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON if msg["on"] else SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
            context=connection.context(msg),
        )
    except Exception as err:
        _LOGGER.warning("Switching switch group %s failed: %s", entity_id, err)
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="switch_group_command_failed"
        ) from err
    connection.send_result(msg["id"], {"sent": True})


@require_admin
@websocket_command({vol.Required("type"): "adaptive_areas/get_global_configuration"})
@async_response
async def websocket_get_global_configuration(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return global options without mutating or reloading the container."""
    entries = get_global_entries(hass)
    if len(entries) != 1:
        connection.send_result(
            msg["id"],
            {"ok": False, "errors": {"base": "Exactly one GlobalEntry is required"}},
        )
        return
    options = get_global_options(entries[0])
    connection.send_result(
        msg["id"],
        {
            "ok": True,
            "errors": {},
            "options": _global_options_view(options),
            "global_entities": global_entities_overview(hass, entries[0]),
        },
    )


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/update_global_configuration",
        vol.Required("options"): dict,
    }
)
@async_response
async def websocket_update_global_configuration(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Persist partial global options and reload only for a real mutation."""
    updates = msg["options"]
    allowed = {
        CONF_WEATHER_ENTITY,
        CONF_GLOBAL_LIGHT_SENSOR,
        CONF_GLOBAL_ENTITIES_ENABLED,
        CONF_GLOBAL_ENTITIES,
        CONF_META_LIGHT_HIERARCHY,
    }
    if not updates or set(updates) - allowed:
        connection.send_result(
            msg["id"], {"ok": False, "errors": {"base": "Unsupported global option"}}
        )
        return
    entries = get_global_entries(hass)
    if len(entries) != 1:
        connection.send_result(
            msg["id"],
            {"ok": False, "errors": {"base": "Exactly one GlobalEntry is required"}},
        )
        return
    entry = entries[0]
    current = get_global_options(entry)
    # The panel works with the effective entity setting (a missing value means the
    # former default), so a value equal to it is no change and writes nothing.
    effective = _global_options_view(current)
    # Only new or changed values are validated; unchanged stored entities are kept
    # even when they are currently unavailable. Explicit None still clears a field.
    changed = {
        key: value
        for key, value in updates.items()
        if current.get(key) != value
        and (
            key
            not in (
                CONF_GLOBAL_ENTITIES_ENABLED,
                CONF_GLOBAL_ENTITIES,
                CONF_META_LIGHT_HIERARCHY,
            )
            or effective.get(key) != value
        )
    }
    if errors := _validate_global_options(hass, changed):
        connection.send_result(msg["id"], {"ok": False, "errors": errors})
        return
    if not changed:
        connection.send_result(
            msg["id"],
            {
                "ok": True,
                "errors": {},
                "options": effective,
                "global_entities": global_entities_overview(hass, entry),
            },
        )
        return
    update_global_options(hass, entry, changed)
    await async_wait_for_entry_reload(entry)
    connection.send_result(
        msg["id"],
        {
            "ok": True,
            "errors": {},
            "options": _global_options_view(get_global_options(entry)),
            "global_entities": global_entities_overview(hass, entry),
        },
    )


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/create_area",
        vol.Required("area_id"): str,
        vol.Optional("options", default={}): dict,
    }
)
@async_response
async def websocket_create_area(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Create a ConfigEntry-backed regular Area after schema validation."""
    details: dict[str, dict[str, str]] = {}
    entry, errors = await async_create_area(
        hass, msg["area_id"], msg["options"], details
    )
    connection.send_result(
        msg["id"],
        {
            "ok": entry is not None,
            "errors": errors,
            "details": details,
            "area": (
                area_configuration(entry, entry.options["areas"][msg["area_id"]])
                if entry
                else None
            ),
        },
    )


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/create_meta_area",
        vol.Required("area_id"): str,
    }
)
@async_response
async def websocket_create_meta_area(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Create a Meta Area in the GlobalEntry."""
    entry, errors = await async_create_meta_area(hass, msg["area_id"])
    connection.send_result(msg["id"], {"ok": entry is not None, "errors": errors})


@require_admin
@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/update_area",
        vol.Required("area_id"): str,
        vol.Required("options"): dict,
    }
)
@async_response
async def websocket_update_area(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Persist a complete logical Area snapshot and reload the container once."""
    details: dict[str, dict[str, str]] = {}
    errors = await async_update_area(hass, msg["area_id"], msg["options"], details)
    connection.send_result(
        msg["id"], {"ok": not errors, "errors": errors, "details": details}
    )


@require_admin
@websocket_command(
    {vol.Required("type"): "adaptive_areas/delete_area", vol.Required("area_id"): str}
)
@async_response
async def websocket_delete_area(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Delete one logical Area without deleting the GlobalEntry."""
    errors = await async_delete_area(hass, msg["area_id"])
    connection.send_result(msg["id"], {"ok": not errors, "errors": errors})


@websocket_command({vol.Required("type"): "adaptive_areas/subscribe_updates"})
@async_response
async def websocket_subscribe_updates(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send changed area summaries for tracked runtime entities only.

    The entity index is rebuilt whenever the set of loaded Areas changes, and the
    client receives a data-free ``areas_changed`` event so it can reload the
    overview. An entity shared by several Areas (for example a child and its Meta
    Area) updates every one of them.

    The role is read for every event: Home Assistant updates ``connection.user``
    in place when a user's groups change and keeps the connection open, so a
    role captured at subscription time could go stale.
    """
    last_summaries: dict[str, dict[str, Any]] = {}
    entity_to_areas: dict[str, list[AdaptiveArea]] = {}
    remove_state_listener: Callable[[], None] = lambda: None

    def _index() -> dict[str, list[AdaptiveArea]]:
        index: dict[str, list[AdaptiveArea]] = {}
        for area in _areas(hass):
            for entity_id in {
                *_area_sources(area),
                *(state["entity_id"] for state in _generated_states(hass, area)),
                *area.get_presence_sensors(),
                *(
                    control["entity_id"]
                    for group in _controls(hass, area)
                    for control in group["controls"]
                ),
            }:
                index.setdefault(entity_id, []).append(area)
        return index

    @callback
    def _state_changed(event: Event[Any]) -> None:
        for area in entity_to_areas.get(event.data["entity_id"], ()):
            summary = build_area_summary(
                hass, area, _is_admin(connection), _entity_reader(connection)
            )
            if last_summaries.get(summary["id"]) == summary:
                continue
            last_summaries[summary["id"]] = summary
            connection.send_event(msg["id"], {"area": summary})

    @callback
    def _track() -> None:
        nonlocal entity_to_areas, remove_state_listener
        remove_state_listener()
        entity_to_areas = _index()
        remove_state_listener = (
            async_track_state_change_event(hass, list(entity_to_areas), _state_changed)
            if entity_to_areas
            else (lambda: None)
        )

    @callback
    def _areas_changed() -> None:
        _track()
        last_summaries.clear()
        connection.send_event(msg["id"], {"areas_changed": True})

    _track()
    remove_signal = async_dispatcher_connect(hass, SIGNAL_AREAS_CHANGED, _areas_changed)

    @callback
    def _unsubscribe() -> None:
        remove_signal()
        remove_state_listener()

    connection.subscriptions[msg["id"]] = _unsubscribe
    connection.send_result(msg["id"])


@websocket_command(
    {
        vol.Required("type"): "adaptive_areas/get_dashboard_texts",
        vol.Required("language"): str,
    }
)
@async_response
async def websocket_get_dashboard_texts(
    hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the dashboard texts for the panel; available to every signed-in user."""
    try:
        resources = await hass.async_add_executor_job(
            load_dashboard_texts, msg["language"]
        )
    except OSError, ValueError, TypeError:
        connection.send_error(
            msg["id"],
            "dashboard_texts_unavailable",
            "Dashboard texts could not be loaded.",
        )
        return
    connection.send_result(msg["id"], {"resources": resources})


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register the command set once for all config entries."""
    key = "adaptive_areas_dashboard_websocket_registered"
    if hass.data.get(key):
        return
    for command in (
        websocket_get_overview,
        websocket_get_area,
        websocket_get_decision_trace,
        websocket_get_diagnostics,
        websocket_get_area_configuration,
        websocket_get_light_runtime_status,
        websocket_get_climate_runtime_status,
        websocket_switch_light_group,
        websocket_switch_switch_group,
        websocket_apply_climate_profile,
        websocket_end_climate_override,
        websocket_get_global_configuration,
        websocket_update_global_configuration,
        websocket_create_area,
        websocket_create_meta_area,
        websocket_update_area,
        websocket_delete_area,
        websocket_subscribe_updates,
        websocket_get_dashboard_texts,
    ):
        websocket_api.async_register_command(hass, command)
    hass.data[key] = True
