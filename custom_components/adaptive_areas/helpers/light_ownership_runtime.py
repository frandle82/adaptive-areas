"""Runtime enforcement of light ownership for stored configurations.

Product rule: a physical light is an automatically controlled member of at most one Area.
The options flow refuses new conflicts. A configuration stored before that rule can still
contain one, so the automatic paths ask this module on every command:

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
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.helpers.area_registry import async_get as areareg_async_get
from homeassistant.helpers.entity_platform import async_get_platforms
from homeassistant.helpers.entity_registry import async_get as entityreg_async_get

from custom_components.adaptive_areas.helpers.light_ownership import (
    GROUP_MEMBER_KEYS,
    OwnershipConflict,
    describe,
    expand_members,
    find_ownership_conflicts,
    group_units,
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


def _owner_details(hass, light, key, areas, members, own_key):
    """Owning group key and placeholders: the first other (Area, group) that reaches the lamp.

    The message names the group that already holds the lamp, not the one being saved.
    """
    area_registry = areareg_async_get(hass)
    for area_key, groups in areas.items():
        for group_key in GROUP_MEMBER_KEYS:
            if (area_key, group_key) == (own_key, key):
                continue
            for item in _as_list(groups.get(group_key)):
                item = str(item)
                if light == item or light in members.get(item, []):
                    area_id = area_key.split("/", 1)[-1]
                    area = area_registry.async_get_area(area_id)
                    return group_key, {
                        "light": light,
                        "area": area.name if area else area_id,
                    }
    return key, {"light": light, "area": ""}


def light_group_ownership_problem(
    hass: HomeAssistant, own_key: str, own_groups: Mapping
) -> tuple[str, str, dict[str, str]] | None:
    """Return (field key, error key, placeholders) if saving own_groups breaks ownership.

    Checks every stored Area of every Config Entry (GlobalEntry included); own_key's stored
    groups are replaced by own_groups. A group that cannot be resolved is an error, never
    conflict-free. Nothing is stored here; the caller refuses the save.
    """
    areas: dict[str, dict] = {}
    own_before: dict = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        for area_key, groups in light_group_configs_of_entry(entry).items():
            if area_key == own_key:
                own_before = groups
            else:
                areas[area_key] = groups
    areas[own_key] = {
        key: own_groups[key] for key in GROUP_MEMBER_KEYS if key in own_groups
    }

    members, unresolved, unknown = _resolve_stored(
        hass, _listed(areas) + _listed({own_key: own_before})
    )
    fallback = next(
        (key for key in GROUP_MEMBER_KEYS if key in own_groups), GROUP_MEMBER_KEYS[0]
    )
    conflicts = find_ownership_conflicts(group_units(areas), members)
    if conflicts:
        light = conflicts[0].light
        key = next(
            (
                k
                for k in GROUP_MEMBER_KEYS
                if light in _as_list(own_groups.get(k))
                or light in members.get(light, [])
            ),
            fallback,
        )
        owner, details = _owner_details(hass, light, key, areas, members, own_key)
        return key, ownership_conflict_error(owner), details
    return _unverifiable_save(
        own_before,
        areas[own_key],
        areas,
        members,
        unresolved,
        unknown,
        _group_lookup(hass),
    )


def _attributes_lookup(hass: HomeAssistant):
    def attributes_of(entity_id: str):
        state = hass.states.get(entity_id)
        return None if state is None else state.attributes

    return attributes_of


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
) -> tuple[str, str, dict[str, str]] | None:
    """Refuse newly added lamps whose ownership cannot be verified.

    A save that adds nothing is never refused, so stored entries never block independent
    edits or repairs. An added entry must resolve completely. And while any configured
    group cannot be read, nothing can be added: it may already control the new lamp.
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
    for item in _listed(areas_after):
        if hit := sorted(_reachable(item, members) & hidden):
            return added[0][0], "light_group_unresolved", {"light": hit[0], "area": ""}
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
    """Physical lights with a runtime ownership conflict. Each finding is logged once."""
    conflicts = runtime_ownership_conflicts(hass)
    for line in describe(conflicts):
        if line not in _REPORTED:
            _REPORTED.add(line)
            _LOGGER.warning(
                "Light ownership conflict, automatic control blocked: %s", line
            )
    for entity_id in _unreadable_stored_groups(hass):
        if entity_id not in _REPORTED:
            _REPORTED.add(entity_id)
            _LOGGER.warning(
                "Light ownership of group %s cannot be verified: its members are not "
                "available",
                entity_id,
            )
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
