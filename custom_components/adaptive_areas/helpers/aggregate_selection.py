"""Selection rules for aggregating sensors of one Area configuration.

Pure functions over stored configuration mappings. They decide which device classes
an Area aggregates (`effective_aggregate_classes`), which of them other features need,
which stored classes are legacy (no longer offered), and which classes a save may not
add. The runtime platforms, the config entry migration, the panel save and the panel
DTO all use these functions, so the rules exist once.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
    CONF_AGGREGATES_ILLUMINANCE_THRESHOLD,
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
    CONF_ENABLED_FEATURES,
    CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_FAN_GROUPS,
    CONF_FEATURE_WASP_IN_A_BOX,
    CONF_RETAINED_FEATURES,
    CONF_WASP_IN_A_BOX_WASP_DEVICE_CLASSES,
    DEFAULT_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
    DEFAULT_AGGREGATES_MIN_ENTITIES,
    DEFAULT_AGGREGATES_SENSOR_DEVICE_CLASSES,
    DEFAULT_FAN_GROUPS_TRACKED_DEVICE_CLASS,
    DEFAULT_WASP_IN_A_BOX_WASP_DEVICE_CLASSES,
    WASP_IN_A_BOX_BOX_DEVICE_CLASSES,
)
from custom_components.adaptive_areas.helpers.aggregate_catalog import (
    AGGREGATE_CATEGORIES,
    BINARY_SENSOR,
    LEGACY_DEFAULT_BINARY_SENSOR_CLASSES,
    LEGACY_DEFAULT_SENSOR_CLASSES,
    SENSOR,
    supported_aggregate_classes,
)

# Requirement source for the illuminance threshold of the aggregates feature itself.
REQUIRED_BY_ILLUMINANCE_THRESHOLD = "illuminance_threshold"

# An aggregate another feature needs is created from a single suitable source.
REQUIRED_MINIMUM_SOURCES = 1

# Fallback when a stored configuration has no minimum (the schema normally fills it).
# The binary platform historically used 0, the sensor platform the default (2); both
# fallbacks are kept so that no existing configuration changes behaviour.
_MINIMUM_FALLBACK = {
    SENSOR: DEFAULT_AGGREGATES_MIN_ENTITIES,
    BINARY_SENSOR: 0,
}

_SELECTION_KEYS = {
    SENSOR: CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
    BINARY_SENSOR: CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
}
_DEFAULTS = {
    SENSOR: DEFAULT_AGGREGATES_SENSOR_DEVICE_CLASSES,
    BINARY_SENSOR: DEFAULT_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
}
_LEGACY_DEFAULTS = {
    SENSOR: LEGACY_DEFAULT_SENSOR_CLASSES,
    BINARY_SENSOR: LEGACY_DEFAULT_BINARY_SENSOR_CLASSES,
}


def _as_class_list(value: Any) -> list[str]:
    """Return a stored class selection as a list of strings, order kept."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, Iterable):
        return []
    return list(dict.fromkeys(str(item) for item in value if item))


def _feature_mapping(enabled_features: Any, feature: str) -> Mapping[str, Any] | None:
    """Return the configuration of an enabled feature, or None when it is off.

    The legacy list form of enabled features has no per-feature configuration.
    """
    if isinstance(enabled_features, list):
        return {} if feature in enabled_features else None
    if not isinstance(enabled_features, Mapping) or feature not in enabled_features:
        return None
    config = enabled_features.get(feature)
    return config if isinstance(config, Mapping) else {}


def selected_aggregate_classes(
    aggregates_config: Mapping[str, Any] | None, domain: str
) -> list[str]:
    """Return the user's selection of one domain (stored, or the current default)."""
    key = _SELECTION_KEYS[domain]
    if isinstance(aggregates_config, Mapping) and key in aggregates_config:
        return _as_class_list(aggregates_config[key])
    return _as_class_list(_DEFAULTS[domain])


