"""The two import boundaries, read from each module's imports with ``ast``."""

from __future__ import annotations

import ast
import sys
import unittest

from .support import PACKAGE

PURE = ("rules", "record", "canonical")
NO_IO = {"sqlite3", "os", "pathlib", "subprocess", "time", "socket", "io", "shutil", "tempfile"}
NOT_FROM_PURE = {"store", "commons", "cli", "enrollment", "artifacts", "signal", "audit"}
AUDIT_MAY_IMPORT = {"canonical", "journal", "vocabulary"}


def imports_of(module: str) -> set[str]:
    """Return what a package module imports: ``axs.x`` as ``x``, others by top-level name."""
    tree = ast.parse((PACKAGE / f"{module}.py").read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(_name(alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.update(_from(node))
    return found


def _name(dotted: str) -> str:
    """Return a package module's short name, or a top-level module's name."""
    parts = dotted.split(".")
    if parts[0] == "axs":
        return parts[1] if len(parts) > 1 else "axs"
    return parts[0]


def _from(node: ast.ImportFrom) -> set[str]:
    """Return the modules a ``from`` import reaches."""
    if node.level:
        base = node.module.split(".")[0] if node.module else None
        return {base} if base else {alias.name for alias in node.names}
    assert node.module is not None
    if node.module == "axs":
        return {alias.name for alias in node.names}
    return {_name(node.module)}


def package_modules() -> set[str]:
    """Return the names of the package's modules."""
    return {path.stem for path in PACKAGE.glob("*.py")} - {"__init__", "__main__"}


def closure(module: str) -> set[str]:
    """Return every module ``module`` imports, following the package's own modules."""
    seen: set[str] = set()
    pending = [module]
    while pending:
        current = pending.pop()
        for imported in imports_of(current):
            if imported not in seen:
                seen.add(imported)
                if imported in package_modules():
                    pending.append(imported)
    return seen


class ImportBoundaries(unittest.TestCase):
    """Boundary 1: the pure modules import no I/O. Boundary 2: the audit shares no code."""

    def test_reader_sees_imports(self) -> None:
        self.assertIn("sqlite3", imports_of("store"))
        self.assertIn("rules", imports_of("store"))
        self.assertIn("canonical", imports_of("record"))

    def test_pure_modules_import_no_io(self) -> None:
        for module in PURE:
            with self.subTest(module=module):
                reached = closure(module)
                self.assertEqual(reached & NO_IO, set(), "an I/O module is imported")
                self.assertEqual(reached & NOT_FROM_PURE, set(), "an I/O module of axs is imported")

    def test_audit_imports_only_the_allowed_modules(self) -> None:
        direct = imports_of("audit")
        own = direct & package_modules()
        self.assertTrue(own <= AUDIT_MAY_IMPORT, own - AUDIT_MAY_IMPORT)
        reached = closure("audit") & package_modules()
        self.assertTrue(reached <= AUDIT_MAY_IMPORT, reached - AUDIT_MAY_IMPORT)
        outside = direct - package_modules() - {"axs", "__future__"}
        self.assertTrue(outside <= sys.stdlib_module_names, outside - sys.stdlib_module_names)

    def test_audit_shares_nothing_with_the_admission_path(self) -> None:
        for forbidden in ("rules", "record", "commons", "store"):
            self.assertNotIn(forbidden, closure("audit"))


if __name__ == "__main__":
    unittest.main()
