"""Platform file for Adaptive Area's light entities."""

import asyncio
import logging
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any

from homeassistant.components.group.light import FORWARDED_ATTRIBUTES, LightGroup
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import Context, CoreState, Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.area_registry import async_get as async_get_area_registry
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.helpers.global_entities import (
    KIND_LIGHT_GROUPS,
    area_provides,
)
from custom_components.adaptive_areas.const import (
    CONF_GLOBAL_OPTIONS,
    CONF_AREAS,
    CONF_EXCLUDE_ENTITIES,
    LIGHT_GROUP_ACTIVATION_DEFAULTS,
    DOMAIN,
    EMPTY_STRING,
    EVENT_ADAPTIVEAREAS_AREA_STATE_CHANGED,
    LIGHT_GROUP_BLOCKING_STATES,
    LIGHT_GROUP_ACTIVATION,
    LIGHT_GROUP_ACTIVATION_DISABLED,
    LIGHT_GROUP_ACTIVATION_OCCUPIED,
    LIGHT_GROUP_BRIGHTNESS,
    LIGHT_GROUP_BRIGHTNESS_DARK_ON_BRIGHT_OFF,
    LIGHT_GROUP_BRIGHTNESS_REQUIRE_DARK,
    LIGHT_GROUP_BRIGHTNESS_TURN_OFF,
    LIGHT_GROUP_CATEGORIES,
    LIGHT_GROUP_DEFAULT_ICON,
    LIGHT_GROUP_ICONS,
    SIGNAL_LIGHT_CONTROL_CHANGED,
    AdaptiveAreasEvents,
    AreaStates,
    LightGroupCategory,
    AdaptiveAreasFeatureInfoLightGroups,
    AdaptiveAreasFeatures,
)
from custom_components.adaptive_areas.helpers.area import (
    get_runtime_areas_for_entry,
    iter_runtime_areas,
)
from custom_components.adaptive_areas.helpers.brightness import BrightnessState
from custom_components.adaptive_areas.helpers.diagnostics import async_log_functional
from custom_components.adaptive_areas.helpers.light_ownership import expand_members
from custom_components.adaptive_areas.helpers.light_ownership_runtime import (
    resolve_lamps,
    LampResolution,
    excluded_members_by_group,
    listed_entries,
    gateway_of,
    legacy_block_reason,
    light_group_configs_of_entry,
    physical_lamps,
)
from custom_components.adaptive_areas.helpers.light_automatic import (
    AutomaticLamps,
    ends_automatic_control,
    OwnReports,
)
from custom_components.adaptive_areas.helpers.light_priority import (
    GroupKey,
    LampPriority,
)
from custom_components.adaptive_areas.helpers.light_transition import (
    Override,
    MODE_DARK_ON_BRIGHT_OFF,
    MODE_IGNORE,
    MODE_REQUIRE_DARK,
    MODE_TURN_OFF,
    AreaState,
    GroupConfig,
    TransitionAction,
    TransitionDecision,
    TransitionReason,
    initial_decision,
    releases_need,
    transition_decision,
)
from custom_components.adaptive_areas.helpers.light_origin import (
    adopt_requests,
    new_light_group_context,
    own_requests,
    request_for_context,
)
from custom_components.adaptive_areas.helpers.sources import (
    area_absence_unconfirmed,
    area_presence_known,
)
from custom_components.adaptive_areas.helpers.light_hierarchy import (
    meta_light_hierarchy_enabled,
)
from custom_components.adaptive_areas.helpers.meta_light_control import (
    REASON_OUTRANKED,
    MetaLightControl,
)
from custom_components.adaptive_areas.helpers.light_groups import (
    migrate_light_group_feature_config,
)
from custom_components.adaptive_areas.runtime_data import AdaptiveAreasConfigEntry
from custom_components.adaptive_areas.util import cleanup_removed_entries

_LOGGER = logging.getLogger(__name__)
ATTR_MANUAL_OVERRIDE = "manual_override"
# The listening light groups of all Areas, of every config entry.
_ACTIVE_GROUPS = f"{DOMAIN}_active_light_groups"


_LAMP_PRIORITY = f"{DOMAIN}_lamp_priority"


# Entities of this platform are event driven (no polling, no coordinator) and own no
# device or service connection. Limiting concurrent actions would only queue unrelated
# Areas and could deadlock a group that forwards to another Adaptive Areas entity.
PARALLEL_UPDATES = 0


def _active_groups(hass: HomeAssistant) -> set[Any]:
    groups: set[Any] = hass.data.setdefault(_ACTIVE_GROUPS, set())
    return groups


_CHECK_WAITING = f"{DOMAIN}_withheld_check_waiting"


@callback
def _async_check_withheld(hass: HomeAssistant) -> None:
    """Let every group with lamps still to switch off look again.

    While any Adaptive Areas entry is being set up, unloaded, reloaded or removed, the
    check waits for it: a reloaded group first gets the chance to decide again, and a
    group about to be unloaded sends nothing.
    """
    waiting = [group for group in _active_groups(hass) if group.wishes_off]
    automatic = hass.data.get(_AUTOMATIC)
    if (
        not waiting
        and not hass.data.get(_ORPHANED)
        and (_active_groups(hass) or not (automatic and automatic.lamps))
    ):
        return
    busy = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.setup_lock.locked()
    ]
    if busy:
        if not hass.data.get(_CHECK_WAITING):
            hass.data[_CHECK_WAITING] = True
            hass.async_create_task(
                _async_check_after(hass, busy), "adaptive_areas withheld off check"
            )
        return
    for group in list(_active_groups(hass)):
        group._refresh_need()
    for group in list(_active_groups(hass)):
        group.async_check_withheld_off()
    _async_release_orphans(hass)
    if not _active_groups(hass):
        # Nothing controls lights any more: no listener and no state stays behind.
        hass.data.pop(_ORPHANED, None)
        automatic_lamps(hass).discard(automatic_lamps(hass).lamps)
        own_reports(hass).clear()


async def _async_check_after(
    hass: HomeAssistant, entries: Iterable[ConfigEntry[Any]]
) -> None:
    try:
        for entry in entries:
            async with entry.setup_lock:
                pass
    finally:
        hass.data[_CHECK_WAITING] = False
    # Queued after the decisions the finished setup has already scheduled.
    hass.loop.call_soon(_async_check_withheld, hass)


# What a group hands to its successor while its config entry is being reloaded.
_RELOAD_CARRY = f"{DOMAIN}_light_reload_carry"
# Config entries that are being reloaded right now (entry id -> marker).
_RELOADING = f"{DOMAIN}_light_reloading"


@dataclass(frozen=True, slots=True)
class _ReloadCarry:
    """Volatile state of one group across a reload; never stored."""

    previous: AreaState | None  # last decision input
    manual_override: bool
    had_need: bool
    lamps: frozenset[str]  # lamps of the group when it was unloaded
    carried_lamps: frozenset[str]  # lamps still held from an earlier override
    wished: frozenset[str]  # lamps an OFF still waits for
    requests: tuple[Any, ...]  # own calls of the Area, for late answers of a device


async def _async_drop_carry(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    key: tuple[str, str, str],
    carry: _ReloadCarry,
) -> None:
    """Settle a carry when the reload, unload or removal of the entry is over."""
    async with entry.setup_lock:
        pass
    if hass.data[_RELOAD_CARRY].get(key) is carry:
        del hass.data[_RELOAD_CARRY][key]
    _note_removed_claim(hass, key, carry)


async def _async_drop_reload_mark(
    hass: HomeAssistant, entry: ConfigEntry[Any], mark: object
) -> None:
    """End the mark when the reload, or the plain unload, of the entry is over."""
    async with entry.setup_lock:
        pass
    if hass.data[_RELOADING].get(entry.entry_id) is mark:
        del hass.data[_RELOADING][entry.entry_id]
    # The last waiter of this reload: every removed claim is noted by now, and the new
    # groups have queued their first decisions.
    hass.loop.call_soon(_async_check_withheld, hass)


@callback
def _async_watch_reload(hass: HomeAssistant, entry: ConfigEntry[Any]) -> None:
    """Mark the entry on unload, so that its setup knows whether it is a reload.

    A reload holds the setup lock from unload to setup. A plain unload releases it, and
    the mark is gone before anything could set the entry up again.
    """

    @callback
    def _mark() -> None:
        mark = object()
        hass.data.setdefault(_RELOADING, {})[entry.entry_id] = mark
        hass.async_create_task(_async_drop_reload_mark(hass, entry, mark))

    entry.async_on_unload(_mark)


# Lamps whose claim a configuration change removed, waiting to be switched off.
_ORPHANED = f"{DOMAIN}_orphaned_lamps"
_AUTOMATIC = f"{DOMAIN}_automatic_lamps"
_REPORTS = f"{DOMAIN}_own_reports"
# Context registry for calls that belong to no Area any more.
_ORPHAN_CALLS = f"{DOMAIN}_orphan_calls"


class _OrphanCalls:
    """Holder of the own call registry for calls without an Area."""


def _orphan_calls(hass: HomeAssistant) -> _OrphanCalls:
    calls: _OrphanCalls = hass.data.setdefault(_ORPHAN_CALLS, _OrphanCalls())
    return calls


def _is_own_call(hass: HomeAssistant, context: Context, *areas: Any) -> bool:
    """Whether a Context (or its parent) belongs to a call of the light automation."""
    candidates = [context.id]
    if context.parent_id is not None:
        candidates.append(context.parent_id)
    known = {
        id(area): area
        for area in (
            *areas,
            *(group.area for group in _active_groups(hass)),
            _orphan_calls(hass),
        )
    }
    return any(
        request_for_context(area, candidate) is not None
        for area in known.values()
        for candidate in candidates
    )


def own_reports(hass: HomeAssistant) -> OwnReports:
    """Return the expected results of own calls."""
    if (reports := hass.data.get(_REPORTS)) is None:
        reports = hass.data[_REPORTS] = OwnReports(
            hass, lambda context: _is_own_call(hass, context)
        )
    return reports


def automatic_lamps(hass: HomeAssistant) -> AutomaticLamps:
    """Return the lamps currently under automatic control."""
    if (lamps := hass.data.get(_AUTOMATIC)) is None:
        lamps = hass.data[_AUTOMATIC] = AutomaticLamps(hass, own_reports(hass).is_own)
    return lamps


