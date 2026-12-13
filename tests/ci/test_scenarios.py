"""An incomplete or failed scenario run cannot pass the required cell."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.ci.support import tool


class ScenarioRunner(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.summary = self.root / "summary"
        self.modules = self.root / "tests" / "scenarios"
        self.modules.mkdir(parents=True)
        for package in self.modules.parent, self.modules:
            (package / "__init__.py").touch()

    def run_suite(self, *bodies: str) -> int:
        for index, body in enumerate(bodies):
            (self.modules / f"test_{index}.py").write_text(
                "import unittest\nclass Trial(unittest.TestCase):\n"
                f"    def test_{index}(self):\n        {body}\n",
                encoding="utf-8",
            )
        with patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(self.summary)):
            done = tool("scenarios", cwd=self.root)
        self.assertTrue(self.summary.is_file(), done.stdout + done.stderr)
        self.assertIn("seconds", self.summary.read_text())
        self.output = done.stdout + done.stderr
        return done.returncode

    def test_all_modules_run(self) -> None:
        self.assertEqual(self.run_suite("pass", "pass", "pass"), 0, self.output)
        self.assertIn("3/3", self.summary.read_text())

    def test_failed_module_among_passing_modules(self) -> None:
        self.assertNotEqual(self.run_suite("pass", "self.fail('planted failure')", "pass"), 0)
        self.assertIn("planted failure", self.output)
        self.assertIn("3/3", self.summary.read_text())

    def test_empty_suite(self) -> None:
        self.assertNotEqual(self.run_suite(), 0)

    def test_worker_lost(self) -> None:
        self.assertNotEqual(self.run_suite("pass", "import os; os._exit(0)"), 0)

    def test_a_skipped_scenario_fails_the_run(self) -> None:
        self.assertNotEqual(self.run_suite("pass", "self.skipTest('unavailable')"), 0)
        self.assertIn("1 skipped", self.summary.read_text())
