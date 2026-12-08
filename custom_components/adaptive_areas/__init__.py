"""Adaptive Areas component for Home Assistant."""

from collections.abc import Callable, Mapping
from datetime import datetime
import inspect
import logging
from functools import partial
from time import monotonic
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_NAME
from homeassistant.core import Event, HomeAssistant, callback
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.helpers.restore_state import async_get as async_get_restore_state
from homeassistant.helpers.device_registry import (
    EVENT_DEVICE_REGISTRY_UPDATED,
    EventDeviceRegistryUpdatedData,
    async_entries_for_config_entry,
    async_get as async_get_device_registry,
)
from homeassistant.helpers.area_registry import EVENT_AREA_REGISTRY_UPDATED
from homeassistant.helpers.entity_registry import (
    EVENT_ENTITY_REGISTRY_UPDATED,
    EventEntityRegistryUpdatedData,
    async_entries_for_device,
    async_get as async_get_entity_registry,
)
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.floor_registry import EVENT_FLOOR_REGISTRY_UPDATED

from custom_components.adaptive_areas.base.adaptive import (
    AdaptiveArea,
    AdaptiveMetaArea,
)
from custom_components.adaptive_areas.const import (
    CONF_FRESH_START,
    AREA_TYPE_META,
    AREA_TYPE_INTERIOR,
    CONF_AREA_HUMIDITY_SENSOR,
    CONF_AREAS,
    CONF_AREA_TEMPERATURE_SENSOR,
    CONF_ENABLED_FEATURES,
    CONF_ENVIRONMENT_CIRCULATION_FANS,
    CONF_ENVIRONMENT_DISABLED_FANS,
    CONF_ENVIRONMENT_HUMIDITY_DURATION,
    CONF_ENVIRONMENT_OUTDOOR_HUMIDITY,
    CONF_ENVIRONMENT_OUTDOOR_TEMPERATURE,
    CONF_ENVIRONMENT_PASSIVE_COOLING_DELTA,
    CONF_ENVIRONMENT_SURFACE_TEMPERATURE,
    CONF_ENVIRONMENT_VENTILATION_FANS,
    CONF_ENVIRONMENT_WINDOWS,
    CONF_FEATURE_ENVIRONMENT,
    CONF_FEATURE_ROOM_USAGE,
    CONF_GLOBAL_ENTRY,
    CONF_GLOBAL_OPTIONS,
    CONF_ID,
    CONF_MIGRATION,
    CONF_INCLUDE_ENTITIES,
    CONF_EXCLUDE_ENTITIES,
    CONF_ROOM_CATEGORY,
    CONF_PRESENCE_MINUTES_TO_DUE,
    CONF_PRESENCE_SECONDS_TO_DUE,
    CONF_TRACK_ROOM_USAGE,
    CONF_TYPE,
    DEFAULT_ROOM_CATEGORY,
    DEFAULT_PRESENCE_MINUTES_TO_DUE,
    DOMAIN,
    SIGNAL_AREAS_CHANGED,
    AdaptiveConfigEntryVersion,
)
from custom_components.adaptive_areas.helpers.sources import area_registry_entries
from custom_components.adaptive_areas.helpers.aggregate_selection import (
    materialize_legacy_aggregate_selection,
)
from custom_components.adaptive_areas.helpers.area import (
    assign_area_slugs,
    generated_entities_for_area,
    get_adaptive_areas_for_config_entry,
    invalid_area_config_ids,
    get_runtime_areas_for_entry,
)
from custom_components.adaptive_areas.runtime_data import (
    AdaptiveAreasConfigEntry,
    AdaptiveAreasRuntime,
    clear_runtime,
)
from custom_components.adaptive_areas.helpers.entity_identity import (
    area_id_from_device_identifiers,
)
from custom_components.adaptive_areas.migration import is_global_entry
from custom_components.adaptive_areas.helpers.light_groups import (
    migrate_light_groups_in_config,
)
from custom_components.adaptive_areas.repairs import (
    async_evaluate_config_entry,
    async_evaluate_single_global_entry_migration,
    async_remove_config_entry_issues,
    missing_configured_area_ids,
)
from custom_components.adaptive_areas.services import (
    async_setup_services,
)
from custom_components.adaptive_areas.panel import async_setup_panel
from custom_components.adaptive_areas.dashboard_texts import load_dashboard_texts
from custom_components.adaptive_areas.helpers.diagnostics import LOGBOOK_TEXTS

_LOGGER = logging.getLogger(__name__)

# Short enough to keep registry-driven UI changes responsive, long enough to fold
# Home Assistant startup bursts where devices, entities and Areas arrive together.
REGISTRY_CHANGE_DEBOUNCE = 2
REPAIR_EVALUATION_DEBOUNCE = 2