# Which aggregates other features depend on, as data. `required_aggregate_classes`
# evaluates these rules for a stored configuration, and the panel receives the same
# rules (`aggregate_selection_dto`) to evaluate them for the configuration being
# edited, so the rule exists once. Each rule applies while its feature is enabled
# (and the aggregates feature too, which creates aggregates):
# - "classes": fixed device classes;
# - "option"/"default": the device classes stored in an option of the feature;
# - "positive": the rule applies only while that option is a number above 0.
AGGREGATE_REQUIREMENT_RULES: tuple[dict[str, Any], ...] = (
    {
        "source": CONF_FEATURE_WASP_IN_A_BOX,
        "feature": CONF_FEATURE_WASP_IN_A_BOX,
        "domain": BINARY_SENSOR,
        "option": CONF_WASP_IN_A_BOX_WASP_DEVICE_CLASSES,
        "default": [str(item) for item in DEFAULT_WASP_IN_A_BOX_WASP_DEVICE_CLASSES],
    },
    {
        "source": CONF_FEATURE_WASP_IN_A_BOX,
        "feature": CONF_FEATURE_WASP_IN_A_BOX,
        "domain": BINARY_SENSOR,
        "classes": [str(item) for item in WASP_IN_A_BOX_BOX_DEVICE_CLASSES],
    },
    {
        "source": CONF_FEATURE_FAN_GROUPS,
        "feature": CONF_FEATURE_FAN_GROUPS,
        "domain": SENSOR,
        "option": CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS,
        "default": [str(DEFAULT_FAN_GROUPS_TRACKED_DEVICE_CLASS)],
    },
    {
        "source": REQUIRED_BY_ILLUMINANCE_THRESHOLD,
        "feature": CONF_FEATURE_AGGREGATION,
        "domain": SENSOR,
        "positive": CONF_AGGREGATES_ILLUMINANCE_THRESHOLD,
        "classes": ["illuminance"],
    },
)


def _positive(value: Any) -> bool:
    """Return whether an option value is a number above 0 (empty and invalid: no)."""
    try:
        return float(value or 0) > 0
    except TypeError, ValueError:
        return False


def required_aggregate_classes(
    enabled_features: Any,
) -> dict[str, dict[str, list[str]]]:
    """Return the classes enabled features depend on, with the requiring features.

    Wasp in a Box reads the wasp and box aggregates; fan control reads the aggregate of
    its tracked device class; the illuminance threshold needs the illuminance aggregate.
    Requirements exist only while the aggregates feature itself is enabled, because only
    that feature creates aggregates. The rules are `AGGREGATE_REQUIREMENT_RULES`.
    """
    required: dict[str, dict[str, list[str]]] = {SENSOR: {}, BINARY_SENSOR: {}}
    if _feature_mapping(enabled_features, CONF_FEATURE_AGGREGATION) is None:
        return required
    for rule in AGGREGATE_REQUIREMENT_RULES:
        config = _feature_mapping(enabled_features, rule["feature"])
        if config is None:
            continue
        if "positive" in rule and not _positive(config.get(rule["positive"])):
            continue
        classes = (
            rule["classes"]
            if "classes" in rule
            else _as_class_list(config.get(rule["option"], rule["default"]))
        )
        for device_class in classes:
            sources = required[rule["domain"]].setdefault(str(device_class), [])
            if rule["source"] not in sources:
                sources.append(rule["source"])
    return required


def effective_aggregate_classes(enabled_features: Any, domain: str) -> list[str]:
    """Return every class of a domain the Area aggregates: selection plus requirements."""
    aggregates = _feature_mapping(enabled_features, CONF_FEATURE_AGGREGATION)
    if aggregates is None:
        return []
    classes = selected_aggregate_classes(aggregates, domain)
    for device_class in required_aggregate_classes(enabled_features)[domain]:
        if device_class not in classes:
            classes.append(device_class)
    return classes


def configured_minimum_sources(
    aggregates_config: Mapping[str, Any] | None, domain: str
) -> int:
    """Return the configured minimum number of sources of a selected aggregate."""
    value: Any = _MINIMUM_FALLBACK[domain]
    if isinstance(aggregates_config, Mapping):
        value = aggregates_config.get(CONF_AGGREGATES_MIN_ENTITIES, value)
    try:
        return max(int(value), 0)
    except TypeError, ValueError:
        return _MINIMUM_FALLBACK[domain]


def minimum_source_count(enabled_features: Any, domain: str, device_class: str) -> int:
    """Return how many suitable sources an aggregate needs before it is created.

    An aggregate another enabled feature needs (Wasp in a Box, fan groups, the
    illuminance threshold) needs one source, also when it is selected as well: the
    requirement takes precedence. Any other aggregate needs the configured minimum.
    Without a suitable source no aggregate is created in either case, because a
    source group only exists for discovered sources.
    """
    if str(device_class) in required_aggregate_classes(enabled_features)[domain]:
        return REQUIRED_MINIMUM_SOURCES
    return configured_minimum_sources(
        _feature_mapping(enabled_features, CONF_FEATURE_AGGREGATION), domain
    )


def legacy_aggregate_classes(selection: Iterable[str], domain: str) -> list[str]:
    """Return selected classes that the catalog no longer offers."""
    supported = set(supported_aggregate_classes(domain))
    return [item for item in _as_class_list(selection) if item not in supported]


def selectable_aggregate_classes(
    aggregates_config: Mapping[str, Any] | None, domain: str
) -> list[str]:
    """Return what a selection may contain: the catalog plus stored legacy classes."""
    offered = supported_aggregate_classes(domain)
    return offered + [
        item
        for item in selected_aggregate_classes(aggregates_config, domain)
        if item not in offered
    ]