_META_CONTROL = f"{DOMAIN}_meta_light_control"


def _with_groups(
    hass: HomeAssistant, lamps: Iterable[str], state: str
) -> frozenset[str]:
    """Add the groups that will report `state` because these lamps are switched.

    A device group answers with a Context of its own. Without the expectation that report
    would look like a manual intervention once single lamps are commanded or claimed.
    """
    wanted = frozenset(lamps)
    entries = {item for group in _active_groups(hass) for item in group._entity_ids}
    members = resolve_lamps(hass, entries).members
    result = set(wanted)
    for group in members:
        reached = expand_members([group], members)
        if not reached & wanted:
            continue
        if state == STATE_OFF and any(
            hass.states.is_state(lamp, STATE_ON) for lamp in reached - wanted
        ):
            continue
        result.add(group)
    return frozenset(result)


def _overridden_lamps(
    hass: HomeAssistant, area_ids: set[str] | None, skip: Any = None
) -> set[str]:
    """Lamps a person's choice holds in these Areas (None: in every Area)."""
    held: set[str] = set()
    for group in _active_groups(hass):
        if area_ids is not None and group.area.id not in area_ids:
            continue
        if group is not skip and group._manually_held():
            held |= physical_lamps(hass, group._entity_ids)
        if group._carried_lamps and group.area.is_occupied():
            held |= group._carried_lamps
    return held


def _claimed_by_meta(hass: HomeAssistant, turn_on: bool) -> set[str]:
    """Lamps a Meta Area claim wants on (turn_on) or off."""
    control = hass.data.get(_META_CONTROL)
    if control is None or not control.active:
        return set()
    wanted = SERVICE_TURN_ON if turn_on else SERVICE_TURN_OFF
    return {
        lamp for lamp, wish in control.holders().items() if str(wish.action) == wanted
    }


class _LightHost:
    """What the hierarchical Meta Area control needs from this platform."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    def manual_lamps(self) -> frozenset[str]:
        """Lamps a person's choice protects (the same rule normal Areas apply to each other)."""
        return frozenset(_overridden_lamps(self._hass, None))

    def in_flight_lamps(self) -> frozenset[str]:
        """Lamps an automatic call of a normal Area is still switching."""
        return frozenset(
            lamp
            for group in _active_groups(self._hass)
            for _on, lamps in group._in_flight.values()
            for lamp in lamps
        )

    def child_lamps(self, child_slugs: Iterable[str]) -> frozenset[str]:
        """Return the lamps the light groups of these Areas control."""
        slugs = set(child_slugs)
        return frozenset(
            lamp
            for group in _active_groups(self._hass)
            if group.area.slug in slugs
            for lamp in group._entity_ids
        )

    def child_excluded_lamps(self, child_slugs: Iterable[str]) -> frozenset[str]:
        """Lamps these Areas exclude and none of them controls."""
        slugs = set(child_slugs)
        allowed: set[str] = set()
        excluded: set[str] = set()
        for group in _active_groups(self._hass):
            if group.area.slug not in slugs:
                continue
            lamps = physical_lamps(self._hass, group._entity_ids)
            blocked = set(group.area.config.get(CONF_EXCLUDE_ENTITIES) or [])
            allowed |= lamps - blocked
            excluded |= lamps & blocked
        return frozenset(excluded - allowed)

    def legacy_block(
        self, child_slugs: Iterable[str], group: str, excluded: Iterable[str]
    ) -> str | None:
        """Why a Meta Area must not claim a legacy group of its child Areas."""
        gateway = gateway_of(self._hass, group)
        if gateway is None:
            return "legacy_group_gateway_unknown"
        slugs = set(child_slugs)
        areas = {
            item.area.id: item.area
            for item in _active_groups(self._hass)
            if item.area.slug in slugs
            and group in physical_lamps(self._hass, item._entity_ids)
        }
        blocked = set(excluded)
        for area in areas.values():
            blocked |= set(area.config.get(CONF_EXCLUDE_ENTITIES) or [])
        return legacy_block_reason(
            self._hass,
            gateway,
            excluded=blocked,
            overridden=_overridden_lamps(self._hass, set(areas)),
        )

    def new_context(self, service: str) -> Context:
        """Register a call under the holder for calls without an Area."""
        return new_light_group_context(
            _orphan_calls(self._hass), service=service, target="", group="hierarchy"
        )

    def expect(self, lamps: Iterable[str], state: str) -> None:
        own_reports(self._hass).expect(_with_groups(self._hass, lamps, state), state)

    def forget(self, lamps: Iterable[str], state: str) -> None:
        own_reports(self._hass).forget(_with_groups(self._hass, lamps, state), state)

    def mark_automatic(self, lamps: Iterable[str], on: bool) -> None:
        automatic = automatic_lamps(self._hass)
        if on:
            automatic.add(lamps)
        else:
            automatic.discard(lamps)

    def reevaluate(self, lamps: Iterable[str]) -> None:
        """Let every normal Area that owns one of the lamps decide again from its state."""
        wanted = frozenset(lamps)
        for group in list(_active_groups(self._hass)):
            if group.category != LightGroupCategory.ALL and (
                physical_lamps(self._hass, group._entity_ids) & wanted
            ):
                group.async_meta_claim_released()


def meta_light_control(hass: HomeAssistant) -> MetaLightControl:
    """Return the controller of the hierarchical Meta Area light control."""
    if (control := hass.data.get(_META_CONTROL)) is None:
        control = hass.data[_META_CONTROL] = MetaLightControl(hass, _LightHost(hass))
    return control


def _configured_lamps(
    hass: HomeAssistant, entry_id: str, area_id: str, category: str
) -> frozenset[str] | None:
    """Lamps the stored configuration lets one group automate; None means unchanged.

    A removed Area, group or lamp, a disabled group activation or feature, an excluded
    lamp and a deleted Home Assistant area leave nothing. Removing the whole integration
    changes nothing.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        remaining = hass.config_entries.async_entries(DOMAIN)
        return None if not remaining else frozenset()
    groups = light_group_configs_of_entry(entry).get(f"{entry_id}/{area_id}")
    if groups is None or async_get_area_registry(hass).async_get_area(area_id) is None:
        return frozenset()
    activation = groups.get(
        LIGHT_GROUP_ACTIVATION[category], LIGHT_GROUP_ACTIVATION_DEFAULTS[category]
    )
    if activation == LIGHT_GROUP_ACTIVATION_DISABLED:
        return frozenset()
    areas = entry.options.get(CONF_AREAS, entry.data.get(CONF_AREAS))
    if isinstance(areas, dict):
        config = areas.get(area_id, {})
    else:
        config = {**entry.data, **entry.options}
    excluded = set(config.get(CONF_EXCLUDE_ENTITIES) or [])
    return physical_lamps(hass, groups.get(category) or []) - excluded


def _note_removed_claim(
    hass: HomeAssistant, key: tuple[str, str, str], carry: _ReloadCarry
) -> None:
    """Remember the lamps of a claim the new configuration no longer contains.

    A manual choice needs no case here: it already removed the lamp from the automatic
    ones, also for the override of a removed group.
    """
    entry_id, area_id, category = key
    if not carry.had_need:
        return
    configured = _configured_lamps(hass, entry_id, area_id, category)
    if configured is None:
        return
    removed = carry.lamps - configured
    adopt_requests(_orphan_calls(hass), carry.requests)
    hass.data.setdefault(_ORPHANED, set()).update(removed)


@callback
def _async_release_orphans(hass: HomeAssistant) -> None:
    """Switch off, once, the automatic lamps nobody claims after a removal."""
    orphans = hass.data.get(_ORPHANED)
    if not orphans:
        return
    groups = list(_active_groups(hass))
    held: set[str] = set(lamp_priority(hass).owners())
    waiting: set[str] = set()
    manual: set[str] = set()
    for group in groups:
        lamps = None
        if group._pending_action == TransitionAction.TURN_ON.value:
            lamps = waiting
        elif group._carry is not None and group._carry.had_need:
            lamps = held  # a former claim that has not decided again yet
        if lamps is not None:
            lamps |= physical_lamps(hass, group._entity_ids)
        held |= group._switching_off
        if group._manually_held():
            manual |= physical_lamps(hass, group._entity_ids)
        if group._carried_lamps and group.area.is_occupied():
            manual |= group._carried_lamps
    automatic = automatic_lamps(hass)
    # Gone: off, touched by somebody, or protected by a manual choice.
    orphans &= {
        lamp
        for lamp in automatic.lamps - manual
        if hass.states.is_state(lamp, STATE_ON)
    }
    targets = sorted(orphans - held - waiting)
    targets = _releasable(hass, groups, targets)
    if not targets:
        return
    orphans.difference_update(targets)
    automatic.discard(targets)
    own_reports(hass).expect(_with_groups(hass, targets, STATE_OFF), STATE_OFF)
    for group in groups:
        group._set_wished_off(group._wished_off - frozenset(targets))
    context = new_light_group_context(
        _orphan_calls(hass), service=SERVICE_TURN_OFF, target=",".join(targets)
    )
    hass.async_create_task(
        _async_switch_off_removed(hass, targets, context),
        "adaptive_areas release removed claim",
    )


def _releasable(
    hass: HomeAssistant, groups: Iterable[Any], targets: list[str]
) -> list[str]:
    """Leave out unknown groups whose switching off could get around a rule."""
    resolution = resolve_lamps(hass, targets)
    if not resolution.unknown_groups:
        return targets
    configured = any(
        listed_entries(light_group_configs_of_entry(entry))
        for entry in {group.area.hass_config for group in groups}
    )
    excluded = {
        str(item)
        for group in groups
        for item in group.area.config.get(CONF_EXCLUDE_ENTITIES) or []
    }

    def blocked(target: str) -> bool:
        if target not in resolution.unknown_groups:
            return False
        gateway = gateway_of(hass, target)
        if target not in resolution.legacy_groups or gateway is None:
            return configured
        return (
            legacy_block_reason(
                hass,
                gateway,
                excluded=excluded - {target},
                overridden=_overridden_lamps(hass, None),
                opposed=_claimed_by_meta(hass, True),
            )
            is not None
        )

    return [target for target in targets if not blocked(target)]


async def _async_switch_off_removed(
    hass: HomeAssistant, targets: list[str], context: Context
) -> None:
    """Send the one OFF for removed claims; a failure is reported, not retried."""
    try:
        await hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: targets},
            blocking=True,
            context=context,
        )
    except Exception as err:  # noqa: BLE001 - reported, not retried
        _LOGGER.warning("Switching off after a removal failed: %s", err)


def _in_flight_lamps(
    hass: HomeAssistant, turn_on: bool, *, skip: Any = None
) -> frozenset[str]:
    """Lamps of unanswered calls in one direction, without one command."""
    return frozenset().union(
        *(
            lamps
            for group in _active_groups(hass)
            for seq, (is_on, lamps) in group._in_flight.items()
            if is_on is turn_on and (group, seq) != skip
        )
    )


def _coming_on(hass: HomeAssistant) -> frozenset[str]:
    return _in_flight_lamps(hass, True)


@callback
def _async_hand_over_failed(hass: HomeAssistant, lamps: frozenset[str]) -> None:
    """Let the groups that waited behind a failed ON decide; each fails at most once."""
    for group in list(_active_groups(hass)):
        group.async_retry_after_failure(lamps)


def lamp_priority(hass: HomeAssistant) -> LampPriority:
    """Return the volatile priority state of all lamps."""
    if (priority := hass.data.get(_LAMP_PRIORITY)) is None:

        def lamps_of(key: GroupKey) -> set[str]:
            return {
                lamp
                for group in _active_groups(hass)
                if group.need_key == key
                for lamp in physical_lamps(hass, group._entity_ids)
            }

        priority = hass.data[_LAMP_PRIORITY] = LampPriority(lamps_of)
    return priority


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: AdaptiveAreasConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the area light config entry.

    Regular Areas come before Meta Areas in the runtime order. The light groups a
    child creates here are handed to its Meta Areas directly, so a Meta Area's ALL
    group exists on the very first setup, before the children's groups are in the
    entity registry.
    """
    _async_watch_reload(hass, config_entry)
    if meta_light_hierarchy_enabled(
        config_entry.options.get(CONF_GLOBAL_OPTIONS) or {}
    ):
        # Independent of which global entities are provided: it reads the Areas themselves.
        meta_light_control(hass).register_entry(config_entry)
    created: dict[str, list[str]] = {}
    for area in get_runtime_areas_for_entry(hass, config_entry):
        groups = await _async_setup_area(hass, area, async_add_entities, created)
        created[area.id] = [_registered_or_default(hass, group) for group in groups]


