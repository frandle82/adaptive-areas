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


def _scan(tmp_path: Path, source: str) -> set[tuple[str, str | None]]:
    (tmp_path / "module.py").write_text(source, encoding="utf-8")
    return check_ha_imports.home_assistant_imports(tmp_path)


def test_the_scan_finds_every_import_form(tmp_path: Path) -> None:
    """From-imports, aliases, plain imports, nested and conditional imports are found."""
    imports = _scan(
        tmp_path,
        "from homeassistant.const import NO_SUCH as alias\n"
        "import homeassistant.core as core\n"
        "from homeassistant import const\n"
        "from .local import something\n"
        "import os\n"
        "def f():\n"
        "    from homeassistant.helpers import entity_registry\n"
        "try:\n"
        "    from homeassistant.components.light import DOMAIN\n"
        "except ImportError:\n"
        "    DOMAIN = 'light'\n",
    )
    assert imports == {
        ("homeassistant.const", "NO_SUCH"),
        ("homeassistant.core", None),
        ("homeassistant", "const"),
        ("homeassistant.helpers", "entity_registry"),
        ("homeassistant.components.light", "DOMAIN"),
    }


def test_type_checking_imports_are_skipped_but_not_their_else_branch(
    tmp_path: Path,
) -> None:
    """Only the annotation-only body is skipped; an `else:` import runs at runtime."""
    imports = _scan(
        tmp_path,
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from homeassistant.helpers.device_registry import ChildDeviceEntry\n"
        "else:\n"
        "    from homeassistant.const import ONLY_AT_RUNTIME\n",
    )
    assert imports == {("homeassistant.const", "ONLY_AT_RUNTIME")}


def test_an_invalid_import_in_the_integration_is_reported(
    tmp_path: Path, monkeypatch
) -> None:
    """Mutation: a bad import in a copy of the code fails the check (the real code is untouched)."""
    (tmp_path / "mutant.py").write_text(
        "from homeassistant.components.binary_sensor.const import DOMAIN\n"
        "from homeassistant.const import NO_SUCH_CONSTANT\n",
        encoding="utf-8",
    )
    imports = check_ha_imports.home_assistant_imports(tmp_path)
    monkeypatch.setattr(check_ha_imports, "home_assistant_imports", lambda: imports)
    problems = check_ha_imports.unresolved()
    assert any("NO_SUCH_CONSTANT" in problem for problem in problems)


def test_an_empty_scan_is_not_a_success(tmp_path: Path, monkeypatch) -> None:
    """A scan that finds no imports fails instead of passing."""
    monkeypatch.setattr(check_ha_imports, "home_assistant_imports", lambda: set())
    assert check_ha_imports.main() == 1


def test_expect_minimum_accepts_the_declared_release(monkeypatch) -> None:
    """The harness check passes when the installed release is the declared minimum."""
    import homeassistant.const as ha_const

    monkeypatch.setattr(ha_const, "__version__", check_ha_imports.declared_minimum())
    assert check_ha_imports.main(["--expect-minimum"]) == 0


def test_expect_minimum_rejects_another_release(monkeypatch, capsys) -> None:
    """Mutation: a declaration that no longer matches the installed release fails."""
    monkeypatch.setattr(check_ha_imports, "declared_minimum", lambda: "2099.1.0")
    assert check_ha_imports.main(["--expect-minimum"]) == 1
    assert (
        "is not the minimum 2099.1.0 declared in hacs.json" in capsys.readouterr().out
    )


def test_without_the_flag_the_installed_release_is_not_compared(monkeypatch) -> None:
    """The stable environment runs the same script without the version comparison."""
    monkeypatch.setattr(check_ha_imports, "declared_minimum", lambda: "2099.1.0")
    assert check_ha_imports.main([]) == 0
