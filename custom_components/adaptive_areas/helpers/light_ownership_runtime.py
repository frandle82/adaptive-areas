"""Shared lamps: save input check and the current runtime pause.

A physical light may belong to several Areas and several light groups; saving never refuses
that, and unreadable groups never refuse a save. The only save check left here rejects a
newly added light entity that does not exist.

Competing automatic commands to a shared lamp are not defined yet (product decision open,
see docs/DECISIONS.md). Until then the automatic paths ask this module on every command:

- A shared light is not controlled automatically.
- A light group with a shared member is paused as one unit. It is never split into its
  physical members, and no replacement call goes to its other members.

The shared lamps are computed from the current config entries and light states each time, so
a reload keeps the pause and a changed configuration lifts it without any repair step.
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
from homeassistant.helpers.entity_platform import async_get_platforms
from homeassistant.helpers.entity_registry import async_get as entityreg_async_get
from homeassistant.helpers.entity_registry import async_validate_entity_ids

from custom_components.adaptive_areas.helpers.light_ownership import (
    GROUP_MEMBER_KEYS,
    OwnershipConflict,
    describe,
    expand_members,
    find_ownership_conflicts,
    group_units,
    resolve_group_tree,
)
from custom_components.adaptive_areas.migration import is_global_entry

_LOGGER = logging.getLogger(__name__)
_REPORTED: set[str] = set()

LIGHT_SAVE_ERRORS = frozenset({"light_entity_unknown"})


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


def light_group_save_problem(
    hass: HomeAssistant, own_key: str, own_groups: Mapping
) -> tuple[str, str, dict[str, str]] | None:
    """Return (field key, error key, placeholders) if saving own_groups must be refused.

    Only input validation: a newly added light entity that neither the state machine nor
    the entity registry knows does not exist. Shared lamps, unavailable lamps and groups
    with unknown members are the user's choice and are saved. Stored entries are never
    judged again. Nothing is changed here.
    """
    stored: Mapping = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        stored = light_group_configs_of_entry(entry).get(own_key, stored)
    known = set(_listed({own_key: stored}))
    registry = entityreg_async_get(hass)
    for key in GROUP_MEMBER_KEYS:
        for item in map(str, _as_list(own_groups.get(key))):
            if (
                item.startswith(f"{LIGHT_DOMAIN}.")
                and item not in known
                and hass.states.get(item) is None
                and registry.async_get(item) is None
            ):
                return key, "light_entity_unknown", {"light": item, "area": ""}
    return None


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

    One lookup for the runtime pause and the excluded lamp check, so they never judge the
    same group differently.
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


def _listed(areas: Mapping[str, Mapping]) -> list[str]:
    """Every entity configured in any light group of the given Areas."""
    return [
        str(item)
        for groups in areas.values()
        for key in GROUP_MEMBER_KEYS
        for item in _as_list(groups.get(key))
    ]


def runtime_ownership_conflicts(hass: HomeAssistant) -> list[OwnershipConflict]:
    """Every physical light that is a member of more than one individual group now."""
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
    registry = entityreg_async_get(hass)
    is_group = _group_lookup(hass)
    _members, unresolved, _unknown = resolve_group_tree(
        _listed(areas),
        _attributes_lookup(hass),
        lambda entity_id: registry.async_get(entity_id) is not None,
        is_group,
    )
    return [entity_id for entity_id in unresolved if is_group(entity_id)]


def conflicted_lights(hass: HomeAssistant) -> frozenset[str]:
    """Physical lights whose automatic control is paused because they are shared.

    Each finding is logged once while it lasts; after it ended, a recurrence is logged
    again. Unknown members are expected for some groups and only logged for debugging.
    Logging never changes which lights are returned.
    """
    conflicts = runtime_ownership_conflicts(hass)
    lines = describe(conflicts)
    unreadable = _unreadable_stored_groups(hass)
    for line in lines:
        if line not in _REPORTED:
            _LOGGER.warning("Automatic light control paused: %s", line)
    for entity_id in unreadable:
        if entity_id not in _REPORTED:
            _LOGGER.debug("Members of light group %s are currently unknown", entity_id)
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
