"""The integration must import cleanly on the Home Assistant release under test.

CI runs the suite on the stable release and on the minimum release of `hacs.json`
(`tox -e ha-min`); both must resolve every import (`scripts/check_ha_imports.py`).
"""

from __future__ import annotations

import configparser
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_ha_imports  # noqa: E402


def test_every_home_assistant_import_resolves() -> None:
    """A `.const` module or name that this release lacks fails here, not at start-up."""
    assert check_ha_imports.unresolved() == []


def test_the_checker_sees_the_integration_imports() -> None:
    """Guard against an empty scan: the platform constants are among the imports."""
    imports = check_ha_imports.home_assistant_imports()
    assert (
        "homeassistant.components.binary_sensor",
        "BinarySensorDeviceClass",
    ) in imports
    assert len(imports) > 100


def test_the_checker_reports_a_missing_name(monkeypatch) -> None:
    """An unknown name and an unknown module are both findings."""
    monkeypatch.setattr(
        check_ha_imports,
        "home_assistant_imports",
        lambda: {
            ("homeassistant.const", "NO_SUCH_CONSTANT"),
            ("homeassistant.components.no_such_component.const", "DOMAIN"),
        },
    )
    problems = check_ha_imports.unresolved()
    assert len(problems) == 2


def test_the_minimum_environment_matches_hacs_json() -> None:
    """`tox -e ha-min` tests exactly the release that `hacs.json` declares."""
    declared = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    tox = configparser.ConfigParser(interpolation=None)
    tox.read(ROOT / "tox.ini", encoding="utf-8")
    default = tox["testenv:ha-min"]["setenv"]
    assert f"{{env:HA_MIN_VERSION:{declared['homeassistant']}}}" in default
