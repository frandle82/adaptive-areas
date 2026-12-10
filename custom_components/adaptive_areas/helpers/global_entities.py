"""The Home Assistant entities of the Global Meta Area and the setting that provides them.

Four things are kept apart on purpose:

1. The *global settings* of the GlobalEntry (``global_options``: weather entity, lux
   sensor and the setting below).
2. The *Global Meta Area*: the virtual Area with the stable ID ``global``. It stays part
   of the runtime whatever this setting says; its configuration is never touched here.
3. The *entities of the Global Meta Area*: what its device ``adaptive_area_device_global``
   carries in Home Assistant. Only these are provided or suspended by this setting.
4. Calculations of other Areas, which never depend on these entities.

An entity group ("kind") is the feature that creates it (``feature_info.id``), so the list
offered to the user is the list of entity classes that really exist.

Suspending an entity never removes it: its registry entry (entity ID, unique ID, name,
area, customisation) stays, and only ``disabled_by`` is set to ``INTEGRATION``. A
registry entry the user disabled is never touched, and only an entry disabled by this
module is enabled again.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity_registry import RegistryEntryDisabler

from custom_components.adaptive_areas.const import (
    ADAPTIVEAREAS_UNIQUEID_PREFIX,
    CONF_GLOBAL_ENTITIES,
    CONF_GLOBAL_ENTITIES_ENABLED,
    CONF_GLOBAL_OPTIONS,
    DOMAIN,
    MetaAreaType,
)
from custom_components.adaptive_areas.helpers.entity_identity import (
    area_device_identifier,
)

if TYPE_CHECKING:
    from custom_components.adaptive_areas.base.adaptive import AdaptiveArea

_LOGGER = logging.getLogger(__name__)

GLOBAL_AREA_ID = MetaAreaType.GLOBAL.value

# Entity groups of the Global Meta Area, in the order they are offered.
KIND_PRESENCE = "presence_tracking"
KIND_AGGREGATES = "aggregates"
KIND_HEALTH = "health"
KIND_LIGHT_GROUPS = "light_groups"
KIND_CLIMATE_CONTROL = "climate_control"
KIND_COVER_GROUPS = "cover_groups"
KIND_MEDIA_PLAYER_GROUPS = "media_player_groups"
KIND_AREA_AWARE_MEDIA_PLAYER = "area_aware_media_player"

GLOBAL_ENTITY_KINDS: tuple[str, ...] = (
    KIND_PRESENCE,
    KIND_AGGREGATES,
    KIND_HEALTH,
    KIND_LIGHT_GROUPS,
    KIND_CLIMATE_CONTROL,
    KIND_COVER_GROUPS,
    KIND_MEDIA_PLAYER_GROUPS,
    KIND_AREA_AWARE_MEDIA_PLAYER,
)

# The creating feature (``feature_info.id``) of a registered entity decides its group.
# The illuminance threshold sensor belongs to the aggregates.
_KIND_OF_FEATURE: Mapping[str, str] = {
    "presence_tracking": KIND_PRESENCE,
    "aggregates": KIND_AGGREGATES,
    "threshold": KIND_AGGREGATES,
    "health": KIND_HEALTH,
    "light_groups": KIND_LIGHT_GROUPS,
    "climate_control": KIND_CLIMATE_CONTROL,
    "cover_groups": KIND_COVER_GROUPS,
    "media_player_groups": KIND_MEDIA_PLAYER_GROUPS,
    "area_aware_media_player": KIND_AREA_AWARE_MEDIA_PLAYER,
}

# The light groups and the climate switch decide from the presence of the Area; without
# the presence entity they would never have an input.
GLOBAL_ENTITY_DEPENDENCIES: Mapping[str, tuple[str, ...]] = {
    KIND_LIGHT_GROUPS: (KIND_PRESENCE,),
    KIND_CLIMATE_CONTROL: (KIND_PRESENCE,),
}


@dataclass(frozen=True)
class GlobalEntitySettings:
    """The stored setting, read tolerantly."""

    enabled: bool
    selected: tuple[str, ...] | None  # None: no stored selection, every group

    def selection(self) -> frozenset[str]:
        """Return the chosen groups, ignoring the master switch (dependencies applied)."""
        chosen = (
            set(GLOBAL_ENTITY_KINDS)
            if self.selected is None
            else {kind for kind in self.selected if kind in GLOBAL_ENTITY_KINDS}
        )
        # A group whose dependency is missing is not provided, however it got stored.
        changed = True
        while changed:
            changed = False
            for kind, needs in GLOBAL_ENTITY_DEPENDENCIES.items():
                if kind in chosen and not set(needs) <= chosen:
                    chosen.discard(kind)
                    changed = True
        return frozenset(chosen)

    def kinds(self) -> frozenset[str]:
        """Return the groups that are provided (master switch applied)."""
        return self.selection() if self.enabled else frozenset()

    def effective_selection(self) -> list[str]:
        """Return the chosen groups in display order, whatever the master switch says."""
        chosen = self.selection()
        return [kind for kind in GLOBAL_ENTITY_KINDS if kind in chosen]


def read_global_entity_settings(
    options: Mapping[str, Any] | None,
) -> GlobalEntitySettings:
    """Read the setting from ``global_options``; invalid values mean the former default."""
    options = options if isinstance(options, Mapping) else {}
    enabled = options.get(CONF_GLOBAL_ENTITIES_ENABLED, True)
    if not isinstance(enabled, bool):
        enabled = True
    raw = options.get(CONF_GLOBAL_ENTITIES)
    selected: tuple[str, ...] | None = None
    if isinstance(raw, (list, tuple)):
        selected = tuple(item for item in raw if isinstance(item, str))
    return GlobalEntitySettings(enabled, selected)


def entry_global_entity_settings(entry: ConfigEntry[Any]) -> GlobalEntitySettings:
    """Return the setting of a GlobalEntry."""
    options = entry.options.get(CONF_GLOBAL_OPTIONS)
    return read_global_entity_settings(
        options if isinstance(options, Mapping) else None
    )


def is_global_meta_area(area: AdaptiveArea) -> bool:
    """Return whether the Area is the Global Meta Area."""
    return bool(area.is_meta() and str(area.id) == GLOBAL_AREA_ID)


def area_provides(area: AdaptiveArea, kind: str) -> bool:
    """Return whether the platforms create the entities of ``kind`` for this Area.

    Every Area except the Global Meta Area always does.
    """
    if not is_global_meta_area(area):
        return True
    return kind in entry_global_entity_settings(area.hass_config).kinds()


def kind_of_unique_id(unique_id: str, domain: str, slug: str) -> str | None:
    """Return the group of a generated entity from its unique ID, or None.

    The unique ID is ``adaptive_areas_<feature>_<domain>_<slug>[_...]`` (see
    ``generated_ids``). Features whose entities the Global Meta Area never creates, and
    foreign unique IDs, have no group and are never touched.
    """
    for feature in sorted(_KIND_OF_FEATURE, key=len, reverse=True):
        if unique_id.startswith(
            f"{ADAPTIVEAREAS_UNIQUEID_PREFIX}_{feature}_{domain}_{slug}"
        ):
            return _KIND_OF_FEATURE[feature]
    return None


def _global_device_id(hass: HomeAssistant, entry: ConfigEntry[Any]) -> str | None:
    """Return the device ID of the Global Meta Area of this entry, if it exists."""
    identifier = area_device_identifier(GLOBAL_AREA_ID)
    for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id):
        if identifier in device.identifiers:
            return str(device.id)
    return None


def global_entity_entries(
    hass: HomeAssistant, entry: ConfigEntry[Any]
) -> list[tuple[er.RegistryEntry, str]]:
    """Return the registered entities of the Global Meta Area with their group."""
    device_id = _global_device_id(hass, entry)
    if device_id is None:
        return []
    registry = er.async_get(hass)
    result: list[tuple[er.RegistryEntry, str]] = []
    for reg in er.async_entries_for_config_entry(registry, entry.entry_id):
        if reg.device_id != device_id or reg.unique_id is None:
            continue
        kind = kind_of_unique_id(reg.unique_id, reg.domain, GLOBAL_AREA_ID)
        if kind is not None:
            result.append((reg, kind))
    return result


async def async_reconcile_global_entities(
    hass: HomeAssistant, entry: ConfigEntry[Any]
) -> dict[str, int]:
    """Bring the registry in line with the setting before the platforms are set up.

    - A group that is not provided: its registered entities are disabled by the
      integration (nothing is removed).
    - A group that is provided: entities this integration disabled are enabled again.
    - Entities the user disabled, and entities of other Areas, are never changed.

    Origin of a suspension: the registry itself. Only `disabled_by=INTEGRATION` is ever
    written or cleared here (USER, DEVICE and CONFIG_ENTRY are never touched). Home
    Assistant sets INTEGRATION on its own only for entities that are disabled by
    default, and no entity of this integration is (guarded by
    `test_the_integration_never_disables_an_entity_by_default`), so an INTEGRATION
    entry of a global kind is one this setting suspended. No extra persistence exists;
    a new default-disabled entity must introduce a marker first.
    No device is switched and no configuration or stored data is touched.
    """
    provided = entry_global_entity_settings(entry).kinds()
    registry = er.async_get(hass)
    suspended = resumed = 0
    for reg, kind in global_entity_entries(hass, entry):
        if kind in provided:
            if reg.disabled_by is RegistryEntryDisabler.INTEGRATION:
                registry.async_update_entity(reg.entity_id, disabled_by=None)
                resumed += 1
        elif reg.disabled_by is None:
            registry.async_update_entity(
                reg.entity_id, disabled_by=RegistryEntryDisabler.INTEGRATION
            )
            # The unload left a restored placeholder ("unavailable"); a disabled
            # entity must not keep a state. A live state is never removed here.
            state = hass.states.get(reg.entity_id)
            if state is not None and state.attributes.get("restored"):
                hass.states.async_remove(reg.entity_id)
            suspended += 1
    if suspended or resumed:
        _LOGGER.info(
            "Global entities: %d suspended, %d provided again", suspended, resumed
        )
    return {"suspended": suspended, "resumed": resumed}


def is_suspended_global_entity(hass: HomeAssistant, reg: er.RegistryEntry) -> bool:
    """Return whether the setting deliberately does not provide this registered entity.

    The cleanup of entities a setup no longer creates must keep these entries, whoever
    disabled them: a suspended group is not a removed feature.
    """
    if reg.platform != DOMAIN or reg.config_entry_id is None or reg.unique_id is None:
        return False
    entry = hass.config_entries.async_get_entry(reg.config_entry_id)
    if entry is None:
        return False
    kind = kind_of_unique_id(reg.unique_id, reg.domain, GLOBAL_AREA_ID)
    return kind is not None and kind not in entry_global_entity_settings(entry).kinds()


def validate_global_entity_options(updates: Mapping[str, Any]) -> dict[str, str]:
    """Validate the fields of the setting that the client supplied."""
    errors: dict[str, str] = {}
    if CONF_GLOBAL_ENTITIES_ENABLED in updates and not isinstance(
        updates[CONF_GLOBAL_ENTITIES_ENABLED], bool
    ):
        errors[CONF_GLOBAL_ENTITIES_ENABLED] = "Expected true or false"
    if CONF_GLOBAL_ENTITIES in updates:
        selection = updates[CONF_GLOBAL_ENTITIES]
        if not isinstance(selection, list) or not all(
            isinstance(item, str) for item in selection
        ):
            errors[CONF_GLOBAL_ENTITIES] = "Expected a list of entity groups"
        elif unknown := sorted(set(selection) - set(GLOBAL_ENTITY_KINDS)):
            errors[CONF_GLOBAL_ENTITIES] = f"Unknown entity group: {', '.join(unknown)}"
        else:
            for kind, needs in GLOBAL_ENTITY_DEPENDENCIES.items():
                if kind in selection and not set(needs) <= set(selection):
                    errors[CONF_GLOBAL_ENTITIES] = f"{kind} needs {', '.join(needs)}"
                    break
    return errors


def global_entities_overview(
    hass: HomeAssistant, entry: ConfigEntry[Any]
) -> list[dict[str, Any]]:
    """Describe every group for the panel: selected, registered and currently available.

    ``selected`` is the setting; ``available`` counts entities that currently report a
    state other than unavailable or unknown. They are not the same thing.
    """
    settings = entry_global_entity_settings(entry)
    provided = settings.kinds()
    counts: dict[str, list[int]] = {kind: [0, 0, 0] for kind in GLOBAL_ENTITY_KINDS}
    for reg, kind in global_entity_entries(hass, entry):
        counts[kind][0] += 1
        if reg.disabled_by is not None:
            counts[kind][2] += 1
            continue
        state = hass.states.get(reg.entity_id)
        if state is not None and state.state not in ("unavailable", "unknown"):
            counts[kind][1] += 1
    return [
        {
            "kind": kind,
            "selected": kind in provided,
            "registered": counts[kind][0],
            "available": counts[kind][1],
            "disabled": counts[kind][2],
            "requires": list(GLOBAL_ENTITY_DEPENDENCIES.get(kind, ())),
        }
        for kind in GLOBAL_ENTITY_KINDS
    ]