def _stored_selections(config: Mapping[str, Any], domain: str) -> set[str]:
    """Return every class a configuration stores for a domain (enabled or parked)."""
    stored: set[str] = set()
    for features_key in (CONF_ENABLED_FEATURES, CONF_RETAINED_FEATURES):
        features = config.get(features_key)
        aggregates = _feature_mapping(features, CONF_FEATURE_AGGREGATION)
        if aggregates is not None and _SELECTION_KEYS[domain] in aggregates:
            stored.update(_as_class_list(aggregates[_SELECTION_KEYS[domain]]))
    return stored


def new_unsupported_aggregate_classes(
    current: Mapping[str, Any], updates: Mapping[str, Any]
) -> list[str]:
    """Return classes a save would newly add although the catalog does not offer them.

    A legacy class that the current configuration already stores may stay; removing it
    is always allowed. Only a class that is neither offered nor stored is refused.
    """
    submitted = _feature_mapping(
        updates.get(CONF_ENABLED_FEATURES), CONF_FEATURE_AGGREGATION
    )
    if submitted is None:
        return []
    refused: list[str] = []
    for domain, key in _SELECTION_KEYS.items():
        if key not in submitted:
            continue
        allowed = set(supported_aggregate_classes(domain)) | _stored_selections(
            current, domain
        )
        refused.extend(
            f"{domain}.{item}"
            for item in _as_class_list(submitted[key])
            if item not in allowed
        )
    return refused


def materialize_legacy_aggregate_selection(
    config: Mapping[str, Any],
) -> tuple[dict[str, Any], bool]:
    """Write the pre-catalog defaults into an aggregates configuration without a selection.

    Used once by the config entry migration (minor version 12). An Area that relied on
    the former defaults keeps every aggregate it had; an explicit selection is unchanged.
    Covers the enabled and the parked (retained) aggregates configuration.
    """
    migrated = dict(config)
    changed = False
    for features_key in (CONF_ENABLED_FEATURES, CONF_RETAINED_FEATURES):
        features = migrated.get(features_key)
        if not isinstance(features, Mapping):
            continue
        aggregates = features.get(CONF_FEATURE_AGGREGATION)
        if CONF_FEATURE_AGGREGATION not in features or not (
            aggregates is None or isinstance(aggregates, Mapping)
        ):
            continue
        new_aggregates = dict(aggregates or {})
        for domain, key in _SELECTION_KEYS.items():
            if key not in new_aggregates:
                new_aggregates[key] = list(_LEGACY_DEFAULTS[domain])
        if new_aggregates != (aggregates or {}):
            migrated[features_key] = {
                **features,
                CONF_FEATURE_AGGREGATION: new_aggregates,
            }
            changed = True
    return migrated, changed


def aggregate_selection_dto(config: Mapping[str, Any]) -> dict[str, Any]:
    """Describe the aggregate selection of a stored configuration for the panel.

    Contains the catalog (categories, types, defaults, methods), the stored legacy
    classes, the requirement rules and the minimum rule. The panel applies the rules
    to the configuration being edited (enabled features, Wasp in a Box classes, the
    tracked fan class, the illuminance threshold and the minimum), so a change shows
    before it is saved. Labels and descriptions are panel texts; this DTO carries
    identifiers only.
    """
    aggregates = _feature_mapping(
        config.get(CONF_ENABLED_FEATURES), CONF_FEATURE_AGGREGATION
    )
    if aggregates is None:
        aggregates = _feature_mapping(
            config.get(CONF_RETAINED_FEATURES), CONF_FEATURE_AGGREGATION
        )
    return {
        "categories": [
            {
                "key": category.key,
                "icon": category.icon,
                "types": [
                    {
                        "domain": item.domain,
                        "device_class": item.device_class,
                        "method": item.method,
                        "default": item.default,
                    }
                    for item in category.types
                ],
            }
            for category in AGGREGATE_CATEGORIES
        ],
        "defaults": {
            domain: selected_aggregate_classes({}, domain) for domain in _SELECTION_KEYS
        },
        "legacy": {
            domain: legacy_aggregate_classes(
                selected_aggregate_classes(aggregates, domain), domain
            )
            for domain in _SELECTION_KEYS
        },
        "requirements": [dict(rule) for rule in AGGREGATE_REQUIREMENT_RULES],
        # minimum_source_count: one source for a required aggregate, otherwise the
        # configured minimum (option `aggregates_min_entities`), or the fallback of
        # the domain when the configuration has none.
        "minimum": {
            "option": CONF_AGGREGATES_MIN_ENTITIES,
            "required": REQUIRED_MINIMUM_SOURCES,
            "fallback": dict(_MINIMUM_FALLBACK),
        },
    }
