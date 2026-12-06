"""Check that every Home Assistant import of the integration resolves.

Run it with the Home Assistant release under test. A module that does not exist, or a name that
a module does not define, is an incompatibility of the integration with that release (for example
a `.const` module that only newer releases have). Imports inside `if TYPE_CHECKING:` blocks are
annotations only and are not checked.

    python scripts/check_ha_imports.py
"""

from __future__ import annotations

import ast
import importlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION = ROOT / "custom_components" / "adaptive_areas"


def _is_type_checking(node: ast.AST) -> bool:
    return isinstance(node, ast.If) and (
        (isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING")
        or (isinstance(node.test, ast.Attribute) and node.test.attr == "TYPE_CHECKING")
    )


def _imports(tree: ast.AST) -> set[tuple[str, str | None]]:
    found: set[tuple[str, str | None]] = set()

    def visit_node(node: ast.AST) -> None:
        wrapper = ast.Module(body=[node], type_ignores=[])
        visit(wrapper)

    def visit(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if _is_type_checking(child):
                # The body is annotation-only; an `else:` branch is a runtime import.
                for orelse in child.orelse:  # type: ignore[attr-defined]
                    visit_node(orelse)
                continue
            if (
                isinstance(child, ast.ImportFrom)
                and child.level == 0
                and child.module
                and child.module.split(".")[0] == "homeassistant"
            ):
                found.update((child.module, alias.name) for alias in child.names)
            elif isinstance(child, ast.Import):
                found.update(
                    (alias.name, None)
                    for alias in child.names
                    if alias.name.split(".")[0] == "homeassistant"
                )
            visit(child)

    visit(tree)
    return found


def home_assistant_imports(
    root: Path = INTEGRATION,
) -> set[tuple[str, str | None]]:
    """Return every (module, name) the integration imports from Home Assistant."""
    found: set[tuple[str, str | None]] = set()
    for path in sorted(root.rglob("*.py")):
        found |= _imports(ast.parse(path.read_text(encoding="utf-8")))
    return found


def unresolved() -> list[str]:
    """Return a description of every import that cannot be resolved."""
    problems: list[str] = []
    for module_name, name in sorted(home_assistant_imports(), key=str):
        try:
            module = importlib.import_module(module_name)
        except Exception as err:  # noqa: BLE001 - report every kind of failure
            problems.append(f"{module_name}: {type(err).__name__}: {err}")
            continue
        if name is None or name == "*" or hasattr(module, name):
            continue
        try:
            importlib.import_module(f"{module_name}.{name}")
        except Exception:  # noqa: BLE001 - a missing submodule is the same finding
            problems.append(f"{module_name}: cannot import name {name!r}")
    return problems


def declared_minimum() -> str:
    """Return the minimum Home Assistant release that `hacs.json` declares."""
    declared = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
    return str(declared["homeassistant"])


def main(argv: list[str] | None = None) -> int:
    """Print the Home Assistant version and every unresolved import.

    With `--expect-minimum` the installed release must be exactly the one that `hacs.json`
    declares: a changed declaration cannot pass against a harness that still installs the old one.
    """
    import homeassistant.const as ha_const

    arguments = sys.argv[1:] if argv is None else argv
    imports = home_assistant_imports()
    problems = unresolved()
    if "--expect-minimum" in arguments and ha_const.__version__ != declared_minimum():
        problems.append(
            f"installed Home Assistant {ha_const.__version__} is not the minimum "
            f"{declared_minimum()} declared in hacs.json"
        )
    if not imports:
        problems.append("no Home Assistant import found: the scan is empty")
    print(f"Home Assistant {ha_const.__version__}: {len(imports)} imports checked")
    for problem in problems:
        print(f"  UNRESOLVED {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
