"""Runtime enforcement of light ownership for stored configurations.

Product rule: a physical light is an automatically controlled member of at most one Area.
Saving refuses new or worsened conflicts. A configuration stored before that rule, or
changed outside Adaptive Areas, can still contain one, so the automatic paths ask this module on every command:

- A conflicted light is never controlled automatically.
- A light group with a conflicted member is suppressed as one unit. It is never split into
  its physical members, and no replacement call goes to its other members.

The conflicts are computed from the current config entries and light states each time, so
a reload keeps the block and a corrected configuration lifts it without any repair step.
Nothing is changed in storage and no Area is preferred.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_ID,
    DOMAIN,
)
from homeassistant.components.light.const import DATA_COMPONENT as LIGHT_COMPONENT
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, CONF_ENTITIES
from homeassistant.helpers.area_registry import async_get as areareg_async_get
from homeassistant.helpers.entity_platform import async_get_platforms
from homeassistant.helpers.entity_registry import async_get as entityreg_async_get
from homeassistant.helpers.entity_registry import async_validate_entity_ids

from custom_components.adaptive_areas.helpers.light_ownership import (
    GROUP_MEMBER_KEYS,
    OwnershipConflict,
    controllable_members,
    describe,
    expand_members,
    find_ownership_conflicts,
    group_units,
    new_ownership_conflicts,
    ownership_conflict_error,
    resolve_group_tree,
)
from custom_components.adaptive_areas.migration import is_global_entry

_LOGGER = logging.getLogger(__name__)
_REPORTED: set[str] = set()


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)


def _light_groups_of(config: Mapping) -> dict:
    features = config.get(CONF_ENABLED_FEATURES) or {}
    return features.get(CONF_FEATURE_LIGHT_GROUPS) or {}


def light_group_configs_of_entry(entry) -> dict[str, dict]:
    """Light group configuration per Area key ("<entry_id>/<area_id>") of one entry.

    The GlobalEntry stores its Areas in the same CONF_AREAS mapping, so its Areas are
    included: otherwise a conflict between two stored Areas would never be seen.
    """
    areas = entry.options.get(CONF_AREAS, entry.data.get(CONF_AREAS))
    if isinstance(areas, dict):
        return {
            f"{entry.entry_id}/{area_id}": _light_groups_of(config)
            for area_id, config in areas.items()
            if isinstance(config, dict)
        }
    if is_global_entry(entry):
        return {}
    area_id = entry.data.get(CONF_ID) or entry.unique_id
    if not area_id:
        return {}
    return {
        f"{entry.entry_id}/{area_id}": _light_groups_of(entry.options)
        or _light_groups_of(entry.data)
    }


def _owner_details(
    hass: HomeAssistant, conflict: OwnershipConflict, own_key: str, saved_unit: str
) -> tuple[str, dict[str, str]]:
    """Return (owning group key, placeholders) for the message about a refused save.

    `conflict.areas` holds "<area key>#<group key>" units resolved to physical lamps, so a
    lamp reached through nested groups names its owner too. Another Area is preferred over
    another group of the saving Area.
    """

    def rank(unit: str) -> tuple[bool, str, int]:
        area_key, group_key = unit.rsplit("#", 1)
        return area_key == own_key, area_key, GROUP_MEMBER_KEYS.index(group_key)

    owner = min((unit for unit in conflict.areas if unit != saved_unit), key=rank)
    area_key, group_key = owner.rsplit("#", 1)
    area_id = area_key.split("/", 1)[-1]
    area = areareg_async_get(hass).async_get_area(area_id)
    return group_key, {
        "light": conflict.light,
        "area": area.name if area else area_id,
    }


def light_group_ownership_problem(
    hass: HomeAssistant, own_key: str, own_groups: Mapping
) -> tuple[str, str, dict[str, str]] | None:
    """Return (field key, error key, placeholders) if saving own_groups must be refused.

    Compares every stored Area of every Config Entry (GlobalEntry included) before and
    after replacing own_key's groups. Refused is only what the save changes: a new or
    worsened conflict, or newly added lamps that cannot be verified. Stored conflicts stay
    saveable and are blocked at runtime. Nothing is stored or reassigned here.
    """
    areas: dict[str, dict] = {}
    own_before: dict = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        for area_key, groups in light_group_configs_of_entry(entry).items():
            if area_key == own_key:
                own_before = groups
            else:
                areas[area_key] = groups
    stored = {**areas, own_key: own_before}
    areas[own_key] = {
        key: own_groups[key] for key in GROUP_MEMBER_KEYS if key in own_groups
    }

    members, unresolved, unknown = _resolve_stored(
        hass, _listed(areas) + _listed({own_key: own_before})
    )
    units_before = group_units(stored)
    conflicts = new_ownership_conflicts(units_before, group_units(areas), members)
    if conflicts:
        conflict = conflicts[0]
        held = {
            unit
            for unit, groups in units_before.items()
            if conflict.light in controllable_members(groups, members)
        }
        # Only the saving Area changes, so every new place of the lamp is one of its groups.
        key = next(
            key
            for key in GROUP_MEMBER_KEYS
            if f"{own_key}#{key}" in conflict.areas and f"{own_key}#{key}" not in held
        )
        owner, details = _owner_details(hass, conflict, own_key, f"{own_key}#{key}")
        return key, ownership_conflict_error(owner), details
    return _unverifiable_save(
        own_before,
        areas[own_key],
        areas,
        members,
        unresolved,
        unknown,
        _group_lookup(hass),
        lambda group_id, lamp_id: _may_contain(hass, group_id, lamp_id),
    )


def _declared_members(hass: HomeAssistant, entity_id: str) -> list[str]:
    """Return the members a group declares although its state does not list them.

    Home Assistant drops `entity_id` from the state of an unavailable group. The loaded
    group entity still declares it, and a light group helper keeps it in its stored
    options. An empty result means unknown, never "the group contains nothing".
    """
    try:
        component = hass.data.get(LIGHT_COMPONENT)
        entity = component.get_entity(entity_id) if component else None
        if entity is not None:
            listed = (entity.extra_state_attributes or {}).get(ATTR_ENTITY_ID)
        else:
            registry = entityreg_async_get(hass)
            entry = registry.async_get(entity_id)
            if entry is None or entry.platform != "group" or not entry.config_entry_id:
                return []
            helper = hass.config_entries.async_get_entry(entry.config_entry_id)
            if helper is None:
                return []
            listed = async_validate_entity_ids(
                registry, helper.options.get(CONF_ENTITIES) or []
            )
        return [str(item) for item in listed or []]
    except Exception:  # noqa: BLE001 - another integration's data: unknown, not empty
        _LOGGER.debug("Members of %s cannot be read", entity_id, exc_info=True)
        return []


def _attributes_lookup(hass: HomeAssistant):
    """Return state attributes, completed with the declared members of a group.

    One lookup for saving, runtime blocking and the excluded lamp check, so they never
    judge the same group differently.
    """
    is_group = _group_lookup(hass)

    def attributes_of(entity_id: str):
        state = hass.states.get(entity_id)
        if state is not None and ATTR_ENTITY_ID in state.attributes:
            return state.attributes
        if is_group(entity_id) and (members := _declared_members(hass, entity_id)):
            return {ATTR_ENTITY_ID: members}
        return None if state is None else state.attributes

    return attributes_of


def _may_contain(hass: HomeAssistant, group_id: str, lamp_id: str) -> bool:
    """Return whether a group with unknown members could contain this lamp.

    Only a Hue room or zone is limited by its integration: it holds lamps of its own
    bridge. Every other unreadable group could contain any lamp.
    """
    registry = entityreg_async_get(hass)
    group = registry.async_get(group_id)
    if group is None or group.platform != "hue":
        return True
    lamp = registry.async_get(lamp_id)
    return (
        lamp is not None
        and lamp.platform == "hue"
        and lamp.config_entry_id == group.config_entry_id
    )


def _group_lookup(hass: HomeAssistant):
    """Return a check for light entities that are groups, readable member list or not.

    Covers Home Assistant light groups (UI helper and YAML, also without unique_id), the
    generated Adaptive Areas groups and Hue rooms and zones. Other integrations do not mark
    their groups in a way that can be read while the member list is missing.
    """
    registry = entityreg_async_get(hass)
    loaded_groups = {
        entity_id
        for platform in async_get_platforms(hass, "group")
        if platform.domain == LIGHT_DOMAIN
        for entity_id in platform.entities
    }

    def is_group(entity_id: str) -> bool:
        entry = registry.async_get(entity_id)
        if entry is not None and (
            entry.platform in ("group", DOMAIN)
            or (
                entry.platform == "hue" and entry.translation_key == "hue_grouped_light"
            )
        ):
            return True
        return entity_id in loaded_groups

    return is_group


def _resolve_stored(hass: HomeAssistant, listed: Iterable[str]):
    """Resolve light entities with the registry: (members, unresolved, unknown)."""
    registry = entityreg_async_get(hass)
    return resolve_group_tree(
        listed,
        _attributes_lookup(hass),
        lambda entity_id: registry.async_get(entity_id) is not None,
        _group_lookup(hass),
    )


def _listed(areas: Mapping[str, Mapping]) -> list[str]:
    """Every entity configured in any light group of the given Areas."""
    return [
        str(item)
        for groups in areas.values()
        for key in GROUP_MEMBER_KEYS
        for item in _as_list(groups.get(key))
    ]


def _reachable(item: str, members: Mapping[str, list[str]]) -> set[str]:
    """Return the item and everything listed below it in the group tree."""
    seen: set[str] = set()
    queue = [item]
    while queue:
        current = queue.pop()
        if current not in seen:
            seen.add(current)
            queue.extend(members.get(current, []))
    return seen


def _unverifiable_save(
    own_before: Mapping,
    own_after: Mapping,
    areas_after: Mapping[str, Mapping],
    members: Mapping[str, list[str]],
    unresolved: list[str],
    unknown: list[str],
    is_group,
    may_contain,
) -> tuple[str, str, dict[str, str]] | None:
    """Refuse newly added lamps whose ownership cannot be verified.

    A save that adds nothing is never refused, so stored entries never block independent
    edits or repairs. An added entry must resolve completely. And while the members of a
    configured group are unknown, no lamp that it could contain can be added.
    """
    before = {
        str(item) for key in GROUP_MEMBER_KEYS for item in _as_list(own_before.get(key))
    }
    added = [
        (key, str(item))
        for key in GROUP_MEMBER_KEYS
        for item in _as_list(own_after.get(key))
        if str(item) not in before
    ]
    if not added:
        return None
    for error, bad in (
        ("light_entity_unknown", set(unknown)),
        ("light_group_unresolved", set(unresolved)),
    ):
        for key, item in added:
            if hit := sorted(_reachable(item, members) & bad):
                return key, error, {"light": hit[0], "area": ""}
    hidden = {entity_id for entity_id in unresolved if is_group(entity_id)}
    new_lamps = expand_members([item for _key, item in added], members)
    for item in _listed(areas_after):
        for group_id in sorted(_reachable(item, members) & hidden):
            if any(may_contain(group_id, lamp) for lamp in new_lamps):
                details = {"light": group_id, "area": ""}
                return added[0][0], "light_group_unresolved", details
    return None


def runtime_ownership_conflicts(hass: HomeAssistant) -> list[OwnershipConflict]:
    """Every physical light that is an automatic member of more than one Area now."""
    areas: dict[str, dict] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        areas.update(light_group_configs_of_entry(entry))
    listed = sorted(
        {
            str(item)
            for groups in areas.values()
            for key in GROUP_MEMBER_KEYS
            for item in _as_list(groups.get(key))
        }
    )
    members, _unresolved, _unknown = resolve_group_tree(
        listed, _attributes_lookup(hass), lambda _entity_id: False
    )
    return find_ownership_conflicts(group_units(areas), members)


def excluded_members_by_group(
    hass: HomeAssistant, configured: Iterable[str], excluded: Iterable[str]
) -> dict[str, list[str]]:
    """Map each configured member to the excluded lamps that switching it would also switch.

    A native light group switches all its members, nested ones included. A group whose
    expansion contains an excluded lamp is therefore never switched automatically as a
    whole; the excluded lamp is never switched through it. Pure lamps are never listed.
    """
    excluded_set = set(excluded)
    if not excluded_set:
        return {}
    items = sorted({str(item) for item in configured})
    members, _unresolved, _unknown = resolve_group_tree(
        items, _attributes_lookup(hass), lambda _entity_id: False
    )
    result: dict[str, list[str]] = {}
    for item in items:
        hit = sorted(expand_members([item], members) & excluded_set)
        if hit:
            result[item] = hit
    return result


def _unreadable_stored_groups(hass: HomeAssistant) -> list[str]:
    """Return configured light groups whose members cannot be read now."""
    areas: dict[str, dict] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        areas.update(light_group_configs_of_entry(entry))
    _members, unresolved, _unknown = _resolve_stored(hass, _listed(areas))
    is_group = _group_lookup(hass)
    return [entity_id for entity_id in unresolved if is_group(entity_id)]


def conflicted_lights(hass: HomeAssistant) -> frozenset[str]:
    """Physical lights with a runtime ownership conflict.

    Each finding is logged once while it lasts; after it was resolved, a recurrence is
    logged again. Logging never changes which lights are returned.
    """
    conflicts = runtime_ownership_conflicts(hass)
    lines = describe(conflicts)
    unreadable = _unreadable_stored_groups(hass)
    for line in lines:
        if line not in _REPORTED:
            _LOGGER.warning(
                "Light ownership conflict, automatic control blocked: %s", line
            )
    for entity_id in unreadable:
        if entity_id not in _REPORTED:
            _LOGGER.warning(
                "Light ownership of group %s cannot be verified: its members are "
                "unknown",
                entity_id,
            )
    _REPORTED.clear()
    _REPORTED.update(lines, unreadable)
    return frozenset(conflict.light for conflict in conflicts)


def group_is_blocked(
    hass: HomeAssistant,
    group_entity_id: str,
    configured: Iterable[str],
) -> bool:
    """Return whether the light group has at least one conflicted member.

    A conflicted group is one indivisible unit: the whole automatic group action is
    suppressed, never split into its physical members.
    """
    conflicted = conflicted_lights(hass)
    if not conflicted:
        return False
    members, _unresolved, _unknown = resolve_group_tree(
        [group_entity_id], _attributes_lookup(hass), lambda _entity_id: False
    )
    # An unresolved group has no known physical members; only its configured members count.
    physical = (
        expand_members([group_entity_id], members)
        if group_entity_id in members
        else frozenset()
    )
    return bool(conflicted & (physical | set(configured)))