_MIGRATED_AREA_EVALUATION_KEYS = (
    CONF_ENVIRONMENT_OUTDOOR_TEMPERATURE,
    CONF_ENVIRONMENT_OUTDOOR_HUMIDITY,
    CONF_ENVIRONMENT_SURFACE_TEMPERATURE,
    CONF_ENVIRONMENT_WINDOWS,
    CONF_ENVIRONMENT_PASSIVE_COOLING_DELTA,
    CONF_ENVIRONMENT_HUMIDITY_DURATION,
    CONF_ENVIRONMENT_VENTILATION_FANS,
    CONF_ENVIRONMENT_CIRCULATION_FANS,
    CONF_ENVIRONMENT_DISABLED_FANS,
)

_REMOVED_MANUAL_POLLUTANT_KEYS = (
    "manual_co2_sensors",
    "manual_pm25_sensors",
    "manual_pm10_sensors",
    "manual_co_sensors",
    "manual_no2_sensors",
    "manual_ozone_sensors",
    "manual_voc_sensors",
    "manual_aqi_sensors",
    "manual_voc_parts_sensors",
    "manual_co2_unit",
    "manual_pm25_unit",
    "manual_pm10_unit",
    "manual_co_unit",
    "manual_no2_unit",
    "manual_ozone_unit",
    "manual_voc_unit",
)


def _assign_generated_entities_to_areas(
    hass: HomeAssistant, areas: list[AdaptiveArea]
) -> None:
    """Give generated entities of a regular Area their Home Assistant Area once.

    Ownership comes from the Area's device. Only an entity without a Home Assistant
    Area is assigned; a user's later assignment is kept. Meta Areas have no Home
    Assistant Area (their ID is a floor or Meta type), so they are skipped.
    """
    entity_registry = async_get_entity_registry(hass)
    for adaptive_area in areas:
        if adaptive_area.is_meta():
            continue
        for entity in generated_entities_for_area(hass, adaptive_area):
            if entity.area_id is not None:
                continue
            try:
                entity_registry.async_update_entity(
                    entity.entity_id, area_id=adaptive_area.id
                )
            except ValueError:
                # Home Assistant refuses an own Area for an entity without an own
                # name (it follows its device). This must never fail the setup.
                _LOGGER.debug("No own Home Assistant Area for %s", entity.entity_id)