def _registered_or_default(hass: HomeAssistant, group: Any) -> str:
    """Return the registered entity ID of a group, or its default before registration."""
    return (
        er.async_get(hass).async_get_entity_id(LIGHT_DOMAIN, DOMAIN, group.unique_id)
        or group.entity_id
    )


def _meta_member_lights(area: AdaptiveArea, created: dict[str, list[str]]) -> list[str]:
    """Return the members of a Meta Area's ALL group.

    Children set up in this entry contribute the groups they created in this setup.
    Children of other (legacy) entries are known only through the registry, as before.
    """
    excluded = set(area.config.get(CONF_EXCLUDE_ENTITIES, []) or [])
    child_ids = {
        child.id
        for child in iter_runtime_areas(area.hass)
        if not child.is_meta() and child.slug in getattr(area, "child_areas", [])
    }
    members = [
        entity_id
        for child_id in sorted(child_ids & set(created))
        for entity_id in created[child_id]
    ]
    if not child_ids <= set(created):
        members.extend(e["entity_id"] for e in area.entities.get(LIGHT_DOMAIN, []))
    return [
        entity_id for entity_id in dict.fromkeys(members) if entity_id not in excluded
    ]


def _configured_group_lights(
    hass: HomeAssistant,
    area: AdaptiveArea,
    light_entities: list[str],
    feature_config: Mapping[str, Any],
) -> list[str]:
    """Explicitly configured group members that may be controlled by this Area's groups.

    A member is accepted when it is a light that exists (state or registry entry) and is
    not excluded by `exclude_entities`. HA-Area membership is not required (Option C).
    A lamp may also be a member elsewhere; shared lamps are coordinated per command.
    """
    excluded = set(area.config.get(CONF_EXCLUDE_ENTITIES, []) or [])
    registry = er.async_get(hass)
    accepted: list[str] = []
    configured = [
        entity_id
        for category in LIGHT_GROUP_CATEGORIES
        for entity_id in feature_config.get(category, {}) or {}
        if str(entity_id).startswith("light.")
    ]
    # A nested group that would switch an excluded lamp is not controlled at all.
    blocked_groups = excluded_members_by_group(hass, configured, excluded)
    for category in LIGHT_GROUP_CATEGORIES:
        for entity_id in feature_config.get(category, {}) or {}:
            if entity_id in blocked_groups:
                _LOGGER.warning(
                    "%s: group member %s not controlled: it would switch excluded lights %s",
                    area.name,
                    entity_id,
                    blocked_groups[entity_id],
                )
                continue
            if entity_id in excluded or not entity_id.startswith("light."):
                continue
            if entity_id in accepted:
                continue
            if (
                entity_id in light_entities
                or hass.states.get(entity_id) is not None
                or registry.async_get(entity_id) is not None
            ):
                accepted.append(entity_id)
    return accepted


async def _async_setup_area(
    hass: HomeAssistant,
    area: AdaptiveArea,
    async_add_entities: AddConfigEntryEntitiesCallback,
    created: dict[str, list[str]],
) -> list[Any]:
    """Set up lights for one runtime Area and return the groups it created."""

    # Check feature availability
    if not area.has_feature(AdaptiveAreasFeatures.LIGHT_GROUPS) or not area_provides(
        area, KIND_LIGHT_GROUPS
    ):
        return []

    # Lights found through the Home Assistant Area. For a regular Area they are not a
    # precondition: explicitly configured, valid group members are authoritative and
    # need no Home Assistant Area assignment (Option C).
    light_entities = [e["entity_id"] for e in area.entities.get(LIGHT_DOMAIN, [])]

    light_groups = []

    # Create light groups
    if area.is_meta():
        light_entities = _meta_member_lights(area, created)
        if not light_entities:
            _LOGGER.debug("%s: No %s entities for area.", area.name, LIGHT_DOMAIN)
            return []
        light_groups.append(
            AdaptiveLightGroup(
                area, light_entities, translation_key=LightGroupCategory.ALL
            )
        )
    else:
        child_light_groups: list[AreaLightGroup] = []
        feature_config = area.feature_config(AdaptiveAreasFeatures.LIGHT_GROUPS)
        # An explicitly configured group member is authoritative (Option C): it does not
        # need to be found by the HA-Area entity lookup.
        configured_lights = set(
            _configured_group_lights(hass, area, light_entities, feature_config)
        )
        configured_light_entities = list(
            dict.fromkeys(
                light_entity
                for category in LIGHT_GROUP_CATEGORIES
                for light_entity in feature_config.get(category, {})
                if light_entity in configured_lights
            )
        )

        # Create extended light groups
        for category in LIGHT_GROUP_CATEGORIES:
            category_lights = [
                light_entity
                for light_entity in feature_config.get(category, {})
                if light_entity in configured_lights
            ]

            if category_lights:
                _LOGGER.debug(
                    "%s: Creating %s group for area with lights: %s",
                    area.name,
                    category,
                    category_lights,
                )
                light_group_object = AreaLightGroup(area, category_lights, category)
                light_groups.append(light_group_object)
                child_light_groups.append(light_group_object)

        if configured_light_entities:
            _LOGGER.debug(
                "%s: Creating Area light group for area with lights: %s",
                area.name,
                configured_light_entities,
            )
            light_groups.append(
                AreaLightGroup(
                    area,
                    configured_light_entities,
                    category=LightGroupCategory.ALL,
                    child_groups=child_light_groups,
                )
            )

    # Create all groups
    if light_groups:
        async_add_entities(light_groups)

    if LIGHT_DOMAIN in area.adaptive_entities:
        cleanup_removed_entries(
            area.hass, light_groups, area.adaptive_entities[LIGHT_DOMAIN]
        )
    return light_groups


