"""The wheel check passes a well-formed wheel and fails each planted defect in one."""

from __future__ import annotations

import json
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path

from tests.ci.support import REPO, tool

VERSION = tomllib.loads((REPO / "pyproject.toml").read_text("utf-8"))["project"]["version"]
FILES = ("__init__.py", "__main__.py", "cli.py", "py.typed", "vocabulary.json")


class WheelCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.dist = Path(self.scratch.name)

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def wheel(
        self, *, drop: str = "", extra_metadata: str = "", extra_file: str = "", entry: str = ""
    ) -> None:
        info = f"axs_protocol-{VERSION}.dist-info"
        metadata = f"Metadata-Version: 2.4\nName: axs-protocol\nVersion: {VERSION}\n"
        path = self.dist / f"axs_protocol-{VERSION}-py3-none-any.whl"
        with zipfile.ZipFile(path, "w") as wheel:
            for name in FILES:
                if name != drop:
                    wheel.writestr(f"axs/{name}", "")
            wheel.writestr(f"{info}/METADATA", metadata + extra_metadata)
            wheel.writestr(
                f"{info}/entry_points.txt", entry or "[console_scripts]\naxs = axs.cli:main\n"
            )
            if extra_file:
                wheel.writestr(extra_file, "")

    def check(self) -> tuple[int, str]:
        done = tool("package_check", "check", str(self.dist))
        return done.returncode, done.stdout + done.stderr

    def test_baseline_well_formed_wheel_passes(self) -> None:
        self.wheel()
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_corrupt_wheel_is_unreadable_input(self) -> None:
        (self.dist / f"axs_protocol-{VERSION}-py3-none-any.whl").write_bytes(b"not a zip")
        status, out = self.check()
        self.assertEqual(status, 2, out)
        self.assertIn("cannot read", out)

    def test_plant_declared_dependency_fails(self) -> None:
        self.wheel(extra_metadata="Requires-Dist: requests\n")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("Requires-Dist", out)

    def test_plant_missing_vocabulary_fails(self) -> None:
        self.wheel(drop="vocabulary.json")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("wheel lacks axs/vocabulary.json", out)

    def test_plant_shipped_tests_fail(self) -> None:
        self.wheel(extra_file="tests/test_x.py")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("wheel ships tests/test_x.py", out)

    def test_console_script_needs_exact_name_and_section(self) -> None:
        for section, name in (
            ("console_scripts", "notaxs"),
            ("gui_scripts", "axs"),
            ("console_scripts", "AXS"),
            ("DEFAULT", "axs"),
        ):
            with self.subTest(section=section, name=name):
                self.wheel(entry=f"[{section}]\n{name} = axs.cli:main\n")
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn("console script", out)

    def test_plant_missing_console_script_fails(self) -> None:
        self.wheel(entry="[console_scripts]\nother = axs.cli:main\n")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("console script", out)


class SmokeCheck(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.root = Path(self.scratch.name)

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def command(self, version: str) -> None:
        path = self.root / "bin" / "axs"
        path.parent.mkdir()
        reply = json.dumps({"ok": True, "axs": "1", "version": version})
        path.write_text(f"#!/bin/sh\nprintf '%s\\n' '{reply}'\n", encoding="utf-8")
        path.chmod(0o755)

    def smoke(self) -> tuple[int, str]:
        done = tool("package_check", "smoke", "bin/axs", cwd=self.root)
        return done.returncode, done.stdout + done.stderr

    def test_baseline_relative_command_with_the_declared_version_passes(self) -> None:
        self.command(VERSION)
        status, out = self.smoke()
        self.assertEqual(status, 0, out)

    def test_plant_version_that_only_starts_with_the_declared_one_fails(self) -> None:
        self.command(VERSION + "0")
        status, out = self.smoke()
        self.assertEqual(status, 1, out)
        self.assertIn("axs version reports", out)


if __name__ == "__main__":
    unittest.main()
