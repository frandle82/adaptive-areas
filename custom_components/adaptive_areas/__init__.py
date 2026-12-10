"""Adaptive Areas component for Home Assistant."""

from collections.abc import Callable
from datetime import datetime
import inspect
import logging
from functools import partial
from time import monotonic
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryError
from homeassistant.core import Event, HomeAssistant, callback
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.typing import ConfigType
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
    CONF_AREAS,
    CONF_GLOBAL_OPTIONS,
    DOMAIN,
    SIGNAL_AREAS_CHANGED,
    AdaptiveConfigEntryVersion,
)
from custom_components.adaptive_areas.helpers.lifecycle import (
    CONF_LIFECYCLES,
    with_adopted_areas,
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
from custom_components.adaptive_areas.global_entry import is_global_entry
from custom_components.adaptive_areas.helpers.global_entities import (
    async_reconcile_global_entities,
)
from custom_components.adaptive_areas.repairs import (
    async_evaluate_config_entry,
    async_remove_config_entry_issues,
    missing_configured_area_ids,
)
from custom_components.adaptive_areas.services import (
    async_setup_services,
)
from custom_components.adaptive_areas.panel import (
    async_setup_panel,
    async_track_panel_entries,
)
from custom_components.adaptive_areas.dashboard_texts import load_dashboard_texts
from custom_components.adaptive_areas.helpers.diagnostics import LOGBOOK_TEXTS

_LOGGER = logging.getLogger(__name__)

# Short enough to keep registry-driven UI changes responsive, long enough to fold
# Home Assistant startup bursts where devices, entities and Areas arrive together.
REGISTRY_CHANGE_DEBOUNCE = 2
REPAIR_EVALUATION_DEBOUNCE = 2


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
    # that is not fully valid removes nothing.
    if invalid_area_config_ids(areas):
        _LOGGER.warning("Adaptive Areas: invalid Area configuration; no cleanup")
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


@callback
def _async_adopt_lifecycles(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    """Give Areas configured before lifecycle identities existed one, once.

    Runs before the update listener is registered, so it does not reload the entry.
    """
    areas = config_entry.options.get(CONF_AREAS, config_entry.data.get(CONF_AREAS, {}))
    records = with_adopted_areas(config_entry.options, areas)
    if records is not None:
        hass.config_entries.async_update_entry(
            config_entry,
            options={**config_entry.options, CONF_LIFECYCLES: records},
        )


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
    async_track_panel_entries(hass)
    return True


async def async_setup_entry(  # noqa: C901
    hass: HomeAssistant, config_entry: AdaptiveAreasConfigEntry
) -> bool:
    """Set up the component."""

    if not is_global_entry(config_entry):
        # Single-Area entries of earlier versions are not supported any more. They are
        # refused unchanged: nothing is converted, deleted or written.
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="unsupported_legacy_entry",
        )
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
        _LOGGER.debug("Setting up entry for %s", config_entry.title)
        _async_adopt_lifecycles(hass, config_entry)

        adaptive_areas = get_adaptive_areas_for_config_entry(hass, config_entry)
        # A GlobalEntry whose last Area was deleted has no Areas.
        configured_areas = config_entry.options.get(
            CONF_AREAS, config_entry.data.get(CONF_AREAS)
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
        if unresolved - backing_missing or len(
            {area.id for area in adaptive_areas}
        ) != len(adaptive_areas):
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
            # Setup each platform exactly once for this container.
            wanted_platforms = list(
                dict.fromkeys(
                    platform
                    for area in adaptive_areas
                    for platform in area.available_platforms()
                )
            )
            platforms = wanted_platforms
            await async_reconcile_global_entities(hass, config_entry)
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
            # Evaluated once per setup, here with the Areas loaded.
            await async_evaluate_config_entry(hass, config_entry)
        except BaseException as err:
            # Also cancellation: the same cleanup runs, then the error is re-raised.
            await _async_rollback_setup(
                hass, config_entry, runtime, platforms=platforms, error=err
            )
            raise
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
        # An entry that was already unloaded or rolled back has none any more.
        _LOGGER.debug(
            "Config entry '%s' has no runtime data, probably already unloaded. Skipping.",
            config_entry.entry_id,
        )
        return True

    areas = list(runtime.areas.values())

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


async def async_migrate_entry(
    hass: HomeAssistant, config_entry: ConfigEntry[Any]
) -> bool:
    """Accept a current GlobalEntry; refuse everything else without writing.

    Earlier Adaptive Areas configuration formats are not migrated any more. A refused
    entry stays unchanged and is reported by Home Assistant as a migration error; the
    user decides whether to remove it and install anew (see the installation basis in
    the documentation).
    """
    if is_global_entry(config_entry) and (
        config_entry.version,
        config_entry.minor_version,
    ) == (AdaptiveConfigEntryVersion.MAJOR, AdaptiveConfigEntryVersion.MINOR):
        return True
    if config_entry.version > AdaptiveConfigEntryVersion.MAJOR:
        # The user has downgraded from a future version: write nothing.
        _LOGGER.warning(
            "%s: Major version downgrade detected, migration skipped.",
            config_entry.title,
        )
    else:
        _LOGGER.error(
            "%s: Configuration version %s.%s is not supported any more. The entry is "
            "left unchanged; remove it and set up Adaptive Areas anew.",
            config_entry.title,
            config_entry.version,
            config_entry.minor_version,
        )
    return False
