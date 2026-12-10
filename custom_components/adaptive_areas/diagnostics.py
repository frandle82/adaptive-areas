"""Native Home Assistant diagnostics for Adaptive Areas."""

from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.loader import async_get_integration

from custom_components.adaptive_areas.base.adaptive import (
    AdaptiveArea,
)
from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    DOMAIN,
    MetaAreaType,
)
from custom_components.adaptive_areas.helpers.area import (
    generated_entities_for_area,
    get_runtime_areas_for_entry,
)
from custom_components.adaptive_areas.repairs import (
    active_issue_count,
    get_repair_summary,
)


def _enabled_features(area: AdaptiveArea) -> list[str]:
    """Return stable enabled feature IDs for legacy and current configs."""
    features = area.config.get(CONF_ENABLED_FEATURES, {})
    if isinstance(features, dict):
        return sorted(str(feature) for feature in features)
    if isinstance(features, list):
        return sorted(str(feature) for feature in features)
    return []


def _meta_type(area: AdaptiveArea) -> str | None:
    """Return a non-identifying meta classification."""
    if not area.is_meta():
        return None
    if area.floor_id:
        return MetaAreaType.FLOOR
    if area.id in {
        MetaAreaType.GLOBAL,
        MetaAreaType.INTERIOR,
        MetaAreaType.EXTERIOR,
    }:
        return str(area.id)
    return "meta"


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> dict[str, Any]:
    """Return privacy-safe config-entry diagnostics in stable sections."""
    integration = await async_get_integration(hass, DOMAIN)
    areas = get_runtime_areas_for_entry(hass, config_entry)
    area_summaries = {
        area.id: {
            "name": area.name,
            "type": _meta_type(area) if area.is_meta() else "regular",
            "enabled_features": _enabled_features(area),
            "generated_entity_count": len(generated_entities_for_area(hass, area)),
        }
        for area in sorted(areas, key=lambda item: item.id)
    }
    return {
        "integration": {
            "name": "Adaptive Areas",
            "version": integration.version,
            "config_entry_version": config_entry.version,
            "config_entry_minor_version": config_entry.minor_version,
            "loaded": config_entry.state is ConfigEntryState.LOADED,
        },
        "configuration": {
            "runtime_available": config_entry.state is ConfigEntryState.LOADED
        },
        "container": {
            "logical_area_count": len(area_summaries),
            "runtime_area_count": len(areas),
        },
        "areas": area_summaries,
        "repairs": {
            "active_issue_count": active_issue_count(hass, config_entry),
            "summary": get_repair_summary(hass, config_entry),
        },
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant, config_entry: ConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """Return config-entry diagnostics for the entry's one-to-one area device."""
    diagnostics = await async_get_config_entry_diagnostics(hass, config_entry)
    diagnostics["device"] = {"mapping": "adaptive_area_config_entry"}
    return diagnostics
