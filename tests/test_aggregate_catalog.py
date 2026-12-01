"""Catalog and selection rules of the aggregating sensors (pure functions).

Covers the whitelist, the default selection, the aggregation methods, the classes
other features require, legacy (no longer offered) classes, the save rule and the
migration helper. Runtime behaviour is covered in test_aggregate_selection.py.
"""

from __future__ import annotations

import json
from pathlib import Path

from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
    CONF_AGGREGATES_ILLUMINANCE_THRESHOLD,
    CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
    CONF_ENABLED_FEATURES,
    CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_FAN_GROUPS,
    CONF_FEATURE_WASP_IN_A_BOX,
    CONF_RETAINED_FEATURES,
    CONF_WASP_IN_A_BOX_WASP_DEVICE_CLASSES,
    DEFAULT_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
    DEFAULT_AGGREGATES_SENSOR_DEVICE_CLASSES,
)
from tests.aggregate_rules import apply_dto_requirements
from custom_components.adaptive_areas.helpers.aggregate_catalog import (
    AGGREGATE_CATEGORIES,
    AGGREGATE_TYPES,
    LEGACY_DEFAULT_BINARY_SENSOR_CLASSES,
    LEGACY_DEFAULT_SENSOR_CLASSES,
    default_aggregate_classes,
    sensor_aggregation_method,
    supported_aggregate_classes,
)
from custom_components.adaptive_areas.helpers.aggregate_selection import (
    AGGREGATE_REQUIREMENT_RULES,
    aggregate_selection_dto,
    effective_aggregate_classes,
    legacy_aggregate_classes,
    materialize_legacy_aggregate_selection,
    new_unsupported_aggregate_classes,
    required_aggregate_classes,
    selectable_aggregate_classes,
)

ROOT = Path(__file__).parents[1] / "custom_components" / "adaptive_areas"


def test_whitelist_matches_the_product_definition() -> None:
    """Only the agreed types are offered, grouped by function."""
    assert {
        category.key: [(item.domain, item.device_class) for item in category.types]
        for category in AGGREGATE_CATEGORIES
    } == {
        "room_climate": [
            ("sensor", "temperature"),
            ("sensor", "humidity"),
            ("sensor", "illuminance"),
        ],
        "air_quality": [
            ("sensor", "carbon_dioxide"),
            ("sensor", "carbon_monoxide"),
            ("sensor", "pm25"),
            ("sensor", "pm10"),
            ("sensor", "volatile_organic_compounds"),
            ("sensor", "volatile_organic_compounds_parts"),
        ],
        "presence": [
            ("binary_sensor", "motion"),
            ("binary_sensor", "occupancy"),
            ("binary_sensor", "presence"),
            ("binary_sensor", "window"),
            ("binary_sensor", "door"),
            ("binary_sensor", "opening"),
        ],
        "safety": [
            ("binary_sensor", "smoke"),
            ("binary_sensor", "gas"),
            ("binary_sensor", "moisture"),
            ("binary_sensor", "carbon_monoxide"),
            ("binary_sensor", "safety"),
        ],
        "energy": [("sensor", "power"), ("sensor", "energy")],
    }
    keys = [item.key for item in AGGREGATE_TYPES]
    assert len(keys) == len(set(keys)) == 22


def test_default_selection_leaves_optional_types_off() -> None:
    """Power, energy, opening and safety are offered but not selected by default."""
    assert (
        default_aggregate_classes("sensor") == DEFAULT_AGGREGATES_SENSOR_DEVICE_CLASSES
    )
    assert (
        default_aggregate_classes("binary_sensor")
        == DEFAULT_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES
    )
    off = {item.device_class for item in AGGREGATE_TYPES if not item.default}
    assert off == {"power", "energy", "opening", "safety"}
    assert "power" not in DEFAULT_AGGREGATES_SENSOR_DEVICE_CLASSES
    assert "energy" not in DEFAULT_AGGREGATES_SENSOR_DEVICE_CLASSES


def test_removed_types_are_not_offered() -> None:
    """Generic classes of the former defaults are no longer offered."""
    for removed in ("current", "pressure", "ozone", "aqi", "energy_storage"):
        assert removed not in supported_aggregate_classes("sensor")
    for removed in ("connectivity", "tamper", "update", "light", "problem"):
        assert removed not in supported_aggregate_classes("binary_sensor")


