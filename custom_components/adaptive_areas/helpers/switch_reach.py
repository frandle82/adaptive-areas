"""Which switches a command to a switch actually reaches.

A member of a switch group can itself be a group. Holding a manual choice needs the
switches behind it; where those cannot be told, the caller must not guess.
"""

from __future__ import annotations

from collections.abc import Iterable

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

_GROUP_PLATFORM = "group"
_MAX_DEPTH = 16


@callback
def switch_reach(
    hass: HomeAssistant, entity_ids: Iterable[str]
) -> tuple[frozenset[str], bool]:
    """Return the reached entity IDs and whether something in them is unknown.

    A state listing members (`entity_id` of a Home Assistant group, `group_entities`
    of a device integration) is followed, nested groups included. A group without a
    member list, and a nested member without a state, make the result incomplete.
    """
    registry = er.async_get(hass)
    reached: set[str] = set()
    incomplete = False
    queue = [(entity_id, 0) for entity_id in entity_ids]
    while queue:
        entity_id, depth = queue.pop()
        if entity_id in reached:
            continue
        reached.add(entity_id)
        state = hass.states.get(entity_id)
        members = None
        if state is not None:
            members = state.attributes.get(ATTR_ENTITY_ID) or state.attributes.get(
                "group_entities"
            )
        if isinstance(members, (list, tuple)) and members:
            if depth >= _MAX_DEPTH:
                incomplete = True
            else:
                queue.extend((str(member), depth + 1) for member in members)
            continue
        entry = registry.async_get(entity_id)
        if (entry is not None and entry.platform == _GROUP_PLATFORM) or (
            depth and state is None
        ):
            incomplete = True
    return frozenset(reached), incomplete