def _remove_orphaned_area_devices(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> None:
    """Remove generated devices and entities of Areas no longer in the GlobalEntry.

    An Area device is identified by its stable Area ID. It is orphaned only when this
    GlobalEntry owns it and no configured Area has that ID (for example an Area deleted
    with an earlier version that left its entities behind). Physical devices, other
    integrations' entities and configured Areas are never touched: a configured Area
    whose Home Assistant Area is missing keeps its device and entities. A device that
    also carries an entity of another integration is left alone (ambiguous).
    """
    areas = config_entry.options.get(CONF_AREAS, config_entry.data.get(CONF_AREAS))
    if not is_global_entry(config_entry) or not isinstance(areas, dict):
        return
    # The persisted configuration decides, never the loaded runtime: an Area skipped
    # because its Home Assistant Area is missing is still configured. A configuration
    # that is not fully valid, or a migration that is not complete, removes nothing.
    if invalid_area_config_ids(areas):
        _LOGGER.warning("Adaptive Areas: invalid Area configuration; no cleanup")
        return
    migration = config_entry.options.get(CONF_MIGRATION) or {}
    if migration and migration.get("migration_phase") != "complete":
        return
    if not isinstance(config_entry.options.get(CONF_GLOBAL_OPTIONS), dict):
        _LOGGER.warning("Adaptive Areas: incomplete GlobalEntry options; no cleanup")
        return
    device_registry = async_get_device_registry(hass)
    entity_registry = async_get_entity_registry(hass)
    for device in async_entries_for_config_entry(
        device_registry, config_entry.entry_id
    ):
        area_id = area_id_from_device_identifiers(device.identifiers)
        if area_id is None or area_id in areas:
            continue
        # Ownership must be unambiguous: one Adaptive Areas Area identifier and this
        # entry as its config entry.
        area_identifiers = [
            identifier
            for identifier in device.identifiers
            if area_id_from_device_identifiers({identifier}) is not None
        ]
        if (
            len(area_identifiers) != 1
            or device.config_entry_id != config_entry.entry_id
        ):
            _LOGGER.warning(
                "Adaptive Areas: device of removed Area %s has ambiguous ownership; "
                "left unchanged",
                area_id,
            )
            continue
        entities = async_entries_for_device(
            entity_registry, device.id, include_disabled_entities=True
        )
        if any(
            entity.platform != DOMAIN or entity.config_entry_id != config_entry.entry_id
            for entity in entities
        ):
            _LOGGER.warning(
                "Adaptive Areas: device of removed Area %s also holds foreign "
                "entities; left unchanged",
                area_id,
            )
            continue
        _LOGGER.info(
            "Adaptive Areas: removing %d entities of removed Area %s",
            len(entities),
            area_id,
        )
        for entity in entities:
            entity_registry.async_remove(entity.entity_id)
        device_registry.async_remove_device(device.id)


async def _async_complete_fresh_start(
    hass: HomeAssistant,
    config_entry: AdaptiveAreasConfigEntry,
    loaded_options: Mapping[str, Any],
) -> None:
    """Remove the creation marker of the Areas this setup initialised."""
    fresh = {
        area_id
        for area_id, area in loaded_options.get(CONF_AREAS, {}).items()
        if area.get(CONF_FRESH_START) and area_id in config_entry.runtime_data.areas
    }
    if not fresh:
        return
    # Write the current states first. Otherwise a crash could bring back the states of
    # the predecessor that are still stored, with the marker already gone.
    await async_get_restore_state(hass).async_dump_states()
    unchanged = config_entry.options == loaded_options
    options = {
        **config_entry.options,
        CONF_AREAS: {
            area_id: (
                {k: v for k, v in area.items() if k != CONF_FRESH_START}
                if area_id in fresh
                else area
            )
            for area_id, area in config_entry.options.get(CONF_AREAS, {}).items()
        },
    }
    if unchanged:
        # Removing the marker is no configuration change: no reload.
        config_entry.runtime_data.settled_options = options
    hass.config_entries.async_update_entry(config_entry, options=options)


def _eligible_primary_sources(
    hass: HomeAssistant, config_entry: ConfigEntry, config: dict[str, Any]
) -> dict[SensorDeviceClass, list[str]]:
    """Find unambiguous RC5 Area climate candidates without guessing."""
    entity_registry = async_get_entity_registry(hass)
    entity_ids = {
        entry.entity_id for entry in area_registry_entries(hass, config.get(CONF_ID))
    }
    entity_ids.update(config.get(CONF_INCLUDE_ENTITIES, []))
    excluded = set(config.get(CONF_EXCLUDE_ENTITIES, []))
    result: dict[SensorDeviceClass, list[str]] = {
        SensorDeviceClass.TEMPERATURE: [],
        SensorDeviceClass.HUMIDITY: [],
    }
    for entity_id in sorted(entity_ids - excluded):
        entry = entity_registry.async_get(entity_id)
        state = hass.states.get(entity_id)
        if not entity_id.startswith("sensor.") or state is None:
            continue
        if entry is not None and (
            entry.disabled or entry.config_entry_id == config_entry.entry_id
        ):
            continue
        device_class = state.attributes.get(ATTR_DEVICE_CLASS)
        if device_class in result:
            result[device_class].append(entity_id)
    return result


def _migrate_primary_area_sources(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    data: dict[str, Any],
    options: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], bool, bool]:
    """Select only a single deterministic RC5 candidate per indoor dimension."""
    combined = {**data, **options}
    if combined.get(CONF_TYPE) != AREA_TYPE_INTERIOR:
        return data, options, False, False
    candidates = _eligible_primary_sources(hass, config_entry, combined)
    migrated_data = dict(data)
    migrated_options = dict(options)
    target = migrated_options if options else migrated_data
    data_changed = False
    options_changed = False
    for key, device_class in (
        (CONF_AREA_TEMPERATURE_SENSOR, SensorDeviceClass.TEMPERATURE),
        (CONF_AREA_HUMIDITY_SENSOR, SensorDeviceClass.HUMIDITY),
    ):
        if key in combined or len(candidates[device_class]) != 1:
            continue
        target[key] = candidates[device_class][0]
        if options:
            options_changed = True
        else:
            data_changed = True
    return migrated_data, migrated_options, data_changed, options_changed


def _migrate_area_evaluation_config(
    config: dict[str, Any] | None,
    *,
    regular_area: bool = True,
) -> tuple[dict[str, Any], bool]:
    """Flatten legacy settings while preserving explicit feature intent."""
    if not isinstance(config, dict):
        return {}, False
    migrated = dict(config)
    changed = False
    enabled = migrated.get(CONF_ENABLED_FEATURES)
    if isinstance(enabled, dict) and CONF_FEATURE_ENVIRONMENT in enabled:
        enabled = dict(enabled)
        legacy = enabled.get(CONF_FEATURE_ENVIRONMENT)
        enabled[CONF_FEATURE_ENVIRONMENT] = {}
        migrated[CONF_ENABLED_FEATURES] = enabled
        if isinstance(legacy, dict):
            for key in _MIGRATED_AREA_EVALUATION_KEYS:
                if key in legacy and key not in migrated:
                    migrated[key] = legacy[key]
                    changed = True
            if legacy:
                changed = True
    if regular_area and CONF_ROOM_CATEGORY not in migrated:
        migrated[CONF_ROOM_CATEGORY] = DEFAULT_ROOM_CATEGORY
        changed = True
    return migrated, changed