def test_aggregation_methods() -> None:
    """Mean for room climate, maximum for pollutants, sum for power and energy."""
    assert sensor_aggregation_method("temperature") == "mean"
    assert sensor_aggregation_method("humidity") == "mean"
    assert sensor_aggregation_method("illuminance") == "mean"
    for pollutant in (
        "carbon_dioxide",
        "carbon_monoxide",
        "pm25",
        "pm10",
        "volatile_organic_compounds",
        "volatile_organic_compounds_parts",
    ):
        assert sensor_aggregation_method(pollutant) == "max"
    assert sensor_aggregation_method("power") == "sum"
    assert sensor_aggregation_method("energy") == "sum"
    # Legacy and dependency classes keep their former method.
    assert sensor_aggregation_method("current") == "sum"
    assert sensor_aggregation_method("pressure") == "mean"
    assert sensor_aggregation_method("aqi") == "mean"
    assert all(
        item.method == "any"
        for item in AGGREGATE_TYPES
        if item.domain == "binary_sensor"
    )


def test_requirements_of_enabled_features() -> None:
    """Wasp in a Box, fan control and the illuminance threshold add their classes."""
    features = {
        CONF_FEATURE_AGGREGATION: {CONF_AGGREGATES_ILLUMINANCE_THRESHOLD: 200},
        CONF_FEATURE_WASP_IN_A_BOX: {
            CONF_WASP_IN_A_BOX_WASP_DEVICE_CLASSES: ["presence"]
        },
        CONF_FEATURE_FAN_GROUPS: {CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS: "aqi"},
    }
    required = required_aggregate_classes(features)
    assert required["binary_sensor"] == {
        "presence": ["wasp_in_a_box"],
        "door": ["wasp_in_a_box"],
        "garage_door": ["wasp_in_a_box"],
    }
    assert required["sensor"] == {
        "aqi": ["fan_groups"],
        "illuminance": ["illuminance_threshold"],
    }


def test_requirements_use_feature_defaults_and_need_the_aggregates_feature() -> None:
    """Defaults apply to empty feature settings; without aggregates nothing is required."""
    required = required_aggregate_classes(
        {CONF_FEATURE_AGGREGATION: {}, CONF_FEATURE_WASP_IN_A_BOX: {}, "fan_groups": {}}
    )
    assert set(required["binary_sensor"]) == {
        "motion",
        "occupancy",
        "door",
        "garage_door",
    }
    assert required["sensor"] == {"temperature": ["fan_groups"]}
    assert required_aggregate_classes({CONF_FEATURE_WASP_IN_A_BOX: {}}) == {
        "sensor": {},
        "binary_sensor": {},
    }
    # Legacy list form of enabled features.
    assert (
        "door"
        in required_aggregate_classes(
            [CONF_FEATURE_AGGREGATION, CONF_FEATURE_WASP_IN_A_BOX]
        )["binary_sensor"]
    )


def test_effective_classes_are_selection_plus_requirements() -> None:
    """The stored selection is used as is, requirements are added once."""
    features = {
        CONF_FEATURE_AGGREGATION: {
            CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: ["window", "connectivity"]
        },
        CONF_FEATURE_WASP_IN_A_BOX: {},
    }
    assert effective_aggregate_classes(features, "binary_sensor") == [
        "window",
        "connectivity",
        "motion",
        "occupancy",
        "door",
        "garage_door",
    ]
    # Missing selection: the current default.
    assert effective_aggregate_classes(
        {CONF_FEATURE_AGGREGATION: {}}, "sensor"
    ) == list(DEFAULT_AGGREGATES_SENSOR_DEVICE_CLASSES)
    assert effective_aggregate_classes({}, "sensor") == []
    assert effective_aggregate_classes(None, "sensor") == []


def test_legacy_classes_and_selectable_options() -> None:
    """Stored classes outside the catalog are legacy and stay selectable."""
    config = {CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["temperature", "pressure"]}
    assert legacy_aggregate_classes(["temperature", "pressure"], "sensor") == [
        "pressure"
    ]
    options = selectable_aggregate_classes(config, "sensor")
    assert options[: len(supported_aggregate_classes("sensor"))] == (
        supported_aggregate_classes("sensor")
    )
    assert options[-1] == "pressure"
    assert "pressure" not in selectable_aggregate_classes({}, "sensor")


def _features(sensor=None, binary=None, *, key=CONF_ENABLED_FEATURES) -> dict:
    aggregates = {}
    if sensor is not None:
        aggregates[CONF_AGGREGATES_SENSOR_DEVICE_CLASSES] = sensor
    if binary is not None:
        aggregates[CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES] = binary
    return {key: {CONF_FEATURE_AGGREGATION: aggregates}}


