"""Light group membership at runtime: save input check, member resolution, exclusions.

A physical light may belong to several Areas and light groups; saving never refuses that,
and unreadable groups never refuse a save. Competing automatic commands are coordinated per
command in light.py. Nothing here changes stored configuration.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    CONF_EXCLUDE_ENTITIES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_ID,
    DOMAIN,
)
from homeassistant.components.light.const import DATA_COMPONENT as LIGHT_COMPONENT
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, ATTR_GROUP_ENTITIES, CONF_ENTITIES
from homeassistant.helpers.entity_platform import async_get_platforms
from homeassistant.helpers.entity_registry import async_get as entityreg_async_get
from homeassistant.helpers.entity_registry import async_validate_entity_ids
from homeassistant.helpers.group import IntegrationSpecificGroup, get_group_entities

from custom_components.adaptive_areas.helpers.light_ownership import (
    GROUP_MEMBER_KEYS,
    expand_members,
    resolve_group_tree,
)
from custom_components.adaptive_areas.global_entry import is_global_entry

_LOGGER = logging.getLogger(__name__)
LIGHT_SAVE_ERRORS = frozenset({"light_entity_unknown", "light_excluded_member"})
# State attributes of integrations that mark a group without listing its members.
GROUP_MARKERS = ("is_deconz_group", "is_hue_group")


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)


def _light_groups_of(config: Mapping[str, Any]) -> dict[str, Any]:
    features = config.get(CONF_ENABLED_FEATURES) or {}
    return features.get(CONF_FEATURE_LIGHT_GROUPS) or {}


def light_group_configs_of_entry(entry: ConfigEntry[Any]) -> dict[str, dict[str, Any]]:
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
    hass: HomeAssistant, own_key: str, own_groups: Mapping[str, Any]
) -> tuple[str, str, dict[str, str]] | None:
    """Return (field key, error key, placeholders) if saving own_groups must be refused.

    Only input validation: a newly added light entity that neither the state machine nor
    the entity registry knows does not exist. Shared lamps, unavailable lamps and groups
    with unknown members are the user's choice and are saved. Stored entries are never
    judged again. Nothing is changed here.
    """
    stored: Mapping[str, Any] = {}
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


def _attributes_lookup(
    hass: HomeAssistant,
) -> Callable[[str], Mapping[str, Any] | None]:
    """Return state attributes, completed with the declared members of a group.

    One lookup for shared lamps and the excluded lamp check, so they never judge the same
    group differently.
    """
    is_group = _group_lookup(hass)

    def attributes_of(entity_id: str) -> Mapping[str, Any] | None:
        state = hass.states.get(entity_id)
        if state is not None and ATTR_ENTITY_ID in state.attributes:
            return state.attributes
        if is_group(entity_id) and (members := _declared_members(hass, entity_id)):
            return {ATTR_ENTITY_ID: members}
        return None if state is None else state.attributes

    return attributes_of


def _group_lookup(hass: HomeAssistant) -> Callable[[str], bool]:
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


def _listed(areas: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Every entity configured in any light group of the given Areas."""
    return [
        str(item)
        for groups in areas.values()
        for key in GROUP_MEMBER_KEYS
        for item in _as_list(groups.get(key))
    ]


def excluded_group_hits(
    hass: HomeAssistant, config: Mapping[str, Any]
) -> set[tuple[str, str]]:
    """Return (group member, excluded lamp) pairs of one Area configuration."""
    groups = _light_groups_of(config)
    members = [
        str(item) for key in GROUP_MEMBER_KEYS for item in _as_list(groups.get(key))
    ]
    blocked = excluded_members_by_group(
        hass, members, config.get(CONF_EXCLUDE_ENTITIES) or []
    )
    return {(member, lamp) for member, lamps in blocked.items() for lamp in lamps}


def new_excluded_hit(
    hass: HomeAssistant,
    config: Mapping[str, Any],
    before: Mapping[str, Any] | None,
) -> tuple[str, list[str]] | None:
    """Return (member, excluded lamps) that a save newly introduces, if any.

    Stored cases never block other changes; the runtime keeps such a member uncontrolled.
    Unknown members are no hit.
    """
    known = excluded_group_hits(hass, before) if before is not None else set()
    new = excluded_group_hits(hass, config) - known
    if not new:
        return None
    member = min(new)[0]
    return member, sorted(lamp for item, lamp in new if item == member)