class AdaptiveLightGroup(AdaptiveEntity, LightGroup):
    """Adaptive Light Group for Meta-areas."""

    feature_info = AdaptiveAreasFeatureInfoLightGroups()

    def __init__(
        self,
        area: AdaptiveArea,
        entities: list[str],
        translation_key: str | None = None,
    ) -> None:
        """Initialize parent class and state."""
        AdaptiveEntity.__init__(
            self, area, domain=LIGHT_DOMAIN, translation_key=translation_key
        )
        LightGroup.__init__(
            self,
            name=EMPTY_STRING,
            unique_id=self.unique_id,
            entity_ids=entities,
            mode=False,
        )
        delattr(self, "_attr_name")

    def _get_active_lights(self) -> list[str]:
        """Return list of lights that are on."""
        active_lights = []
        for entity_id in self._entity_ids:
            light_state = self.hass.states.get(entity_id)
            if not light_state:
                continue
            if light_state.state == STATE_ON:
                active_lights.append(entity_id)

        return active_lights

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Forward the turn_on command to all lights in the light group."""

        data = {
            key: value for key, value in kwargs.items() if key in FORWARDED_ATTRIBUTES
        }

        # A plain turn_on should always target all lights in the group.
        # Restricting to active lights only makes sense for attribute updates
        # (brightness/color/etc.) to avoid turning additional lights on.
        if data:
            active_lights = self._get_active_lights() or self._entity_ids
            _LOGGER.debug(
                "%s: restricting attribute update to active lights: %s",
                self.area.name,
                str(active_lights),
            )
            data[ATTR_ENTITY_ID] = active_lights
        else:
            data[ATTR_ENTITY_ID] = self._entity_ids
            _LOGGER.debug(
                "%s: plain turn_on targets all lights: %s",
                self.area.name,
                str(self._entity_ids),
            )

        _LOGGER.debug("%s: Forwarded turn_on command: %s", self.area.name, data)

        await self.hass.services.async_call(
            LIGHT_DOMAIN,
            SERVICE_TURN_ON,
            data,
            blocking=True,
            context=self._context,
        )


class AreaLightGroup(AdaptiveLightGroup):
    """Adaptive Light Group."""

    # Volatile decision state; the instance attributes set in __init__ shadow these defaults.
    _decision_previous: AreaState | None = None
    _decision_seq: int = 0
    _initial_done: bool = False
    _restored_decision: bool = False
    # Lamps an OFF of this group left on for a claim; checked again when claims end.
    _wished_off: frozenset[str] = frozenset()
    _wish_unsubscribe = None
    # Calls handed to Home Assistant and not answered yet: seq -> (is ON, lamps).
    _in_flight: Mapping[int, tuple[bool, frozenset[str]]] = MappingProxyType({})
    # Whether an ON or an already lit group backs the current need.
    _need_proven: bool = False
    _pending_action: str | None = None
    _pending_seq: int = 0
    _failed_action: str | None = None
    _carry: _ReloadCarry | None = None
    _after_reload: bool = False
    # Lamps of a restored override in a group that got further lamps with the reload.
    _carried_lamps: frozenset[str] = frozenset()
    # Set while Home Assistant adds this instance again under a new entity ID.
    _renaming: bool = False
    # Lamps a Meta Area claim held back from the last automatic command (volatile).
    _meta_holding: frozenset[str] = frozenset()
    # Why configuration kept lamps out of the last automatic command (trace reason).
    _rule_holding: str | None = None

    def __init__(
        self,
        area: AdaptiveArea,
        entities: list[str],
        category: str | None = None,
        child_groups: list[AreaLightGroup] | None = None,
    ) -> None:
        """Initialize light group."""

        AdaptiveLightGroup.__init__(self, area, entities, translation_key=category)

        self._child_groups = child_groups or []

        self.category = category
        self.activation = LIGHT_GROUP_ACTIVATION_DISABLED
        self.blocking_states = []
        self.require_dark = True
        self.turn_off_when_bright = False

        self.controlling = True
        self.manual_override = False
        # Volatile decision state: the previous decision input and the command sequence.
        self._decision_previous: AreaState | None = None
        self._decision_seq = 0
        self._initial_done = False
        # A CLEAR that was not acted on because no source measured the absence.
        self._clear_pending = False
        # Volatile lifecycle guard: set while this instance is listening, cleared on removal.
        # A reload creates a new instance, so a task of the old instance never sends a command.
        self._active = False
        self._clear_tasks: set[asyncio.Task[None]] = set()

        self._icon = LIGHT_GROUP_DEFAULT_ICON

        if self.category and self.category != LightGroupCategory.ALL:
            self._icon = LIGHT_GROUP_ICONS.get(self.category, LIGHT_GROUP_DEFAULT_ICON)

        # Get assigned states
        if self.category and self.category != LightGroupCategory.ALL:
            feature_config, _ = migrate_light_group_feature_config(
                area.feature_config(AdaptiveAreasFeatures.LIGHT_GROUPS)
            )
            self.activation = feature_config[LIGHT_GROUP_ACTIVATION[self.category]]
            self.blocking_states = feature_config.get(
                LIGHT_GROUP_BLOCKING_STATES[self.category], []
            )
            brightness = feature_config[LIGHT_GROUP_BRIGHTNESS[self.category]]
            self.require_dark = brightness in (
                LIGHT_GROUP_BRIGHTNESS_REQUIRE_DARK,
                LIGHT_GROUP_BRIGHTNESS_DARK_ON_BRIGHT_OFF,
            )
            self.turn_off_when_bright = brightness in (
                LIGHT_GROUP_BRIGHTNESS_TURN_OFF,
                LIGHT_GROUP_BRIGHTNESS_DARK_ON_BRIGHT_OFF,
            )
        elif self.category == LightGroupCategory.ALL:
            # Parent group should not inherit "turn_off_when_bright" from child
            # categories, otherwise it can immediately turn off lights that a
            # child group just turned on (e.g. task lights in bright rooms).
            # Brightness-based turn-off is handled on the child groups directly.
            self.turn_off_when_bright = False

        # Add static attributes
        self._attr_extra_state_attributes["lights"] = self._entity_ids
        self._attr_extra_state_attributes["controlling"] = self.controlling
        self._attr_extra_state_attributes[ATTR_MANUAL_OVERRIDE] = self.manual_override

        if self.category == LightGroupCategory.ALL:
            self._attr_extra_state_attributes["child_ids"] = []

        self.logger.debug(
            "%s: Light group (%s) created with entities: %s",
            self.area.name,
            category,
            str(self._entity_ids),
        )

    @property
    def icon(self) -> str:
        """Return the icon to be used for this entity."""
        return self._icon

    async def async_added_to_hass(self) -> None:
        """Take over from a reloaded predecessor, then set up the listeners.

        A stored `manual_override` or `controlling` attribute is never read back: after a
        Home Assistant start there is no override. Only a reload hands a valid one over
        in memory. The group state itself comes from its members.
        """
        renamed, self._renaming = self._renaming, False
        if not renamed:
            self._take_over()
        await self._setup_listeners()
        await super().async_added_to_hass()

        if self.category == LightGroupCategory.ALL:
            self._attr_extra_state_attributes["child_ids"] = [
                child_group.entity_id
                for child_group in self._child_groups
                if child_group.entity_id
            ]
            self.async_write_ha_state()
        self._apply_initial_decision()

    async def _setup_listeners(self, _: Any = None) -> None:
        """Set up listeners for area state chagne."""
        self._active = True
        _active_groups(self.hass).add(self)
        if (control := self.hass.data.get(_META_CONTROL)) is not None:
            control.request("group_added")
        self.async_on_remove(self._async_deactivate)
        # Enabling the automation is a relevant event: the current state is evaluated.
        # The Area's own switch reports it, whatever entity ID the registry gave it.
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_LIGHT_CONTROL_CHANGED,
                self._async_control_switch_changed,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                EVENT_ADAPTIVEAREAS_AREA_STATE_CHANGED,
                self.area_state_changed,
            )
        )
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                AdaptiveAreasEvents.AREA_PRESENCE_ACTIVITY,
                self.area_presence_activity,
            )
        )
        self.async_on_remove(
            async_track_state_change_event(
                self.hass,
                [
                    self.entity_id,
                ],
                self.group_state_changed,
            )
        )

    # State Change Handling

    @callback
    def area_state_changed(
        self, area_id: str, states_tuple: tuple[Collection[str], Collection[str]]
    ) -> bool | None:
        """Handle area state change event."""
        if area_id != self.area.id:
            self.logger.debug(
                "%s: Area state change event not for us. Skipping. (req: %s/self: %s)",
                self.name,
                area_id,
                self.area.id,
            )
            return None

        self.logger.debug("%s: Light group detected area state change", self.name)
        states_tuple = self._confirmed_clear(states_tuple)

        # Handle all lights group
        if self.category == LightGroupCategory.ALL:
            return self.state_change_primary(states_tuple)

        # Handle light category; commands run later and see the released needs.
        result = self.state_change_secondary(states_tuple)
        self._refresh_need()
        return result

    def _confirmed_clear(
        self, states_tuple: tuple[Collection[str], Collection[str]]
    ) -> tuple[Collection[str], Collection[str]]:
        """Pass a CLEAR on only once the absence is measured; make it up later, once.

        A clear timeout that ran out while no source measures anything is not a departure:
        it neither ends a manual override nor lets the vacancy decision see a free Area.
        When the absence is measured later the CLEAR is handled as it would have been.
        """
        new_states, lost_states = states_tuple
        if AreaStates.CLEAR in new_states:
            if not area_absence_unconfirmed(self.area):
                self._clear_pending = False
                return states_tuple
            self._clear_pending = True
            self._trace_group(
                feature="light_groups",
                trigger="area_state_changed",
                decision="no_action",
                outcome="skipped",
                reason_codes=["presence_unknown"],
                target_count=len(getattr(self, "_entity_ids", ()) or ()),
            )
            return ([s for s in new_states if s != AreaStates.CLEAR], lost_states)
        if self._clear_pending:
            if self.area.is_occupied():
                self._clear_pending = False
            elif not area_absence_unconfirmed(self.area):
                self._clear_pending = False
                self._trace_group(
                    feature="light_groups",
                    trigger="area_state_changed",
                    decision="considered",
                    outcome="tracked",
                    reason_codes=["absence_confirmed"],
                    target_count=len(getattr(self, "_entity_ids", ()) or ()),
                )
                return ([*new_states, AreaStates.CLEAR], lost_states)
        return states_tuple

    @callback
    def area_presence_activity(self, area_id: str, reason: str) -> bool:
        """Re-evaluate real-area child lights without resetting manual control."""
        if area_id != self.area.id or self.category == LightGroupCategory.ALL:
            return False
        self._refresh_need()
        if not self._initial_done:
            return self._apply_initial_decision()
        if not self.is_control_enabled():
            self._trace_group(
                feature="light_groups",
                trigger="presence_activity",
                decision="no_action",
                outcome="skipped",
                reason_codes=["control_disabled"],
            )
            return False
        return self._apply_decision_event("presence_activity")

    def state_change_primary(
        self, states_tuple: tuple[Collection[str], Collection[str]]
    ) -> bool:
        """Handle the ALL group on the shared decision path (vacancy OFF only, never ON)."""
        new_states, _lost_states = states_tuple
        if AreaStates.CLEAR in new_states:
            # CLEAR ends a manual override before the decision; a vacancy OFF stays allowed.
            self.reset_control()
        return self._apply_decision_event("area_state_changed")

    def _transition_mode(self) -> str:
        """Map the configured brightness flags to a transition mode."""
        if self.require_dark and self.turn_off_when_bright:
            return MODE_DARK_ON_BRIGHT_OFF
        if self.require_dark:
            return MODE_REQUIRE_DARK
        if self.turn_off_when_bright:
            return MODE_TURN_OFF
        return MODE_IGNORE

    def _brightness_state(self) -> BrightnessState:
        if self.area.has_state(AreaStates.BRIGHT):
            return BrightnessState.BRIGHT
        if self.area.has_state(AreaStates.DARK):
            return BrightnessState.DARK
        return BrightnessState.UNKNOWN

    @callback
    def _async_control_switch_changed(self, area_id: str) -> None:
        """Re-evaluate the current state when the Area's automation is switched on.

        The switch also reports its registration; an open initial decision is then retried.
        """
        if area_id != self.area.id or not self._active:
            return
        self._refresh_need()
        if not self._initial_done:
            self._apply_initial_decision()
        elif self.is_control_enabled():
            self._apply_decision_event("automation_enabled")

    @callback
    def _async_deactivate(self) -> None:
        """Stop this instance: a pending automatic OFF is cancelled and never sent.

        A call already handed to Home Assistant cannot be recalled here; it finishes.
        """
        was_active, self._active = self._active, False
        if was_active and self._is_being_renamed():
            # The same instance is added again: claim, wishes and manual choice stay.
            # A call already handed over finishes; nothing is cancelled or repeated.
            self._renaming = True
            return
        if self.hass is not None:
            released = self.category != LightGroupCategory.ALL and lamp_priority(
                self.hass
            ).release(self.need_key)
            if was_active:
                self._hand_over(released)
            # Waiting wishes end with this instance; it never sends again.
            self._set_wished_off(frozenset())
            _active_groups(self.hass).discard(self)
            if released:
                self.hass.loop.call_soon(_async_check_withheld, self.hass)
        for task in list(self._clear_tasks):
            task.cancel()
        self._clear_tasks.clear()

    def _is_being_renamed(self) -> bool:
        """Whether the registry moves this very entity to another entity ID."""
        entry = self.registry_entry
        return (
            entry is not None
            and entry.disabled_by is None
            and entry.entity_id != self.entity_id
        )

    def state_change_secondary(
        self, states_tuple: tuple[Collection[str], Collection[str]]
    ) -> bool:
        """Re-evaluate a light group after every area state transition."""
        new_states, lost_states = states_tuple

        if not new_states and not lost_states:
            return False

        if not self.controlling:
            self.logger.debug(
                "%s: Re-enabling automatic control after an area transition.",
                self.name,
            )
            self.controlling = True
            self._attr_extra_state_attributes["controlling"] = True
            self.async_write_ha_state()

        if AreaStates.CLEAR in new_states:
            self.reset_control()
            if not self._initial_done:
                return self._apply_initial_decision()
            # The ALL group owns the CLEAR OFF; this only records the new decision input.
            self._decision_previous = self._current_area_state()
            return False

        return self._apply_decision_event("area_state_changed")

    def relevant_states(self) -> list[str]:
        """Return relevant states and remove irrelevant ones (opinionated)."""
        relevant_states = self.area.states.copy()

        if self.area.is_occupied():
            relevant_states.append(AreaStates.OCCUPIED)

        return relevant_states

    def _active_blocking_states(self) -> list[str]:
        """Return configured blocking states that are currently active."""
        if not self.blocking_states:
            return []

        return [
            blocking_state
            for blocking_state in self.blocking_states
            if self.area.has_state(blocking_state)
        ]

    # Light Handling

    def _is_own_context(self, context: Context) -> bool:
        """Return whether a state change belongs to a call of the light automation.

        A registered group call (light_origin) of any Area is own automation: with shared
        lamps, another Area's call is no manual intervention here. The change's Context or
        its parent must be one of those calls. A user id, a time window or a guess decides
        nothing.
        """
        return _is_own_call(self.hass, context, self.area)

    # Reload

    @property
    def _carry_key(self) -> tuple[str, str, str]:
        return (self.area.hass_config.entry_id, *self.need_key)

    def _hand_over(self, had_need: bool) -> None:
        """Leave the volatile state for a successor of a reload."""
        waiting = self._carry  # unloaded again before it decided
        carry = _ReloadCarry(
            previous=(
                self._decision_previous
                if self._initial_done
                else (waiting.previous if waiting is not None else None)
            ),
            manual_override=self.manual_override,
            had_need=had_need or bool(waiting and waiting.had_need),
            lamps=physical_lamps(self.hass, self._entity_ids),
            carried_lamps=self._carried_lamps,
            wished=self._wished_off,
            requests=own_requests(self.area),
        )
        self.hass.data.setdefault(_RELOAD_CARRY, {})[self._carry_key] = carry
        self.hass.async_create_task(
            _async_drop_carry(self.hass, self.area.hass_config, self._carry_key, carry)
        )

    def _take_over(self) -> None:
        """Take the state of the predecessor of a reload, if there is one.

        A manual override stays only while its end has not happened: an Area known to be
        clear or an active blocking state ends it. It belongs to the lamps it was made for:
        if the group got further lamps, only the former ones stay held.
        """
        entry_id = self.area.hass_config.entry_id
        self._after_reload = entry_id in self.hass.data.get(_RELOADING, {})
        carry = self.hass.data.get(_RELOAD_CARRY, {}).pop(self._carry_key, None)
        self._carry = carry
        if carry is None:
            return
        adopt_requests(self.area, carry.requests)
        # The waiting OFF is a wish, not a command: it is judged again after the reload.
        # Only lamps that are still the automation's own qualify.
        self._set_wished_off(
            carry.wished
            & automatic_lamps(self.hass).lamps
            & physical_lamps(self.hass, self._entity_ids)
        )
        if self._manual_choice_ended():
            return
        lamps = physical_lamps(self.hass, self._entity_ids)
        if carry.manual_override and lamps <= carry.lamps:
            # No trace or logbook entry: the reload starts no override.
            self.manual_override = True
            self._attr_extra_state_attributes[ATTR_MANUAL_OVERRIDE] = True
            return
        held = carry.lamps if carry.manual_override else carry.carried_lamps
        self._carried_lamps = lamps & held

    def _manual_choice_ended(self) -> bool:
        departed = area_presence_known(self.area) and not self.area.is_occupied()
        return departed or bool(self._active_blocking_states())

    def _continued_decision(
        self, carry: _ReloadCarry, previous: AreaState, current: AreaState
    ) -> TransitionDecision:
        """Continue from the predecessor: a reload alone switches nothing.

        Only a change of the Area since the last decision acts. A need that existed and is
        still justified is registered again, without any call.
        """
        if (
            carry.had_need
            and self.category != LightGroupCategory.ALL
            and not releases_need(self._group_config(), current)
        ):
            lamp_priority(self.hass).request(self.need_key, restored=True)
        return transition_decision(
            self._group_config(),
            replace(previous, override=Override.NONE),
            current,
        )

    # Shared Lamps

    @property
    def need_key(self) -> tuple[str, str]:
        """Return the identity of this group in the lamp priority."""
        return (self.area.id, str(self.category))

    def _refresh_need(self) -> None:
        """Release the need when the current state of this group no longer has one."""
        if self.category == LightGroupCategory.ALL or not self._active:
            return
        if releases_need(self._group_config(), self._current_area_state()):
            if lamp_priority(self.hass).release(self.need_key):
                self.hass.loop.call_soon(_async_check_withheld, self.hass)

    def _manually_held(self) -> bool:
        """Whether a user's choice for these lamps must not be undone by another group."""
        return (
            self.category != LightGroupCategory.ALL
            and self.manual_override
            and self.area.is_occupied()
        )

    def _guards_a_rule(self, unknown_groups: frozenset[str]) -> bool:
        """Whether switching unknown lamps could bypass an exclusion or a priority.

        Judged from the stored configuration, so the answer does not depend on which
        groups are loaded yet. Only when these unknown groups are all the light
        automation knows, and nothing is excluded or claimed by a Meta Area, there is no
        lamp whose exclusion, priority or manual choice they could get around.
        """
        if any(
            str(item).startswith("light.")
            for item in self.area.config.get(CONF_EXCLUDE_ENTITIES) or []
        ):
            return True
        entry = self.area.hass_config
        if meta_light_hierarchy_enabled(entry.options.get(CONF_GLOBAL_OPTIONS) or {}):
            return True
        configured = listed_entries(light_group_configs_of_entry(entry))
        return bool(set(configured) - unknown_groups)

    def _rule_held(self, resolution: LampResolution, turn_on: bool) -> frozenset[str]:
        """Return the lamps kept out of an automatic command.

        Read with the current members: an excluded lamp is never commanded. A group with
        unknown members is left alone while it could bypass a rule; its known members
        are then commanded one by one. A legacy group (deCONZ, Hue bridge v1) of a known
        gateway is only left alone for a concrete occasion on that gateway.
        """
        excluded = resolution.lamps & set(
            self.area.config.get(CONF_EXCLUDE_ENTITIES) or []
        )
        self._rule_holding = "excluded_lamp_left_out" if excluded else None
        legacy = {
            group: gateway
            for group in sorted(resolution.legacy_groups)
            if (gateway := gateway_of(self.hass, group)) is not None
        }
        blocked: set[str] = set()
        strict = resolution.unknown_groups - legacy.keys()
        if strict and self._guards_a_rule(resolution.unknown_groups):
            blocked |= strict
            self._rule_holding = (
                "legacy_group_gateway_unknown"
                if strict & resolution.legacy_groups
                else "membership_unresolved"
            )
        for group, gateway in legacy.items():
            reason = legacy_block_reason(
                self.hass,
                gateway,
                excluded=self.area.config.get(CONF_EXCLUDE_ENTITIES) or [],
                overridden=_overridden_lamps(self.hass, {self.area.id}, skip=self),
                opposed=_claimed_by_meta(self.hass, not turn_on),
            )
            if reason is not None:
                blocked.add(group)
                self._rule_holding = reason
        return excluded | (blocked & resolution.lamps)

    def _held_reason(self) -> str:
        """Return why lamps were left out of the last automatic command."""
        if (self._rule_holding or "").startswith("legacy_"):
            return str(self._rule_holding)
        if self._meta_holding:
            return REASON_OUTRANKED
        return self._rule_holding or "held_by_other_group"

    def _executed_reason(self, served: frozenset[str], left_out: bool) -> str:
        """Return the trace reason of a sent command."""
        if left_out:
            return self._held_reason()
        if served & resolve_lamps(self.hass, self._entity_ids).legacy_groups:
            return "legacy_group_members_unknown"
        return "action_executed"

    def _command_targets(self, turn_on: bool) -> tuple[list[str], bool]:
        """Return (targets of an automatic command, whether lamps are left out).

        ON leaves out lamps another Area has priority for. OFF releases this group's need
        and leaves out lamps any group still needs or has just decided to switch on. Both
        leave out lamps another group is switching the same way right now, so one lamp
        gets one call, and lamps another group holds after a manual action. With lamps
        left out, the remaining physical lamps are switched instead of the group.

        Lamps an OFF leaves on for a need or a decided ON are remembered and checked again
        when that ends. A group that is only configured holds nothing.
        """
        priority = lamp_priority(self.hass)
        resolution = resolve_lamps(self.hass, self._entity_ids)
        own = resolution.lamps
        ruled_out = self._rule_held(resolution, turn_on)
        others = [group for group in _active_groups(self.hass) if group is not self]
        for group in others:
            group._refresh_need()
        manual = self._manually_held_by(others)
        meta_held = self._meta_held(own)
        if turn_on:
            owners = priority.owners()
            held = {
                lamp for lamp in own if owners.get(lamp) not in (None, self.area.id)
            }
            for group in others:
                held |= group._switching_on
        else:
            priority.release(self.need_key)
            claimed = self._claimed_lamps(others)
            held = set(claimed)
            for group in others:
                held |= group._switching_off
            # A lamp whose ON call is still unanswered is not lit yet, but it is lit when
            # that call ends: its OFF is wished like the OFF of a lit lamp.
            waiting = own & claimed - manual - ruled_out
            self._set_wished_off(self._lit(waiting) | (waiting & _coming_on(self.hass)))
        held |= manual | meta_held | ruled_out
        # An incomplete group is not commanded as a whole, also without a held lamp.
        if not own & held and self._rule_holding is None:
            return [self.entity_id], False
        return sorted(own - held), True

    def _meta_held(self, own: frozenset[str]) -> frozenset[str]:
        """Return the lamps a Meta Area claim holds against this Area's automatic command.

        Only with the hierarchy switched on. A group that cannot be read might contain a
        held lamp, so it is never switched as a group while any claim exists. A legacy
        group of a known gateway is judged by its gateway instead (`_rule_held`).
        """
        self._meta_holding = frozenset()
        control = self.hass.data.get(_META_CONTROL)
        if control is None or not control.active or not control.holders():
            return frozenset()
        held = frozenset(control.hold_for(str(self.area.id), own))
        resolution = resolve_lamps(self.hass, self._entity_ids)
        judged = {
            group
            for group in resolution.legacy_groups
            if gateway_of(self.hass, group) is not None
        }
        held |= (resolution.doubtful - judged) & own
        self._meta_holding = held
        return held

    def _meta_call_ended(self) -> None:
        """Tell the Meta Area control that one of this group's calls ended."""
        if (control := self.hass.data.get(_META_CONTROL)) is not None:
            control.in_flight_ended()

    @callback
    def async_meta_claim_released(self) -> None:
        """Decide again from the current state after a Meta Area claim ended.

        Nothing stored is replayed: the decision is derived from the Area's state now, as
        for a presence activity, and the usual checks run right before any call.
        """
        if (
            not self._active
            or self.category == LightGroupCategory.ALL
            or not self._initial_done
            or not self.is_control_enabled()
        ):
            return
        self._refresh_need()
        self._apply_decision_event("presence_activity")

    def _claimed_lamps(self, others: Iterable[AreaLightGroup]) -> set[str]:
        """Return lamps some group needs, or has decided and not yet switched on."""
        claimed = set(lamp_priority(self.hass).owners())
        for group in others:
            if group._pending_action == TransitionAction.TURN_ON.value:
                claimed |= physical_lamps(self.hass, group._entity_ids)
        return claimed

    def _manually_held_by(self, others: Iterable[AreaLightGroup]) -> set[str]:
        """Return lamps a person's choice protects from this command."""
        held: set[str] = set()
        for group in others:
            if group._manually_held():
                held |= physical_lamps(self.hass, group._entity_ids)
        for group in (self, *others):
            if group._carried_lamps and group.area.is_occupied():
                held |= group._carried_lamps
        return held

    def _lit(self, lamps: Iterable[str]) -> frozenset[str]:
        return frozenset(
            lamp for lamp in lamps if self.hass.states.is_state(lamp, STATE_ON)
        )

    def _startup_over(self) -> bool:
        """Whether Home Assistant is running and this group's entry is set up."""
        hass = self.area.hass
        return (
            hass.state is CoreState.running
            and self.area.hass_config.state is ConfigEntryState.LOADED
        )

    @property
    def _switching_on(self) -> frozenset[str]:
        """Lamps of ON calls that are not answered yet."""
        return frozenset().union(
            *(lamps for is_on, lamps in self._in_flight.values() if is_on)
        )

    @property
    def _switching_off(self) -> frozenset[str]:
        """Lamps of OFF calls that are not answered yet."""
        return frozenset().union(
            *(lamps for is_on, lamps in self._in_flight.values() if not is_on)
        )

    @callback
    def async_retry_after_failure(self, lamps: frozenset[str]) -> None:
        """Switch on once, if this group waited for a lamp whose ON failed elsewhere."""
        priority = lamp_priority(self.hass)
        if not self._active or not priority.needs(self.need_key):
            return
        self._refresh_need()
        owners = priority.owners()
        free = physical_lamps(self.hass, self._entity_ids) & lamps
        if not any(
            owners.get(lamp) == self.area.id
            and self.hass.states.is_state(lamp, STATE_OFF)
            for lamp in free
        ):
            return
        decision = initial_decision(self._group_config(), self._current_area_state())
        if decision.action is TransitionAction.TURN_ON:
            self._async_schedule_command(decision.action, "handover")

    # Withheld OFF

    @property
    def wishes_off(self) -> bool:
        """Whether lamps still wait to be switched off by this group."""
        return bool(self._wished_off)

    def _set_wished_off(self, lamps: frozenset[str]) -> None:
        """Remember the lamps to switch off later and watch them for other changes."""
        if lamps == self._wished_off:
            return
        if self._wish_unsubscribe is not None:
            self._wish_unsubscribe()
            self._wish_unsubscribe = None
        self._wished_off = lamps
        if not lamps:
            return
        self._wish_unsubscribe = async_track_state_change_event(
            self.hass, sorted(lamps), self._wished_lamp_changed
        )

    @callback
    def _wished_lamp_changed(self, event: Event[Any]) -> None:
        """Forget a lamp somebody switched; check again when an own ON arrives."""
        if ends_automatic_control(event, self._is_own_report):
            self._set_wished_off(self._wished_off - {event.data["entity_id"]})
            return
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if old and new and old.state != new.state and new.state == STATE_ON:
            self.hass.loop.call_soon(_async_check_withheld, self.hass)

    def _is_own_report(self, event: Event[Any]) -> bool:
        """Whether a state change of a lamp is the result of an own call."""
        return own_reports(self.hass).is_own(event)

    def _wish_validity(self) -> bool | None:
        """Whether the waiting OFF is still wanted; None while inputs are unknown."""
        if (
            not self.is_control_enabled()
            or not self.controlling
            or self.manual_override
        ):
            return False
        decision = initial_decision(self._group_config(), self._current_area_state())
        if decision.reason is TransitionReason.UNKNOWN_INPUT:
            return None
        return decision.action is TransitionAction.TURN_OFF

    def _released_targets(self) -> list[str]:
        """Return the waiting lamps that are still on and no longer held."""
        others = [group for group in _active_groups(self.hass) if group is not self]
        held = self._claimed_lamps(others)
        for group in others:
            held |= group._switching_off
        manual = self._manually_held_by(others)
        resolution = resolve_lamps(self.hass, self._entity_ids)
        held |= self._meta_held(resolution.lamps)
        held |= self._rule_held(resolution, False)
        # A manual choice ends the wish; a claim only keeps it waiting.
        self._set_wished_off(self._wished_off - manual)
        own = physical_lamps(self.hass, self._entity_ids)
        return sorted(self._lit(self._wished_off & own) - held)

    @callback
    def async_check_withheld_off(self) -> None:
        """Schedule the waiting OFF if it is still wanted and something is free."""
        if not self._wished_off or not self._active:
            return
        validity = self._wish_validity()
        if validity is False:
            self._set_wished_off(frozenset())
        if validity is not True or not self._released_targets():
            return
        self._async_schedule_command(TransitionAction.TURN_OFF, "release_check")

    def _all_target_lights_on(self) -> bool:
        """Only skip activation when every member is actually on."""
        return bool(self._entity_ids) and all(
            self.hass.states.is_state(entity_id, STATE_ON)
            for entity_id in self._entity_ids
        )

    def _current_area_state(self) -> AreaState:
        """Decision input of this group now. Unknown presence stays unknown, never vacancy."""
        return AreaState(
            occupied=(
                self.area.is_occupied() if area_presence_known(self.area) else None
            ),
            brightness=self._brightness_state(),
            activation_matches=(
                self.category == LightGroupCategory.ALL
                or self.activation == LIGHT_GROUP_ACTIVATION_OCCUPIED
                or self.area.has_state(self.activation)
            ),
            blocked=bool(self._active_blocking_states()),
            controlling=bool(self.controlling) and self.is_control_enabled(),
            override=Override.FORCE_OFF if self.manual_override else Override.NONE,
        )

    def _group_config(self) -> GroupConfig:
        """Return the configured behaviour of this group for the shared decision path."""
        if self.category == LightGroupCategory.ALL:
            # The ALL group has no activation or blocker of its own: vacancy OFF only.
            return GroupConfig(
                mode=self._transition_mode(), activation_enabled=True, allow_on=False
            )
        return GroupConfig(
            mode=self._transition_mode(),
            activation_enabled=self.activation != LIGHT_GROUP_ACTIVATION_DISABLED,
        )

    def _apply_decision_event(self, trigger: str) -> bool:
        """Shared automatic path for a relevant event of a secondary group.

        An effective blocker ends a manual override first. The decision compares the current
        decision input with the previous one, so identical inputs never send a second command.
        """
        if self._active_blocking_states():
            self._carried_lamps = frozenset()
        if self._active_blocking_states() and self.manual_override:
            self._set_manual_override(
                False, trigger=trigger, reason_codes=["blocking_state_active"]
            )
        if not self._initial_done:
            # No transition before the initial decision: it decides from the current state.
            return self._apply_initial_decision()
        current = self._current_area_state()
        if (
            trigger not in ("presence_activity", "automation_enabled")
            and current != self._decision_previous
        ):
            # A new decision input supersedes a command still pending for the old one and
            # re-allows a command that failed earlier (the same action is decided again).
            self._supersede_pending()
        if trigger in ("presence_activity", "automation_enabled"):
            # Activity restores the desired state of the current valid input (a partly
            # switched group is completed). Duplicates are held back by the pending marker.
            decision = initial_decision(self._group_config(), current)
        else:
            decision = transition_decision(
                self._group_config(), self._decision_previous, current
            )
        self._decision_previous = current
        return self._dispatch_decision(decision, trigger)

    def _supersede_pending(self) -> None:
        """Invalidate a pending command and the failure memory (a new decision input)."""
        self._decision_seq += 1
        self._pending_action = None
        self._failed_action = None

    def _apply_initial_decision(self) -> bool:
        """Take the one initial decision of this setup generation once its inputs exist.

        While an input is missing (the native group is not available yet, the light control
        switch is not registered, presence is unknown, or the decision needs an unknown
        brightness) the decision stays open; the next event of this group tries again with
        the then current state. Nothing decided earlier is kept or replayed. A valid
        NO_ACTION, ON or OFF completes it, at most once per instance (setup or reload).
        """
        if self._initial_done:
            return False
        current = self._current_area_state()
        decision = initial_decision(self._group_config(), current)
        missing = self._missing_initial_input(decision)
        self._restored_decision = not self._startup_over()
        if missing is not None:
            reason_codes = ["initial_pending", missing]
            if not self._is_last_group_trace(reason_codes):
                # One entry per missing input: repeats would push other decisions out of
                # the bounded trace.
                self._trace_group(
                    feature="light_groups",
                    trigger="initial",
                    decision="no_action",
                    outcome="skipped",
                    reason_codes=reason_codes,
                    target_count=len(self._entity_ids),
                )
            return False
        self._initial_done = True
        self._decision_previous = current
        carry, self._carry = self._carry, None
        if carry is not None and carry.previous is not None:
            continued = self._continued_decision(carry, carry.previous, current)
            # A group that would do nothing anyway keeps its own reason in the trace.
            if decision.action is not TransitionAction.NO_ACTION:
                decision = continued
        elif self._after_reload and decision.action is TransitionAction.TURN_OFF:
            # A reload is no wish to switch off, also for a group without predecessor.
            decision = replace(
                decision,
                action=TransitionAction.NO_ACTION,
                reason=TransitionReason.NO_TRANSITION,
            )
        return self._dispatch_decision(decision, "initial")

    def _is_last_group_trace(self, reason_codes: list[str]) -> bool:
        """Whether this group's newest trace entry is an initial entry with these reasons."""
        trace = getattr(self.area, "decision_trace", None)
        entries = (
            trace.export() if trace is not None and hasattr(trace, "export") else None
        )
        if not isinstance(entries, list):
            return False
        for entry in reversed(entries):
            if entry.get("group") == str(self.category):
                return bool(
                    entry.get("trigger") == "initial"
                    and entry.get("reason_codes") == reason_codes
                )
        return False

    def _missing_initial_input(self, decision: TransitionDecision) -> str | None:
        """Return the first input the initial decision still lacks, or None."""
        if not self.available:
            return "group_unavailable"
        if getattr(self.area, "light_control_switch", None) is None:
            return "control_switch_unknown"
        if decision.reason is TransitionReason.UNKNOWN_INPUT:
            return TransitionReason.UNKNOWN_INPUT.value
        return None

    def _dispatch_decision(self, decision: TransitionDecision, trigger: str) -> bool:
        """Hand one decision to the loop; NO_ACTION is traced and sends nothing."""
        if decision.action is TransitionAction.NO_ACTION:
            self._trace_group(
                feature="light_groups",
                trigger=trigger,
                decision="no_action",
                outcome="skipped",
                reason_codes=[decision.reason.value],
                target_count=len(self._entity_ids),
            )
            return False
        self.hass.loop.call_soon(self._async_schedule_command, decision.action, trigger)
        return True

    @callback
    def _async_schedule_command(self, action: TransitionAction, trigger: str) -> None:
        """Register one command on the loop: a new sequence number and a pending marker.

        A command of the same action that is still pending is not duplicated. A different
        action is a new decision and supersedes the older one, which then sends nothing.
        """
        if not self._active:
            return
        if self._pending_action == action.value or self._failed_action == action.value:
            # A failed command is not repeated by a later event for the same action.
            self._trace_group(
                feature="light_groups",
                trigger=trigger,
                decision=(
                    "turn_on" if action is TransitionAction.TURN_ON else "turn_off"
                ),
                outcome="skipped",
                reason_codes=[
                    (
                        "command_pending"
                        if self._pending_action == action.value
                        else "failed_not_retried"
                    )
                ],
                target_count=len(self._entity_ids),
            )
            return
        if self._failed_action and self._failed_action != action.value:
            self._failed_action = None
        self._decision_seq += 1
        seq = self._decision_seq
        self._pending_action = action.value
        self._pending_seq = seq
        task = self.hass.async_create_task(
            self._async_group_command(action, seq, trigger), eager_start=False
        )
        self._clear_tasks.add(task)
        task.add_done_callback(self._clear_tasks.discard)

    async def _async_group_command(
        self, action: TransitionAction, seq: int, trigger: str
    ) -> None:
        """Run one scheduled command and release its pending marker afterwards."""
        try:
            await self._run_group_command(action, seq, trigger)
        finally:
            # Only the own marker: a newer command keeps its one.
            if self._pending_seq == seq:
                self._pending_action = None
            if action is TransitionAction.TURN_ON:
                # Executed, failed or dropped: waiting OFFs look again.
                self.hass.loop.call_soon(_async_check_withheld, self.hass)

    def _after_failed_on(
        self, seq: int, served: frozenset[str], unanswered: frozenset[str]
    ) -> None:
        """Drop what only existed because of a failed ON; others may still back it."""
        # Nothing was lit: an OFF waiting for this answer has nothing to do.
        dark = unanswered - self._lit(served)
        for group in _active_groups(self.hass):
            group._set_wished_off(group._wished_off - dark)
        if self._need_proven or any(
            is_on for key, (is_on, _) in self._in_flight.items() if key != seq
        ):
            return
        if lamp_priority(self.hass).release(self.need_key):
            # Waiting Areas decide once the failed command is out of the way.
            self.hass.loop.call_soon(_async_hand_over_failed, self.hass, served)

    def _remember_failure(self, action: TransitionAction, context: Context) -> None:
        """Log a new failure state once; the same action is not resent."""
        if self._failed_action != action.value:
            async_log_functional(
                self.hass,
                (
                    "light_turn_on_failed"
                    if action is TransitionAction.TURN_ON
                    else "light_turn_off_failed"
                ),
                name=self._logbook_name(),
                entity_id=self.entity_id,
                context=context,
            )
        self._failed_action = action.value

    async def _run_group_command(
        self, action: TransitionAction, seq: int, trigger: str
    ) -> None:
        """Send at most one automatic call for one decision; a failure is never retried.

        Stale decisions (a later decision replaced this one, or the instance was removed),
        disabled automation, a new manual override and an already fully on group are checked
        immediately before the call. An ON registers the need of the group before anything
        is awaited, so simultaneous requests are ordered; shared lamps are left out as
        described in _command_targets.
        """
        turn_on = action is TransitionAction.TURN_ON
        service = SERVICE_TURN_ON if turn_on else SERVICE_TURN_OFF
        decision_name = "turn_on" if turn_on else "turn_off"

        def trace(
            outcome: str, reason: str, exception_class: str | None = None
        ) -> None:
            self._trace_group(
                feature="light_groups",
                trigger=trigger,
                decision=decision_name,
                outcome=outcome,
                reason_codes=[reason],
                target_count=len(self._entity_ids),
                **({"exception_class": exception_class} if exception_class else {}),
            )

        group_state = self.hass.states.get(self.entity_id)
        if not self._active or seq != self._decision_seq or group_state is None:
            trace("skipped", "stale_decision")
            return
        if group_state.state == STATE_UNAVAILABLE:
            # Home Assistant skips an unavailable entity in a service call without an error
            # (a native group is unavailable until Home Assistant has started). Nothing would
            # be switched, so the call is not reported as executed.
            trace("skipped", "group_unavailable")
            return
        if not self.is_control_enabled() or not self.controlling:
            trace("skipped", "control_disabled")
            return
        if self.manual_override:
            trace("skipped", "manual_override_active")
            return
        if turn_on:
            # This group wants light again: an older waiting OFF is obsolete.
            self._set_wished_off(frozenset())
        if turn_on and self.category != LightGroupCategory.ALL:
            if releases_need(self._group_config(), self._current_area_state()):
                # The state that asked for light is gone: no call and no claim.
                trace("skipped", "stale_decision")
                return
            if lamp_priority(self.hass).request(
                self.need_key,
                restored=trigger == "initial" and self._restored_decision,
            ):
                self._need_proven = False
        if turn_on and self._all_target_lights_on():
            self._need_proven = True
            trace("skipped", "already_on")
            return
        if not turn_on and not self.is_on:
            # Already off, or an ON is still on its way: then the OFF follows its answer.
            coming = physical_lamps(self.hass, self._entity_ids) & _coming_on(self.hass)
            if coming:
                self._set_wished_off(self._wished_off | coming)
                trace("skipped", "on_in_flight")
                return
            trace("skipped", "already_off")
            return
        if trigger == "release_check":
            # Judged again right before the call: state, claims and manual choices.
            if self._wish_validity() is not True:
                trace("skipped", "stale_decision")
                return
            targets, held_back = self._released_targets(), True
        else:
            targets, held_back = self._command_targets(turn_on)
        if held_back:
            wanted = STATE_OFF if turn_on else STATE_ON
            if not any(self.hass.states.is_state(item, wanted) for item in targets):
                trace("skipped", self._held_reason())
                return

        # Set before anything is awaited: other groups see which lamps are served.
        served = physical_lamps(self.hass, targets if held_back else self._entity_ids)
        self._in_flight = {**self._in_flight, seq: (turn_on, served)}
        if not turn_on:
            for group in _active_groups(self.hass):
                group._set_wished_off(group._wished_off - served)
            # A lamp an older ON may still light is switched off again afterwards.
            self._set_wished_off(self._wished_off | (served & _coming_on(self.hass)))

        group_context = new_light_group_context(
            self.area,
            service=service,
            target=self.entity_id,
            group=str(self.category),
        )
        automatic = automatic_lamps(self.hass)
        newly_automatic: set[str] = set()
        if turn_on:
            # Only lamps this call really switches on; a lit lamp stays somebody's.
            newly_automatic = {
                lamp
                for lamp in served - automatic.lamps
                if not self.hass.states.is_state(lamp, STATE_ON)
            }
            automatic.add(newly_automatic)
        else:
            automatic.discard(served)
        reports = own_reports(self.hass)
        wanted_state = STATE_ON if turn_on else STATE_OFF
        reports.expect(_with_groups(self.hass, served, wanted_state), wanted_state)
        try:
            await self.hass.services.async_call(
                LIGHT_DOMAIN,
                service,
                {ATTR_ENTITY_ID: targets if held_back else self.entity_id},
                blocking=True,
                context=group_context,
            )
        except Exception as err:  # noqa: BLE001 - reported, not retried
            others = _in_flight_lamps(self.hass, turn_on, skip=(self, seq))
            reports.forget(
                _with_groups(self.hass, served - others, wanted_state), wanted_state
            )
            automatic.discard(newly_automatic - others)
            if turn_on:
                self._after_failed_on(seq, served, served - others)
            trace("failed", "action_failed", type(err).__name__)
            self.logger.warning("%s: automatic %s failed: %s", self.name, service, err)
            # An answer to an outdated command says nothing about the current one.
            if seq == self._decision_seq:
                self._remember_failure(action, group_context)
            return
        finally:
            self._in_flight = {
                key: value for key, value in self._in_flight.items() if key != seq
            }
            # A Meta Area claim may be waiting for exactly this call to end.
            self._meta_call_ended()
        if turn_on:
            self._need_proven = True
        if seq == self._decision_seq:
            self._failed_action = None
        left_out = held_back and trigger != "release_check"
        trace("executed", self._executed_reason(served, left_out))

    # Control Release

    def is_control_enabled(self) -> bool:
        """Return whether the Area's light control switch is on.

        The switch registers itself on its Area while it is added to Home Assistant, so
        the state and its changes always come from the same, actually registered
        entity. A renamed or suffixed entity ID makes no difference.
        """
        switch = getattr(self.area, "light_control_switch", None)
        return switch is not None and switch.is_on is True

    def reset_control(self, trigger: str = "area_state_changed") -> None:
        """Reset control status."""
        self.controlling = True
        self._carried_lamps = frozenset()
        self._set_manual_override(
            False, trigger=trigger, reason_codes=["presence_cleared"]
        )
        self._attr_extra_state_attributes["controlling"] = self.controlling
        self.async_write_ha_state()
        self.logger.debug("%s: Control Reset.", self.name)

    def _set_manual_override(
        self,
        enabled: bool,
        *,
        trigger: str | None = None,
        reason_codes: list[str] | None = None,
        context: Context | None = None,
    ) -> None:
        """Set manual override state and expose it as an entity attribute.

        With a trigger, an actual start or end of the override is recorded in the Area's
        bounded decision trace (no entity or user data), so it is traceable what set it.
        """
        changed = bool(self.manual_override) != enabled
        self.manual_override = enabled
        self._attr_extra_state_attributes[ATTR_MANUAL_OVERRIDE] = enabled
        if changed and trigger is not None:
            decision = "manual_override_started" if enabled else "manual_override_ended"
            self._trace_override(trigger, decision, reason_codes or [])
            self.logger.info(
                "%s: %s (%s)", self.name, decision, ", ".join(reason_codes or [])
            )
            # Only a real start or end; the start carries the Context of the triggering
            # change, so Home Assistant shows its own attribution. Never restored at setup.
            async_log_functional(
                self.hass,
                decision,
                name=self._logbook_name(),
                entity_id=self.entity_id,
                context=context if enabled else None,
            )

    def _logbook_name(self) -> str:
        """Name of the group in the logbook: its friendly name, else the Area name."""
        state = (
            self.hass.states.get(self.entity_id)
            if self.hass is not None and self.entity_id
            else None
        )
        return str(
            (state.attributes.get("friendly_name") if state else None) or self.area.name
        )

    def _trace_group(self, **kwargs: Any) -> None:
        """Record a decision of this group in the Area trace, tagged with its category."""
        category = getattr(self, "category", None)
        if category:
            kwargs["group"] = str(category)
        self.area.trace_decision(**kwargs)

    def _trace_override(
        self, trigger: str, decision: str, reason_codes: list[str]
    ) -> None:
        self._trace_group(
            feature="light_groups",
            trigger=trigger,
            decision=decision,
            outcome="tracked",
            reason_codes=reason_codes,
            target_count=len(getattr(self, "_entity_ids", ()) or ()),
        )

    @staticmethod
    def _origin_reason(context: Context | None) -> str:
        """Classify a foreign change by what its Context proves, without identifying data.

        A user id proves a call under a Home Assistant user account (frontend, app, API
        token or voice assistant), not that a person acted. A parent id proves only that
        the Context was derived from another one (for example an automation, script or
        scene started by an event). Without either, it is not attributable: a device report, a
        physical switch, another integration, an automation without a triggering Context
        (time or sun trigger) or an own call answered after Home Assistant's context window.
        """
        if context is None:
            return "origin_unattributed"
        if context.user_id is not None:
            return "origin_user_account"
        if context.parent_id is not None:
            return "origin_parent_context"
        return "origin_unattributed"

    def handle_group_state_change_primary(self) -> None:
        """Handle group state change for primary area state events."""
        if not self._child_groups:
            return

        self.controlling = any(
            child_group.controlling for child_group in self._child_groups
        )
        self.async_write_ha_state()

    def handle_manual_group_state_change(
        self,
        new_state: str | None = None,
        own: bool = False,
        context: Context | None = None,
    ) -> bool:
        """Handle manual on/off changes common to parent and child groups.

        `own` is True when the change was caused by this group's own service call, decided
        by the call's context (not by a time window).
        """
        if own:
            self.logger.debug("%s: Group controlled by us.", self.name)
            return True
        # A user's change overtakes any automatic command that is still planned.
        self._supersede_pending()

        self.logger.debug("%s: Group controlled by something else.", self.name)

        origin = ["manual_on", self._origin_reason(context)]
        if new_state == STATE_ON:
            self._set_manual_override(
                True,
                trigger="group_state_changed",
                reason_codes=origin,
                context=context,
            )
            self.controlling = True
            return True

        if new_state == STATE_OFF and self.area.is_occupied():
            # A complete manual switch-off during occupation is a deliberate decision: the
            # override stays until CLEAR or an effective blocker ends it. Presence activity,
            # brightness and activation changes do not switch the group on again meanwhile.
            self._set_manual_override(
                True,
                trigger="group_state_changed",
                reason_codes=["manual_off", self._origin_reason(context)],
                context=context,
            )
            self.controlling = True
            return True

        return False

    def handle_group_state_change_secondary(
        self,
        new_state: str | None = None,
        own: bool = False,
        context: Context | None = None,
    ) -> None:
        """Handle group state change for secondary area state events."""
        if self.handle_manual_group_state_change(new_state, own=own, context=context):
            return

        # If it was manually controlled in a way we do not override, stop controlling.
        self.controlling = False

    @callback
    def group_state_changed(self, event: Event[Any]) -> bool:
        """Handle group state change events."""
        # The group's first available state (after Home Assistant has started) can complete
        # an open initial decision; afterwards this does nothing.
        self._apply_initial_decision()
        # If area is not occupied, ignore; a clear nobody measured is not a departure
        if not self.area.is_occupied():
            if not area_absence_unconfirmed(self.area):
                self.reset_control("group_state_changed")
        else:
            origin_event = event.context.origin_event
            # Home Assistant sets it when the event is fired, so it is always known here.
            assert origin_event is not None
            new_state = None

            if origin_event.event_type == "state_changed":
                # Skip non ON/OFF state changes
                if (
                    "old_state" not in origin_event.data
                    or not origin_event.data["old_state"]
                    or not origin_event.data["old_state"].state
                    or origin_event.data["old_state"].state
                    not in [
                        STATE_ON,
                        STATE_OFF,
                    ]
                ):
                    return False
                if (
                    "new_state" not in origin_event.data
                    or not origin_event.data["new_state"]
                    or not origin_event.data["new_state"].state
                    or origin_event.data["new_state"].state
                    not in [
                        STATE_ON,
                        STATE_OFF,
                    ]
                ):
                    return False

                # Ignore duplicate state reports (e.g. ON->ON/OFF->OFF),
                # otherwise we may incorrectly mark automation as externally controlled.
                if (
                    origin_event.data["old_state"].state
                    == origin_event.data["new_state"].state
                ):
                    return False

                # Skip restored events
                if (
                    "restored" in origin_event.data["old_state"].attributes
                    and origin_event.data["old_state"].attributes["restored"]
                ):
                    return False

                new_state = origin_event.data["new_state"].state
            else:
                # A service call (user or automation) changed the group itself. Only a
                # switch between on and off is a choice: dimming, colour and colour
                # temperature are not.
                old = event.data.get("old_state")
                group_new = event.data.get("new_state")
                if (
                    old is None
                    or group_new is None
                    or {old.state, group_new.state} != {STATE_ON, STATE_OFF}
                ):
                    return False
                new_state = group_new.state

            own = self._is_own_context(origin_event.context) or (
                origin_event.event_type == "state_changed"
                and own_reports(self.hass).is_own(origin_event)
            )
            if self.category == LightGroupCategory.ALL:
                self.handle_manual_group_state_change(
                    new_state, own=own, context=event.context
                )
                self.handle_group_state_change_primary()
            else:
                self.handle_group_state_change_secondary(
                    new_state, own=own, context=event.context
                )

        self._refresh_need()
        # Update attribute
        self._attr_extra_state_attributes["controlling"] = self.controlling
        self._attr_extra_state_attributes[ATTR_MANUAL_OVERRIDE] = self.manual_override
        self.async_write_ha_state()

        return True