def test_save_refuses_only_newly_added_unsupported_classes() -> None:
    """A stored legacy class may stay or go; a new one is refused."""
    current = _features(sensor=["temperature", "pressure"], binary=["connectivity"])
    # Unchanged legacy classes are accepted.
    assert new_unsupported_aggregate_classes(current, current) == []
    # Removing a legacy class is accepted.
    assert (
        new_unsupported_aggregate_classes(
            current, _features(sensor=["temperature"], binary=[])
        )
        == []
    )
    # Adding a class that is neither offered nor stored is refused.
    assert new_unsupported_aggregate_classes(
        current, _features(sensor=["temperature", "ozone"], binary=["tamper"])
    ) == ["sensor.ozone", "binary_sensor.tamper"]
    # After removal and save the class is no longer stored, so it cannot return.
    removed = _features(sensor=["temperature"])
    assert new_unsupported_aggregate_classes(
        removed, _features(sensor=["temperature", "pressure"])
    ) == ["sensor.pressure"]
    # A parked (retained) aggregates configuration still counts as stored.
    parked = _features(sensor=["pressure"], key=CONF_RETAINED_FEATURES)
    assert (
        new_unsupported_aggregate_classes(parked, _features(sensor=["pressure"])) == []
    )
    # Catalog classes and saves without aggregates are always accepted.
    assert new_unsupported_aggregate_classes({}, _features(sensor=["power"])) == []
    assert new_unsupported_aggregate_classes(current, {"clear_timeout": 1}) == []


def test_migration_writes_the_former_defaults_only_where_missing() -> None:
    """A missing selection gets the pre-catalog defaults; explicit ones stay."""
    config = {
        CONF_ENABLED_FEATURES: {
            CONF_FEATURE_AGGREGATION: {"aggregates_min_entities": 1},
            "light": {},
        },
        CONF_RETAINED_FEATURES: {
            CONF_FEATURE_AGGREGATION: {
                CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["temperature"]
            }
        },
    }
    migrated, changed = materialize_legacy_aggregate_selection(config)
    assert changed
    enabled = migrated[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION]
    assert enabled["aggregates_min_entities"] == 1
    assert enabled[CONF_AGGREGATES_SENSOR_DEVICE_CLASSES] == list(
        LEGACY_DEFAULT_SENSOR_CLASSES
    )
    assert enabled[CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES] == list(
        LEGACY_DEFAULT_BINARY_SENSOR_CLASSES
    )
    retained = migrated[CONF_RETAINED_FEATURES][CONF_FEATURE_AGGREGATION]
    assert retained[CONF_AGGREGATES_SENSOR_DEVICE_CLASSES] == ["temperature"]
    assert retained[CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES] == list(
        LEGACY_DEFAULT_BINARY_SENSOR_CLASSES
    )
    assert migrated[CONF_ENABLED_FEATURES]["light"] == {}
    # The input is not modified, and a second run changes nothing.
    assert CONF_AGGREGATES_SENSOR_DEVICE_CLASSES not in (
        config[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION]
    )
    assert materialize_legacy_aggregate_selection(migrated) == (migrated, False)
    # Without the aggregates feature nothing changes.
    assert materialize_legacy_aggregate_selection(
        {CONF_ENABLED_FEATURES: {"light": {}}}
    ) == ({CONF_ENABLED_FEATURES: {"light": {}}}, False)
    # A null feature configuration is migrated as an empty one.
    migrated_null, changed_null = materialize_legacy_aggregate_selection(
        {CONF_ENABLED_FEATURES: {CONF_FEATURE_AGGREGATION: None}}
    )
    assert changed_null
    assert CONF_AGGREGATES_SENSOR_DEVICE_CLASSES in (
        migrated_null[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION]
    )


def test_former_defaults_are_preserved_verbatim() -> None:
    """The legacy lists equal the defaults of 1.7.0-rc.10 (pinned)."""
    assert len(LEGACY_DEFAULT_BINARY_SENSOR_CLASSES) == 20
    assert len(LEGACY_DEFAULT_SENSOR_CLASSES) == 22
    assert "connectivity" in LEGACY_DEFAULT_BINARY_SENSOR_CLASSES
    assert "current" in LEGACY_DEFAULT_SENSOR_CLASSES
    assert "pm25" not in LEGACY_DEFAULT_SENSOR_CLASSES