def physical_lamps(hass: HomeAssistant, configured: Iterable[str]) -> frozenset[str]:
    """Return the physical lamps behind the configured entries, nested groups included.

    A group whose members are unknown counts as one entry of its own.
    """
    items = sorted({str(item) for item in configured})
    members, _unresolved, _unknown = resolve_group_tree(
        items, _attributes_lookup(hass), lambda _entity_id: False
    )
    return expand_members(items, members)


@dataclass(frozen=True, slots=True)
class LampResolution:
    """What a set of light entries resolves to, and what could not be resolved."""

    lamps: frozenset[str]  # physical lamps (an unreadable group counts as itself)
    doubtful: frozenset[
        str
    ]  # entries whose members are unknown: never switched as a group
    groups: frozenset[str]  # every group that was walked, to watch its membership


def resolve_lamps(hass: HomeAssistant, configured: Iterable[str]) -> LampResolution:
    """Resolve entries like `physical_lamps`, and report what stayed unclear.

    A group that cannot be read, or whose walk hit the bound, is `doubtful`: unknown
    membership is never treated as conflict-free, so the hierarchy never switches it.
    """
    items = sorted({str(item) for item in configured})
    members, unresolved, unknown = resolve_group_tree(
        items, _attributes_lookup(hass), lambda _entity_id: False
    )
    lamps = expand_members(items, members)
    return LampResolution(
        lamps=lamps,
        doubtful=frozenset(unresolved) | frozenset(unknown),
        groups=frozenset(members),
    )


@dataclass(frozen=True, slots=True)
class SwitchReach:
    """What one light action on some entries reaches, as far as Home Assistant tells."""

    lamps: frozenset[str]  # physical lamps (an unreadable group counts as itself)
    complete: bool  # False: a recognised group does not tell all its members


def switch_reach(hass: HomeAssistant, configured: Iterable[str]) -> SwitchReach:
    """Resolve entries for manual switching and its shared lamp notice.

    Unlike `physical_lamps` this also reads what Home Assistant's group entities declare
    in `group_entities` (for example ZHA groups and MQTT groups with `group`), and it
    reports recognised groups whose members are not all known. A group that nothing marks
    as one cannot be told apart from a lamp. The automatic control does not use this.
    """
    base = _attributes_lookup(hass)
    is_group = _group_lookup(hass)
    declared = get_group_entities(hass)
    registry = entityreg_async_get(hass)
    partial: set[str] = set()

    def enabled_entry(entity_id: str) -> bool:
        entry = registry.async_get(entity_id)
        # A disabled entity cannot be switched, so it cannot switch other lamps.
        return entry is not None and not entry.disabled

    def attributes_of(entity_id: str) -> Mapping[str, Any] | None:
        attributes = base(entity_id)
        state = hass.states.get(entity_id)
        entry = registry.async_get(entity_id)
        if attributes is None or (entry is not None and entry.disabled):
            return attributes
        listed = [str(item) for item in _as_list(attributes.get(ATTR_ENTITY_ID))]
        if state is not None:
            listed += map(str, _as_list(state.attributes.get(ATTR_GROUP_ENTITIES)))
        entity = declared.get(entity_id)
        grouped = entity.group if entity is not None else None
        if isinstance(grouped, IntegrationSpecificGroup) and len(
            grouped.member_entity_ids
        ) < len(set(grouped.member_unique_ids)):
            partial.add(entity_id)
        recognised = (
            ATTR_ENTITY_ID in attributes
            or entity is not None
            or is_group(entity_id)
            or (
                state is not None
                and (
                    ATTR_GROUP_ENTITIES in state.attributes
                    or any(state.attributes.get(mark) is True for mark in GROUP_MARKERS)
                )
            )
        )
        if not recognised:
            return attributes
        if not listed:
            partial.add(entity_id)
            return attributes
        return {ATTR_ENTITY_ID: listed}

    items = sorted({str(item) for item in configured})
    members, unresolved, _unknown = resolve_group_tree(
        items, attributes_of, enabled_entry
    )
    return SwitchReach(
        lamps=expand_members(items, members),
        complete=not (unresolved or partial),
    )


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
