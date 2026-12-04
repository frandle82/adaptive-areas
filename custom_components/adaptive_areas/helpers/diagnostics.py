"""Privacy helpers for Adaptive Areas diagnostics and functional logbook entries."""

import logging
from typing import Any

from homeassistant.const import ATTR_DEVICE_CLASS, STATE_ON
from homeassistant.core import Context, HomeAssistant, callback

_LOGGER = logging.getLogger(__name__)

# Flattened dashboard texts in the system language, loaded once at setup (executor).
LOGBOOK_TEXTS = "adaptive_areas_logbook_texts"
_LOGBOOK_PREFIX = "component.adaptive_areas.dashboard.logbook."
# English fallback when the texts are not loaded or a key is missing.
_LOGBOOK_FALLBACK = {
    "light_turn_on_failed": "Automatic switch-on of the light group failed",
    "light_turn_off_failed": "Automatic switch-off of the light group failed",
    "climate_preset_failed": "Climate control could not set the preset {preset}",
    "climate_profile_failed": "Climate control could not apply the setting {setting}",
    "manual_override_started": "Manual override started",
    "manual_override_ended": "Manual override ended",
}


@callback
def async_log_functional(
    hass: HomeAssistant,
    key: str,
    *,
    name: str,
    entity_id: str | None = None,
    context: Context | None = None,
    **values: str,
) -> None:
    """Write one functional entry to the native logbook with ``logbook.log``.

    Nothing happens when the logbook is not loaded. The call is not blocking and never
    raises: logging must not influence the control. Technical exceptions stay in the
    system log of the caller; the entry contains no exception text or personal data.
    """
    if hass is None or not hass.services.has_service("logbook", "log"):
        return
    template = (hass.data.get(LOGBOOK_TEXTS) or {}).get(
        _LOGBOOK_PREFIX + key
    ) or _LOGBOOK_FALLBACK[key]
    try:
        message = template.format(**values)
    except KeyError, IndexError, ValueError:
        message = _LOGBOOK_FALLBACK[key].format(**values)
    data = {"name": name, "message": message}
    if entity_id:
        data["entity_id"] = entity_id
    hass.async_create_task(
        _async_send_logbook(hass, data, context),
        "adaptive_areas logbook entry",
        eager_start=True,
    )


async def _async_send_logbook(
    hass: HomeAssistant, data: dict[str, str], context: Context | None
) -> None:
    try:
        await hass.services.async_call(
            "logbook", "log", data, blocking=False, context=context
        )
    except Exception:  # noqa: BLE001 - logging never influences the control
        _LOGGER.debug("Adaptive Areas: logbook entry not written", exc_info=True)


def safe_entity_descriptor(hass: HomeAssistant, entity_id: str) -> dict[str, Any]:
    """Describe an entity without exposing its object ID or state payload."""
    domain = entity_id.partition(".")[0]
    state = hass.states.get(entity_id)
    return {
        "reference": f"{domain}.<redacted>",
        "domain": domain,
        "device_class": state.attributes.get(ATTR_DEVICE_CLASS) if state else None,
        "active": bool(state and state.state == STATE_ON),
        "available": state is not None and state.state != "unavailable",
    }