def _remove_manual_pollutant_config(
    config: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    """Remove superseded pollutant type and unit overrides."""
    migrated = dict(config)
    changed = False
    for key in _REMOVED_MANUAL_POLLUTANT_KEYS:
        if key in migrated:
            migrated.pop(key)
            changed = True
    return migrated, changed


def _migrate_room_usage_feature(
    data: dict[str, Any], options: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], bool, bool]:
    """Move legacy top-level Room Usage toggle into enabled features."""

    def migrate_threshold(feature_config: dict[str, Any]) -> bool:
        """Convert a legacy seconds threshold to minutes in place."""
        legacy_seconds = feature_config.pop(CONF_PRESENCE_SECONDS_TO_DUE, None)
        if CONF_PRESENCE_MINUTES_TO_DUE in feature_config:
            return legacy_seconds is not None
        try:
            minutes = (
                max(1 / 60, float(legacy_seconds) / 60)
                if legacy_seconds is not None
                else DEFAULT_PRESENCE_MINUTES_TO_DUE
            )
        except TypeError, ValueError:
            minutes = DEFAULT_PRESENCE_MINUTES_TO_DUE
        feature_config[CONF_PRESENCE_MINUTES_TO_DUE] = minutes
        return True

    migrated_data = dict(data)
    migrated_options = dict(options)
    legacy_enabled = bool(
        migrated_options.get(
            CONF_TRACK_ROOM_USAGE,
            migrated_data.get(CONF_TRACK_ROOM_USAGE, False),
        )
    )
    data_changed = CONF_TRACK_ROOM_USAGE in migrated_data
    options_changed = CONF_TRACK_ROOM_USAGE in migrated_options
    migrated_data.pop(CONF_TRACK_ROOM_USAGE, None)
    migrated_options.pop(CONF_TRACK_ROOM_USAGE, None)

    data_features = dict(migrated_data.get(CONF_ENABLED_FEATURES, {}))
    options_features = dict(migrated_options.get(CONF_ENABLED_FEATURES, {}))
    configured_in_options = CONF_FEATURE_ROOM_USAGE in options_features
    configured_in_data = CONF_FEATURE_ROOM_USAGE in data_features

    if legacy_enabled and not (configured_in_options or configured_in_data):
        if options:
            options_features[CONF_FEATURE_ROOM_USAGE] = {}
            configured_in_options = True
            options_changed = True
        else:
            data_features[CONF_FEATURE_ROOM_USAGE] = {}
            configured_in_data = True
            data_changed = True

    if configured_in_options:
        feature_config = options_features.get(CONF_FEATURE_ROOM_USAGE)
        feature_config = (
            dict(feature_config) if isinstance(feature_config, dict) else {}
        )
        if migrate_threshold(feature_config):
            options_changed = True
        options_features[CONF_FEATURE_ROOM_USAGE] = feature_config
        migrated_options[CONF_ENABLED_FEATURES] = options_features
    if configured_in_data:
        feature_config = data_features.get(CONF_FEATURE_ROOM_USAGE)
        feature_config = (
            dict(feature_config) if isinstance(feature_config, dict) else {}
        )
        if migrate_threshold(feature_config):
            data_changed = True
        data_features[CONF_FEATURE_ROOM_USAGE] = feature_config
        migrated_data[CONF_ENABLED_FEATURES] = data_features
    return migrated_data, migrated_options, data_changed, options_changed


