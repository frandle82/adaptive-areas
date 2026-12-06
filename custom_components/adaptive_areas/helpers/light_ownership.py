"""Light group membership: resolve configured entries to physical lamps.

A physical light may belong to several Areas and groups. Three layers are kept apart and
must never be treated as identical:

1. Home Assistant area: the registry area of an entity or device (informational here).
2. `include_entities`: entities an Area takes into its scope. Being in scope is not
   being a controllable group member.
3. Automatic light group membership: `overhead_lights`, `sleep_lights`, `accent_lights`,
   `task_lights`. A group entity (`light.group`) is resolved to its physical members.

The functions are pure: they read a snapshot and change nothing.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from custom_components.adaptive_areas.const import (
    CONF_ACCENT_LIGHTS,
    CONF_OVERHEAD_LIGHTS,
    CONF_SLEEP_LIGHTS,
    CONF_TASK_LIGHTS,
)

GROUP_MEMBER_KEYS = (
    CONF_OVERHEAD_LIGHTS,
    CONF_SLEEP_LIGHTS,
    CONF_ACCENT_LIGHTS,
    CONF_TASK_LIGHTS,
)
LIGHT_PREFIX = "light."


MAX_GROUP_NODES = 500
MAX_GROUP_DEPTH = 16


def expand_members(
    entity_ids: Iterable[str],
    group_members: Mapping[str, Iterable[str]],
) -> frozenset[str]:
    """Resolve light groups to physical light members, nested groups included.

    `group_members` maps a light group entity id to its direct members. Cycles are cut by
    a visited set; recursion depth is capped at MAX_GROUP_DEPTH. A light that is not a
    known group is a physical light. Non-light entries are ignored.
    """
    resolved: set[str] = set()
    visited: set[str] = set()

    def walk(entity_id: str, depth: int) -> None:
        if not entity_id.startswith(LIGHT_PREFIX) or entity_id in visited:
            return
        visited.add(entity_id)
        members = group_members.get(entity_id)
        if members is None or depth >= MAX_GROUP_DEPTH:
            resolved.add(entity_id)
            return
        for member in members:
            walk(member, depth + 1)

    for entity_id in entity_ids:
        walk(entity_id, 0)
    return frozenset(resolved)


def resolve_group_tree(
    entity_ids: Iterable[str],
    attributes_of: Callable[[str], Mapping[str, Any] | None],
    is_registry_known: Callable[[str], bool],
) -> tuple[dict[str, list[str]], list[str], list[str]]:
    """Walk light groups breadth-first from the given ids, nested groups included.

    Returns (members per reached group, unresolved group members, unknown entity ids).
    - A light state without `entity_id` is a physical light (any state, also unavailable or
      unknown).
    - A light state with `entity_id` is a group; its members are walked.
    - No state but known in the registry: unresolved (cannot tell what it contains).
    - No state and not in the registry: unknown entity.
    The walk is bounded by MAX_GROUP_NODES and cycle-safe. A hit on the bound is reported
    as unresolved, never as conflict-free.
    """
    members: dict[str, list[str]] = {}
    unresolved: set[str] = set()
    unknown: set[str] = set()
    queue = deque(sorted({e for e in entity_ids if e.startswith(LIGHT_PREFIX)}))
    seen: set[str] = set()
    while queue:
        if len(seen) >= MAX_GROUP_NODES:
            unresolved.update(queue)
            break
        entity_id = queue.popleft()
        if entity_id in seen:
            continue
        seen.add(entity_id)
        attributes = attributes_of(entity_id)
        if attributes is None:
            (unresolved if is_registry_known(entity_id) else unknown).add(entity_id)
            continue
        if "entity_id" in attributes:
            listed = attributes.get("entity_id") or []
            if isinstance(listed, str):
                listed = [listed]
            direct = [
                str(item) for item in listed if str(item).startswith(LIGHT_PREFIX)
            ]
            members[entity_id] = direct
            queue.extend(direct)
    return members, sorted(unresolved), sorted(unknown)