def test_panel_dto() -> None:
    """The panel receives catalog, defaults, legacy classes and requirements."""
    dto = aggregate_selection_dto(
        {
            CONF_ENABLED_FEATURES: {
                CONF_FEATURE_AGGREGATION: {
                    CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["temperature", "pressure"],
                    CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: ["motion"],
                    CONF_AGGREGATES_ILLUMINANCE_THRESHOLD: 100,
                }
            },
            CONF_RETAINED_FEATURES: {
                CONF_FEATURE_FAN_GROUPS: {CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS: "co2"}
            },
        }
    )
    assert [category["key"] for category in dto["categories"]] == [
        "room_climate",
        "air_quality",
        "presence",
        "safety",
        "energy",
    ]
    assert dto["defaults"]["sensor"] == list(DEFAULT_AGGREGATES_SENSOR_DEVICE_CLASSES)
    assert dto["legacy"] == {"sensor": ["pressure"], "binary_sensor": []}
    # The DTO carries the backend rules; applied to the stored or edited features
    # they give exactly what the backend requires.
    assert dto["requirements"] == [dict(rule) for rule in AGGREGATE_REQUIREMENT_RULES]
    wasp = {CONF_FEATURE_AGGREGATION: {}, CONF_FEATURE_WASP_IN_A_BOX: {}}
    assert apply_dto_requirements(dto, wasp)["binary_sensor"] == {
        "door": ["wasp_in_a_box"],
        "garage_door": ["wasp_in_a_box"],
        "motion": ["wasp_in_a_box"],
        "occupancy": ["wasp_in_a_box"],
    }
    # A fan configuration restored from the parked settings requires its class.
    fans = {
        CONF_FEATURE_AGGREGATION: {},
        CONF_FEATURE_FAN_GROUPS: {CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS: "co2"},
    }
    assert apply_dto_requirements(dto, fans)["sensor"] == {"co2": ["fan_groups"]}
    threshold = {CONF_FEATURE_AGGREGATION: {CONF_AGGREGATES_ILLUMINANCE_THRESHOLD: 100}}
    assert apply_dto_requirements(dto, threshold)["sensor"] == {
        "illuminance": ["illuminance_threshold"]
    }
    for features in (wasp, fans, threshold):
        assert apply_dto_requirements(dto, features) == required_aggregate_classes(
            features
        )
    json.dumps(dto)
    # A new Area: no legacy classes.
    assert aggregate_selection_dto({})["legacy"] == {"sensor": [], "binary_sensor": []}


def test_texts_exist_for_every_offered_type_in_both_languages() -> None:
    """Panel and options flow texts cover the whole catalog in English and German."""
    for lang in ("en", "de"):
        panel = json.loads((ROOT / "dashboard_texts" / f"{lang}.json").read_text())
        flow = json.loads((ROOT / "translations" / f"{lang}.json").read_text())
        for category in AGGREGATE_CATEGORIES:
            assert panel["aggCategories"][category.key]
            assert panel["aggCategoryHints"][category.key]
        for item in AGGREGATE_TYPES:
            assert panel["aggTypes"][item.key], (lang, item.key)
            assert panel["aggTypeHints"][item.key], (lang, item.key)
            assert panel["aggMethods"][item.method]
        # Legacy and extra rows use the domain labels.
        assert panel["aggDomainSensor"] and panel["aggDomainBinary"]
        for key in (
            "aggSources",
            "aggSourcesOff",
            "aggSourcesNone",
            "aggSourcesTooFew",
            "aggSourcesMeta",
            "aggSourcesMetaOff",
            "aggSourcesMetaNone",
            "aggSourcesMetaTooFew",
            "aggSourcesUnknown",
            "aggSourcesNew",
            "aggSourcesSaved",
            "aggSourcesScopeChanged",
            "aggRequired",
            "aggRequiredBadge",
            "aggRequiredExtra",
            "aggRequiredThreshold",
            "aggReset",
            "aggResetDone",
            "aggLegacyTitle",
            "aggLegacyHint",
        ):
            assert panel[key], (lang, key)
        for item in AGGREGATE_TYPES:
            selector = (
                "aggregate_sensor_device_classes"
                if item.domain == "sensor"
                else "aggregate_binary_sensor_device_classes"
            )
            assert flow["selector"][selector]["options"][item.device_class]
    strings = json.loads((ROOT / "strings.json").read_text())
    english = json.loads((ROOT / "translations" / "en.json").read_text())
    for selector in (
        "aggregate_sensor_device_classes",
        "aggregate_binary_sensor_device_classes",
    ):
        assert strings["selector"][selector] == english["selector"][selector]
