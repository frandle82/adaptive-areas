"""Climate profiles: one decision and one validation for runtime, diagnostics and saves.

Stored model (additive to the preset assignments, which stay the only preset source):

* ``preset_<state>``: preset name, empty means no preset.
* ``profile_<state>`` (optional): ``type`` is ``keep`` or ``custom``. Without a ``type`` the
  preset assignment decides; stored individual values are then inactive but kept.

Temperatures are stored with the unit they were entered in (``temperature_unit``) and are
converted to Home Assistant's unit exactly once, where they are used. Home Assistant's
climate state attributes and service arguments are both in that unit.

Everything here is pure: no service call, no state write.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import State
from homeassistant.util.unit_conversion import TemperatureConverter

from custom_components.adaptive_areas.const import AreaStates

PROFILE_NONE = "none"
PROFILE_PRESET = "preset"
PROFILE_KEEP = "keep"
PROFILE_CUSTOM = "custom"

# Evaluation order: a vacated Area ends the selection, then the first active state with a
# profile of its own wins.
CLIMATE_STATES: tuple[AreaStates, ...] = (
    AreaStates.CLEAR,
    AreaStates.SLEEP,
    AreaStates.EXTENDED,
    AreaStates.OCCUPIED,
)

# Execution order of the native settings; "preset" is only used by preset profiles.
SETTING_ORDER: tuple[str, ...] = (
    "preset",
    "hvac_mode",
    "temperature",
    "target_temp_range",
    "fan_mode",
    "humidity",
    "swing_mode",
    "swing_horizontal_mode",
)

# Modes that regulate one target; a stored range is inactive for them.
_SINGLE_TARGET_MODES = (HVACMode.HEAT, HVACMode.COOL, HVACMode.DRY, HVACMode.FAN_ONLY)
_MODE_LISTS = {
    "fan_mode": "fan_modes",
    "swing_mode": "swing_modes",
    "swing_horizontal_mode": "swing_horizontal_modes",
}
# Attribute temperatures are rounded to the entity precision (at most 0.5).
_TOLERANCE = 0.05


def profile_key(state: str) -> str:
    """Return the configuration key of the profile of one Area state."""
    return f"profile_{state}"


@dataclass(frozen=True)
class ClimateProfile:
    """The climate profile of one Area state."""

    control_type: str
    preset: str = ""
    settings: Mapping[str, Any] = field(default_factory=dict)


def build_profile(
    preset: str | None, stored: Mapping[str, Any] | None
) -> ClimateProfile:
    """Combine a preset assignment and the optional stored profile."""
    stored = stored or {}
    control_type = stored.get("type")
    if control_type in (PROFILE_KEEP, PROFILE_CUSTOM):
        return ClimateProfile(control_type, preset or "", stored)
    if preset:
        return ClimateProfile(PROFILE_PRESET, preset)
    return ClimateProfile(PROFILE_NONE)


@dataclass(frozen=True)
class ClimateDecision:
    """The effective climate profile of an Area at one moment.

    ``reason`` is ``selected``, ``keep``, ``not_configured``, ``occupancy_pending``,
    ``presence_unknown`` or ``control_disabled``.
    """

    reason: str
    state: AreaStates | None = None
    profile: ClimateProfile | None = None


def decide(
    profiles: Mapping[str, ClimateProfile],
    has_state: Callable[[str], bool],
    occupancy_met: Callable[[], bool],
) -> ClimateDecision:
    """Select the effective profile; the only decision for execution and diagnostics."""
    if not has_state(AreaStates.CLEAR) and not has_state(AreaStates.OCCUPIED):
        return ClimateDecision("presence_unknown")

    def _selected(state: AreaStates) -> ClimateDecision:
        profile = profiles[state]
        reason = "keep" if profile.control_type == PROFILE_KEEP else "selected"
        return ClimateDecision(reason, state, profile)

    if has_state(AreaStates.CLEAR):
        if profiles[AreaStates.CLEAR].control_type == PROFILE_NONE:
            return ClimateDecision("not_configured", AreaStates.CLEAR)
        return _selected(AreaStates.CLEAR)

    pending = False
    for state in CLIMATE_STATES[1:]:
        if not has_state(state):
            continue
        if state == AreaStates.OCCUPIED and not occupancy_met():
            pending = True
            continue
        if profiles[state].control_type != PROFILE_NONE:
            return _selected(state)
    return ClimateDecision("occupancy_pending" if pending else "not_configured")


def _temperature(settings: Mapping[str, Any], key: str, unit: str) -> float | None:
    """Return a stored temperature in the given unit."""
    value = settings.get(key)
    if value is None:
        return None
    stored_unit = settings.get("temperature_unit") or unit
    if stored_unit == unit:
        return float(value)
    return round(TemperatureConverter.convert(float(value), stored_unit, unit), 2)


def wanted_settings(profile: ClimateProfile, unit: str) -> dict[str, Any]:
    """Return the settings a profile asks for, in Home Assistant's temperature unit.

    An empty result means: no command. Switching off ignores every other stored value.
    """
    if profile.control_type == PROFILE_PRESET:
        return {"preset": profile.preset}
    if profile.control_type != PROFILE_CUSTOM:
        return {}
    settings = profile.settings
    mode = settings.get("hvac_mode") or None
    if mode == HVACMode.OFF:
        return {"hvac_mode": str(HVACMode.OFF)}

    wanted: dict[str, Any] = {}
    if mode:
        wanted["hvac_mode"] = mode
    single = _temperature(settings, "temperature", unit)
    low = _temperature(settings, "target_temp_low", unit)
    high = _temperature(settings, "target_temp_high", unit)
    has_range = low is not None and high is not None
    if mode in _SINGLE_TARGET_MODES:
        has_range = False
    elif mode == HVACMode.HEAT_COOL and has_range:
        single = None
    if single is not None:
        wanted["temperature"] = single
    elif has_range:
        wanted["target_temp_range"] = (low, high)
    for key in ("fan_mode", "humidity", "swing_mode", "swing_horizontal_mode"):
        if settings.get(key) not in (None, ""):
            wanted[key] = settings[key]
    return wanted


def action_identity(profile: ClimateProfile, unit: str) -> tuple[tuple[str, Any], ...]:
    """Identify a profile by what it does, independent of the Area state naming it."""
    wanted = wanted_settings(profile, unit)
    return tuple((key, wanted[key]) for key in SETTING_ORDER if key in wanted)


def is_available(state: State | None) -> bool:
    """Return whether a climate entity can be commanded."""
    return state is not None and state.state not in (
        STATE_UNAVAILABLE,
        STATE_UNKNOWN,
    )


def _out_of_range(value: float, attributes: Mapping[str, Any], kind: str) -> bool:
    minimum, maximum = attributes.get(f"min_{kind}"), attributes.get(f"max_{kind}")
    return (minimum is not None and value < minimum - _TOLERANCE) or (
        maximum is not None and value > maximum + _TOLERANCE
    )


def unsupported_settings(
    wanted: Mapping[str, Any], state: State
) -> list[tuple[str, str]]:
    """Return (setting, problem) pairs the entity cannot take right now.

    Problems are ``unsupported`` and ``out_of_range``. Some integrations offer other
    target temperature features per HVAC mode: while a profile changes the mode, a
    missing temperature feature is accepted if the other one is offered, and it is
    checked again after the mode change.
    """
    attributes = state.attributes
    features = int(attributes.get("supported_features") or 0)
    modes = attributes.get("hvac_modes") or []
    changes_mode = "hvac_mode" in wanted and state.state != wanted["hvac_mode"]
    any_target = features & (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
    )
    problems: list[tuple[str, str]] = []

    for key, value in wanted.items():
        problem = None
        if key == "preset":
            if value not in (attributes.get("preset_modes") or []):
                problem = "unsupported"
        elif key == "hvac_mode":
            if value not in modes and not (
                value == HVACMode.OFF and features & ClimateEntityFeature.TURN_OFF
            ):
                problem = "unsupported"
        elif key in ("temperature", "target_temp_range"):
            needed = (
                ClimateEntityFeature.TARGET_TEMPERATURE
                if key == "temperature"
                else ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
            )
            values = (value,) if key == "temperature" else value
            if not features & needed and not (changes_mode and any_target):
                problem = "unsupported"
            elif any(_out_of_range(item, attributes, "temp") for item in values):
                problem = "out_of_range"
        elif key == "humidity":
            if not features & ClimateEntityFeature.TARGET_HUMIDITY:
                problem = "unsupported"
            elif _out_of_range(value, attributes, "humidity"):
                problem = "out_of_range"
        elif value not in (attributes.get(_MODE_LISTS[key]) or []):
            problem = "unsupported"
        if problem:
            problems.append((key, problem))
    return problems


def pending_settings(
    wanted: Mapping[str, Any], state: State, *, resend: bool = False
) -> list[tuple[str, Any]]:
    """Return the settings that still need a command, in execution order.

    After an HVAC mode change the device may use other values per mode, so every further
    setting is then sent. With ``resend`` the reported state is not trusted at all and
    every setting is returned.
    """
    attributes = state.attributes
    mode_changes = "hvac_mode" in wanted and state.state != wanted["hvac_mode"]

    def _same(current: Any, target: float) -> bool:
        return current is not None and abs(float(current) - target) < _TOLERANCE

    def _satisfied(key: str, value: Any) -> bool:
        if resend:
            return False
        if key == "hvac_mode":
            return not mode_changes
        if mode_changes:
            return False
        if key == "preset":
            return bool(attributes.get("preset_mode") == value)
        if key == "temperature":
            return _same(attributes.get("temperature"), value)
        if key == "target_temp_range":
            return _same(attributes.get("target_temp_low"), value[0]) and _same(
                attributes.get("target_temp_high"), value[1]
            )
        if key == "humidity":
            return _same(attributes.get("humidity"), value)
        return bool(attributes.get(key) == value)

    return [
        (key, wanted[key])
        for key in SETTING_ORDER
        if key in wanted and not _satisfied(key, wanted[key])
    ]


def _off_step(value: float, step: float, minimum: float | None) -> bool:
    """Return whether a value is on neither of the two usual step grids."""
    anchors = [0.0] if minimum is None else [0.0, float(minimum)]
    return all(
        abs((value - anchor) / step - round((value - anchor) / step)) > 0.001
        for anchor in anchors
    )


def profile_save_error(
    stored: Mapping[str, Any], state: State | None, unit: str
) -> str | None:
    """Return the error key of a new or changed individual profile, or None.

    Only the values the profile would use are checked; inactive values are kept as they
    are. An unavailable entity limits the check to the values themselves.
    """
    if stored.get("type") != PROFILE_CUSTOM:
        return None
    mode = stored.get("hvac_mode") or None
    if mode == HVACMode.OFF:
        range_relevant = False
    else:
        range_relevant = mode not in _SINGLE_TARGET_MODES
    low, high = stored.get("target_temp_low"), stored.get("target_temp_high")
    if range_relevant:
        if (low is None) != (high is None):
            return "climate_profile_range_incomplete"
        if low is not None and high is not None:
            if low >= high:
                return "climate_profile_range_order"
            if stored.get("temperature") is not None and mode != HVACMode.HEAT_COOL:
                return "climate_profile_temperature_conflict"

    if state is None or not is_available(state):
        return None
    wanted = wanted_settings(ClimateProfile(PROFILE_CUSTOM, settings=stored), unit)
    if problems := unsupported_settings(wanted, state):
        return f"climate_profile_{problems[0][1]}"
    step = state.attributes.get("target_temp_step")
    if step and (stored.get("temperature_unit") or unit) == unit:
        values = [wanted["temperature"]] if "temperature" in wanted else []
        values += list(wanted.get("target_temp_range") or ())
        if any(
            _off_step(value, float(step), state.attributes.get("min_temp"))
            for value in values
        ):
            return "climate_profile_step"
    return None