async def _async_rollback_setup(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    runtime: AdaptiveAreasRuntime,
    *,
    platforms: list[str] | None,
    error: BaseException,
) -> None:
    """Undo what a failed setup created, each resource exactly once.

    ``runtime`` is the live object owned by the entry, not a snapshot. ``platforms`` is
    ``None`` while no platform forward was attempted (then there is nothing to unload and
    the room usage, which saves its store on every unload, is left alone). Order is the
    reverse of acquisition: platforms, room usage and Areas, tracked listeners, runtime.
    Every step runs even if an earlier step fails. A cleanup error is logged and added as
    a note to ``error``; the caller re-raises the original setup error, so it is never
    replaced or hidden. The runtime is cleared last (also on cancellation) and the change
    signal is sent after that, so Meta Areas of other entries drop the stale slugs.
    """
    title = config_entry.title
    interrupted: BaseException | None = None

    async def _run(name: str, step: Callable[[], Any]) -> None:
        nonlocal interrupted
        try:
            result = step()
            if inspect.isawaitable(result):
                await result
        except Exception as cleanup_error:
            _LOGGER.error(
                "Adaptive Areas [%s]: cleanup of %s failed after setup error",
                title,
                name,
                exc_info=cleanup_error,
            )
            error.add_note(f"Cleanup of {name} failed: {cleanup_error!r}")
        except BaseException as signal:  # noqa: BLE001
            # Cancellation inside the cleanup must not skip the remaining steps (the
            # resources would leak). It is remembered and re-raised after the last step.
            interrupted = interrupted or signal

    try:
        if platforms is not None:
            await _run(
                "platforms",
                partial(
                    hass.config_entries.async_unload_platforms, config_entry, platforms
                ),
            )
        for area in list(runtime.areas.values()):
            if platforms is not None and area.room_usage is not None:
                await _run(
                    f"room usage of area {area.id}", area.room_usage.async_unload
                )
            await _run(f"area {area.id}", area.unload)
        # A remover must run once: the update listener raises on a second call.
        pending, runtime.tracked_listeners[:] = list(runtime.tracked_listeners), []
        for listener in pending:
            await _run("tracked listener", listener)
    finally:
        clear_runtime(config_entry)
    await _run(
        "area change signal", partial(async_dispatcher_send, hass, SIGNAL_AREAS_CHANGED)
    )
    if interrupted is not None:
        raise interrupted


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register integration actions once; they do not depend on a config entry."""
    async_setup_services(hass)
    return True


async def async_setup_entry(  # noqa: C901
    hass: HomeAssistant, config_entry: AdaptiveAreasConfigEntry
) -> bool:
    """Set up the component."""

    # Detection is read-only: only the explicit Repair fix may migrate entries.
    await async_evaluate_single_global_entry_migration(hass)
    migration = config_entry.options.get(CONF_MIGRATION, {})
    if (
        config_entry.data.get(CONF_GLOBAL_ENTRY)
        and migration.get("migration_phase") == "prepare"
    ):
        # The ConfigFlow factory registers entries immediately.  Keep the
        # container inert until ownership has moved, otherwise HA would create
        # duplicate devices before the registry transfer.
        return True
    await async_setup_panel(hass)
    if LOGBOOK_TEXTS not in hass.data:
        # Logbook texts in the system language, read once in the executor; a language
        # change applies after the next restart.
        try:
            hass.data[LOGBOOK_TEXTS] = await hass.async_add_executor_job(
                load_dashboard_texts, hass.config.language
            )
        except OSError, ValueError, TypeError:
            _LOGGER.warning("Adaptive Areas: logbook texts could not be loaded")
            hass.data[LOGBOOK_TEXTS] = {}

    remove_reload_timer: Callable[[], None] | None = None
    remove_repair_timer: Callable[[], None] | None = None
    reloading = False

    @callback
    def _async_reload_entry(*args: Any, **kwargs: Any) -> None:
        """Debounce registry events into one config entry reload."""
        nonlocal remove_reload_timer

        if not hass.is_running or reloading:
            return
        if remove_reload_timer is not None:
            remove_reload_timer()
            remove_reload_timer = None

        @callback
        def _reload(_now: datetime | None = None) -> None:
            nonlocal remove_reload_timer, reloading
            remove_reload_timer = None
            if not hass.is_running:
                return
            reloading = True
            _LOGGER.debug(
                "Adaptive Areas [%s]: scheduled config entry reload after registry burst",
                config_entry.title,
            )
            hass.config_entries.async_schedule_reload(config_entry.entry_id)

        remove_reload_timer = async_call_later(hass, REGISTRY_CHANGE_DEBOUNCE, _reload)

    @callback
    def _cancel_scheduled_reload() -> None:
        nonlocal remove_reload_timer
        if remove_reload_timer is not None:
            remove_reload_timer()
            remove_reload_timer = None

    @callback
    def _async_schedule_repair_evaluation(_event: Event[Any] | None = None) -> None:
        """Debounce registry events into one Repair evaluation."""
        nonlocal remove_repair_timer
        if not hass.is_running:
            return
        if remove_repair_timer is not None:
            remove_repair_timer()
            remove_repair_timer = None

        @callback
        def _evaluate(_now: datetime | None = None) -> None:
            nonlocal remove_repair_timer
            remove_repair_timer = None
            if not hass.is_running:
                return
            hass.async_create_task(
                async_evaluate_config_entry(hass, config_entry),
                f"evaluate repairs for {config_entry.entry_id}",
            )

        remove_repair_timer = async_call_later(
            hass, REPAIR_EVALUATION_DEBOUNCE, _evaluate
        )

    @callback
    def _cancel_scheduled_repair_evaluation() -> None:
        nonlocal remove_repair_timer
        if remove_repair_timer is not None:
            remove_repair_timer()
            remove_repair_timer = None

    @callback
    def _async_registry_updated(
        event: (
            Event[EventEntityRegistryUpdatedData]
            | Event[EventDeviceRegistryUpdatedData]
        ),
    ) -> None:
        """Reload integration when entity registry is updated.

        The per-Area event filter already applied that Area's local
        `reload_on_registry_change` option; a GlobalEntry has no top-level one.
        """

        _async_schedule_repair_evaluation()

        _LOGGER.debug(
            "%s: Reloading entry due entity registry change",
            config_entry.title,
        )

        _async_reload_entry()

    async def _async_setup_integration(*args: Any, **kwargs: Any) -> bool:  # noqa: C901
        """Load integration when Hass has finished starting."""
        nonlocal reloading
        total_start = monotonic()
        loaded_options = dict(config_entry.options)
        _LOGGER.debug("Setting up entry for %s", config_entry.title)
        is_container = (
            CONF_AREAS in config_entry.data or CONF_AREAS in config_entry.options
        )
        if not is_container:
            repair_summary = await async_evaluate_config_entry(hass, config_entry)
            if repair_summary["missing_area"]:
                _LOGGER.error("Unable to set up Adaptive Areas entry: area is missing")
                return False

        adaptive_areas = get_adaptive_areas_for_config_entry(hass, config_entry)
        # An unfinished migration must produce its Areas. A completed migration keeps
        # its metadata, and a GlobalEntry whose last Area was deleted has no Areas.
        if (
            is_container
            and not adaptive_areas
            and migration
            and migration.get("migration_phase") != "complete"
        ):
            return False
        configured_areas = (
            config_entry.options.get(CONF_AREAS, config_entry.data.get(CONF_AREAS))
            if is_container
            else None
        )
        # A configured Area whose Home Assistant Area or floor was deleted is skipped:
        # one missing Area must not stop every other Area of the GlobalEntry. Its
        # configuration and entities are kept, and a Repair issue names the entry.
        unresolved = (
            set(configured_areas) - {area.id for area in adaptive_areas}
            if isinstance(configured_areas, dict)
            else set()
        )
        backing_missing = (
            set(missing_configured_area_ids(hass, configured_areas))
            if unresolved and isinstance(configured_areas, dict)
            else set()
        )
        # A structurally invalid stored Area is never treated as a missing Home
        # Assistant Area: the entry does not set up (and removes nothing).
        invalid = (
            set(invalid_area_config_ids(configured_areas))
            if isinstance(configured_areas, dict)
            else set()
        )
        backing_missing -= invalid
        if invalid:
            _LOGGER.error(
                "Unable to set up Adaptive Areas entry: invalid stored Area "
                "configuration for %s",
                ", ".join(sorted(invalid)),
            )
            return False
        if (
            (not is_container and not adaptive_areas)
            or unresolved - backing_missing
            or len({area.id for area in adaptive_areas}) != len(adaptive_areas)
        ):
            _LOGGER.error("Unable to set up Adaptive Areas entry: area creation failed")
            return False
        if backing_missing:
            _LOGGER.warning(
                "Adaptive Areas: %d configured Areas are skipped because their "
                "Home Assistant Area or floor no longer exists",
                len(backing_missing),
            )
            await async_evaluate_config_entry(hass, config_entry)
        # Stable, entry-unique slugs before children and entities are derived from them.
        assign_area_slugs(hass, config_entry, adaptive_areas)

        runtime = AdaptiveAreasRuntime(areas={area.id: area for area in adaptive_areas})
        config_entry.runtime_data = runtime
        platforms: list[str] | None = None
        step_start = monotonic()
        try:
            # Meta Areas derive their children from the active runtime.  A container
            # creates every Area before its runtime is assigned, so resolve children
            # only after all regular Areas are visible.
            for adaptive_area in adaptive_areas:
                if adaptive_area.is_meta() and isinstance(
                    adaptive_area, AdaptiveMetaArea
                ):
                    adaptive_area.child_areas = adaptive_area.get_child_areas()
            for adaptive_area in adaptive_areas:
                _LOGGER.debug("Setting up Area %s", adaptive_area.id)
                await adaptive_area.initialize()

            # Setup config uptate listener
            tracked_listeners = runtime.tracked_listeners
            tracked_listeners.append(
                config_entry.add_update_listener(async_update_options)
            )
            tracked_listeners.append(_cancel_scheduled_reload)
            tracked_listeners.append(_cancel_scheduled_repair_evaluation)
            for event_type in (
                EVENT_ENTITY_REGISTRY_UPDATED,
                EVENT_DEVICE_REGISTRY_UPDATED,
                EVENT_AREA_REGISTRY_UPDATED,
                EVENT_FLOOR_REGISTRY_UPDATED,
            ):
                tracked_listeners.append(
                    hass.bus.async_listen(event_type, _async_schedule_repair_evaluation)
                )

            @callback
            def _async_backing_registry_updated(event: Event[Any]) -> None:
                """Reload when the backing Area or floor changes."""
                _async_schedule_repair_evaluation()
                target_id = event.data.get("area_id") or event.data.get("floor_id")
                if any(
                    area.id == target_id
                    for area in get_runtime_areas_for_entry(hass, config_entry)
                ):
                    _async_reload_entry()

            # Watch for area changes.
            for adaptive_area in adaptive_areas:
                if not adaptive_area.is_meta():
                    tracked_listeners.append(
                        hass.bus.async_listen(
                            EVENT_AREA_REGISTRY_UPDATED, _async_backing_registry_updated
                        )
                    )
                    tracked_listeners.append(
                        hass.bus.async_listen(
                            EVENT_ENTITY_REGISTRY_UPDATED,
                            _async_registry_updated,
                            adaptive_area.make_entity_registry_filter(),
                        )
                    )
                    tracked_listeners.append(
                        hass.bus.async_listen(
                            EVENT_DEVICE_REGISTRY_UPDATED,
                            _async_registry_updated,
                            adaptive_area.make_device_registry_filter(),
                        )
                    )
                elif adaptive_area.floor_id:
                    tracked_listeners.append(
                        hass.bus.async_listen(
                            EVENT_FLOOR_REGISTRY_UPDATED,
                            _async_backing_registry_updated,
                        )
                    )
            if (
                len(adaptive_areas) == 1
                and CONF_AREAS not in config_entry.options
                and CONF_AREAS not in config_entry.data
            ):
                runtime.legacy_area = adaptive_areas[0]

            # Setup each platform exactly once for this container.
            wanted_platforms = list(
                dict.fromkeys(
                    platform
                    for area in adaptive_areas
                    for platform in area.available_platforms()
                )
            )
            platforms = wanted_platforms
            await hass.config_entries.async_forward_entry_setups(
                config_entry, platforms
            )
            for adaptive_area in adaptive_areas:
                if adaptive_area.room_usage is not None and adaptive_area.states:
                    await adaptive_area.room_usage.async_sync_presence_state(
                        adaptive_area.is_occupied()
                    )
                if adaptive_area.environment is not None:
                    adaptive_area.environment.async_activate()
                if adaptive_area.is_meta():
                    # Child aggregate entities are registered with the platforms above.
                    # Refresh the Meta source list after that registration boundary.
                    await adaptive_area.load_entities()
            _assign_generated_entities_to_areas(hass, adaptive_areas)
            # Final registry cleanup only at the successful end of setup: a failed setup
            # (or a failed unload before it) never removes anything.
            _remove_orphaned_area_devices(hass, config_entry)
            if is_container:
                # Like a single-Area entry (evaluated at the start of setup), a container is
                # evaluated once per setup, here with its Areas loaded.
                await async_evaluate_config_entry(hass, config_entry)
        except BaseException as err:
            # Also cancellation: the same cleanup runs, then the error is re-raised.
            await _async_rollback_setup(
                hass, config_entry, runtime, platforms=platforms, error=err
            )
            raise
        await _async_complete_fresh_start(hass, config_entry, loaded_options)
        _LOGGER.debug(
            "Adaptive Areas [%s]: platform setup: %.0f ms",
            config_entry.title,
            (monotonic() - step_start) * 1000,
        )
        reloading = False
        _LOGGER.debug(
            "Adaptive Areas [%s]: total setup: %.0f ms",
            config_entry.title,
            (monotonic() - total_start) * 1000,
        )
        async_dispatcher_send(hass, SIGNAL_AREAS_CHANGED)
        return True

    return await _async_setup_integration()


async def async_update_options(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    """Update options."""
    runtime = getattr(config_entry, "runtime_data", None)
    if runtime is not None and runtime.settled_options == config_entry.options:
        runtime.settled_options = None
        return
    _LOGGER.debug(
        "Detected options change for entry %s, reloading", config_entry.entry_id
    )
    await hass.config_entries.async_reload(config_entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, config_entry: AdaptiveAreasConfigEntry
) -> bool:
    """Unload a config entry."""

    runtime = getattr(config_entry, "runtime_data", None)
    if runtime is None:
        # An inert migration container intentionally has no runtime data, and an entry
        # that was already unloaded or rolled back has none any more.
        _LOGGER.debug(
            "Config entry '%s' has no runtime data, probably already unloaded. Skipping.",
            config_entry.entry_id,
        )
        return True

    areas = list(runtime.areas.values())
    if not areas and runtime.legacy_area is not None:
        areas = [runtime.legacy_area]

    all_unloaded = await hass.config_entries.async_unload_platforms(
        config_entry,
        list(
            dict.fromkeys(
                platform for area in areas for platform in area.available_platforms()
            )
        ),
    )
    if not all_unloaded:
        # Home Assistant marks the entry FAILED_UNLOAD and keeps its runtime_data.
        # Entities that are still loaded keep their Areas and listeners; nothing is
        # reported as unloaded, and nothing here may run again (HA refuses a second
        # unload of a FAILED_UNLOAD entry).
        _LOGGER.error("Adaptive Areas [%s]: platform unload failed", config_entry.title)
        return False

    for area in areas:
        if area.room_usage is not None:
            await area.room_usage.async_unload()
        area.unload()

    # Each remover runs once: the update listener raises on a second call.
    pending, runtime.tracked_listeners[:] = list(runtime.tracked_listeners), []
    for tracked_listener in pending:
        tracked_listener()

    # Home Assistant deletes runtime_data only after this function returns; the signal
    # handlers must not see the Areas that have just been unloaded.
    clear_runtime(config_entry)
    async_dispatcher_send(hass, SIGNAL_AREAS_CHANGED)
    return True


async def async_remove_entry(
    hass: HomeAssistant, config_entry: AdaptiveAreasConfigEntry
) -> None:
    """Release what a removed entry still runs and remove its Repair issues.

    Home Assistant unloads a recoverable entry, deletes it from its registry and only
    then calls this hook. After a regular unload the runtime is already gone and this
    does nothing but remove the issues. An entry in ``FAILED_UNLOAD`` is not unloaded
    again; its runtime is still attached here, so this is the one place where its
    Areas, timers and listeners can still be released. The entry is already out of the
    registry, so no reader sees the Areas while the signal runs. The only subscriber
    of the signal is the panel's websocket push, which reads through the accessors.
    A repair evaluation needs no ownership: ``async_evaluate_config_entry`` never
    awaits, so the eagerly started task finishes inside its timer callback.
    """
    try:
        runtime = getattr(config_entry, "runtime_data", None)
        if runtime is not None:
            areas = list(runtime.areas.values())
            if not areas and runtime.legacy_area is not None:
                areas = [runtime.legacy_area]
            pending, runtime.tracked_listeners[:] = list(runtime.tracked_listeners), []
            try:
                for area in areas:
                    if area.room_usage is not None:
                        await area.room_usage.async_unload()
                    area.unload()
            finally:
                for tracked_listener in pending:
                    tracked_listener()
                clear_runtime(config_entry)
                async_dispatcher_send(hass, SIGNAL_AREAS_CHANGED)
    finally:
        await async_remove_config_entry_issues(hass, config_entry)


def _needs_aggregate_selection_migration(config_entry: ConfigEntry) -> bool:
    """Return whether the entry predates the explicit aggregate selection (12)."""
    return (config_entry.version, config_entry.minor_version) < (
        AdaptiveConfigEntryVersion.MAJOR,
        12,
    )


def _migrate_aggregate_selection_in_areas(areas: Any) -> tuple[Any, bool]:
    """Write the former aggregate defaults into every stored GlobalEntry Area."""
    if not isinstance(areas, dict):
        return areas, False
    migrated: dict[str, Any] = {}
    changed = False
    for area_id, config in areas.items():
        if isinstance(config, dict):
            config, area_changed = materialize_legacy_aggregate_selection(config)
            changed |= area_changed
        migrated[area_id] = config
    return migrated, changed


# Update config version
async def async_migrate_entry(
    hass: HomeAssistant, config_entry: ConfigEntry[Any]
) -> bool:
    """Migrate old entry."""
    if config_entry.data.get(CONF_GLOBAL_ENTRY):
        # The container intentionally has no legacy Area name or feature schema. Its
        # Areas only receive the explicit aggregate selection of minor version 12.
        update: dict[str, Any] = {}
        if _needs_aggregate_selection_migration(config_entry):
            for source, key in (("options", "options"), ("data", "data")):
                stored = getattr(config_entry, source)
                areas, changed = _migrate_aggregate_selection_in_areas(
                    stored.get(CONF_AREAS)
                )
                if changed:
                    update[key] = {**stored, CONF_AREAS: areas}
        hass.config_entries.async_update_entry(
            config_entry,
            version=AdaptiveConfigEntryVersion.MAJOR,
            minor_version=AdaptiveConfigEntryVersion.MINOR,
            **update,
        )
        return True

    _LOGGER.info(
        "%s: Migrating configuration from version %s.%s, current config: %s",
        config_entry.title,
        config_entry.version,
        config_entry.minor_version,
        str(config_entry.data),
    )

    if config_entry.version > AdaptiveConfigEntryVersion.MAJOR:
        # This means the user has downgraded from a future version
        _LOGGER.warning(
            "%s: Major version downgrade detection, skipping migration.",
            config_entry.data[ATTR_NAME],
        )

        return False

    migrated_data, data_changed = migrate_light_groups_in_config(
        dict(config_entry.data)
    )
    migrated_options, options_changed = migrate_light_groups_in_config(
        dict(config_entry.options)
    )
    regular_area = config_entry.data.get(CONF_TYPE) != AREA_TYPE_META
    migrated_data, evaluation_data_changed = _migrate_area_evaluation_config(
        migrated_data, regular_area=regular_area
    )
    migrated_options, evaluation_options_changed = _migrate_area_evaluation_config(
        migrated_options, regular_area=regular_area
    )
    data_changed |= evaluation_data_changed
    options_changed |= evaluation_options_changed
    migrated_data, pollutant_data_changed = _remove_manual_pollutant_config(
        migrated_data
    )
    migrated_options, pollutant_options_changed = _remove_manual_pollutant_config(
        migrated_options
    )
    data_changed |= pollutant_data_changed
    options_changed |= pollutant_options_changed
    (
        migrated_data,
        migrated_options,
        usage_data_changed,
        usage_options_changed,
    ) = _migrate_room_usage_feature(migrated_data, migrated_options)
    data_changed |= usage_data_changed
    options_changed |= usage_options_changed
    if config_entry.minor_version < 4:
        (
            migrated_data,
            migrated_options,
            primary_data_changed,
            primary_options_changed,
        ) = _migrate_primary_area_sources(
            hass, config_entry, migrated_data, migrated_options
        )
        data_changed |= primary_data_changed
        options_changed |= primary_options_changed

    if _needs_aggregate_selection_migration(config_entry):
        migrated_data, aggregate_data_changed = materialize_legacy_aggregate_selection(
            migrated_data
        )
        migrated_options, aggregate_options_changed = (
            materialize_legacy_aggregate_selection(migrated_options)
        )
        data_changed |= aggregate_data_changed
        options_changed |= aggregate_options_changed

    update = {
        "minor_version": AdaptiveConfigEntryVersion.MINOR,
        "version": AdaptiveConfigEntryVersion.MAJOR,
    }
    if data_changed:
        update["data"] = migrated_data
    if options_changed:
        update["options"] = migrated_options

    hass.config_entries.async_update_entry(config_entry, **update)

    _LOGGER.info(
        "Migration to configuration version %s.%s successful: %s",
        config_entry.version,
        config_entry.minor_version,
        str(config_entry.data),
    )

    return True
