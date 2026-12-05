"""First come, first served for physical lamps that several light groups switch.

A light group registers its need when its automatic ON is executed and releases it when its
own automation no longer needs the lamps. Per physical lamp the Areas with a need form a
queue in the order of acquisition: the first one has priority, the others wait. Releasing
the priority hands it to the next Area; nothing is sent or replayed by that.

An Area keeps its place while any of its groups needs the lamp. The state is volatile and
lives on the event loop only: nothing is stored, and a restart starts without it. Needs
registered by initial (start or reload) decisions have no real order, so they are ordered
by Area id until a live need or a release follows.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from custom_components.adaptive_areas.const import LIGHT_GROUP_CATEGORIES

# (Area id, light group category)
GroupKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class LampClaim:
    """Who may switch one physical lamp now, and who waits for it."""

    lamp: str
    area_id: str
    group: str
    waiting: tuple[str, ...]


class LampPriority:
    """The needs of all light groups and the resulting order per physical lamp."""

    def __init__(self, lamps_of: Callable[[GroupKey], Iterable[str]]) -> None:
        """Take the lookup of the physical lamps a group switches now."""
        self._lamps_of = lamps_of
        self._needs: dict[GroupKey, bool] = {}  # value: from an initial decision
        self._queues: dict[str, list[str]] = {}
        self._restored: set[tuple[str, str]] = set()  # (lamp, Area id)

    def request(self, key: GroupKey, *, restored: bool = False) -> bool:
        """Register the need of one group; return whether it is new."""
        new = key not in self._needs
        if new:
            self._needs[key] = restored
        self._sync()
        return new

    def needs(self, key: GroupKey) -> bool:
        """Whether this group has a need registered."""
        return key in self._needs

    def release(self, key: GroupKey) -> bool:
        """Drop the need of one group; return whether there was one.

        A release is real history: the order of the lamps involved is no longer rearranged
        by later initial decisions.
        """
        if self._needs.pop(key, None) is None:
            return False
        lamps = set(self._lamps_of(key))
        self._restored = {
            (lamp, area) for lamp, area in self._restored if lamp not in lamps
        }
        self._sync()
        return True

    def owners(self) -> dict[str, str]:
        """Return the Area with priority of every lamp that any group needs now."""
        self._sync()
        return {lamp: queue[0] for lamp, queue in self._queues.items()}

    def claim(self, lamp: str) -> LampClaim | None:
        """Return the priority of one lamp with its controlling group and waiting Areas.

        The controlling group is the first needing group of the owning Area in the order
        overhead, sleep, accent, task. Automatic commands carry no settings, so groups of
        one Area never compete: the lamp stays on while any of them needs it.
        """
        area_id = self.owners().get(lamp)
        if area_id is None:
            return None
        categories = [
            category
            for (area, category) in self._needs
            if area == area_id and lamp in self._lamps_of((area, category))
        ]
        group = min(categories, key=LIGHT_GROUP_CATEGORIES.index)
        return LampClaim(lamp, area_id, group, tuple(self._queues[lamp][1:]))

    def _sync(self) -> None:
        """Rebuild the queues; Areas that still need a lamp keep their order."""
        wanted: dict[str, dict[str, bool]] = {}
        for key, restored in self._needs.items():
            for lamp in self._lamps_of(key):
                areas = wanted.setdefault(lamp, {})
                areas[key[0]] = areas.get(key[0], True) and restored
        queues: dict[str, list[str]] = {}
        for lamp, areas in wanted.items():
            queue = [area for area in self._queues.get(lamp, []) if area in areas]
            for area, restored in areas.items():
                if area in queue:
                    continue
                only_restored = all((lamp, other) in self._restored for other in queue)
                queue.append(area)
                if restored:
                    self._restored.add((lamp, area))
                    if only_restored:
                        queue.sort()
            queues[lamp] = queue
        self._queues = queues
        self._restored = {
            (lamp, area)
            for lamp, area in self._restored
            if area in queues.get(lamp, [])
        }
