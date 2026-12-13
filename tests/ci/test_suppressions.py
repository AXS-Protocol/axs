"""The suppression check passes the tree and fails each planted inline suppression."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from tests.ci.support import REPO, tool


class Suppressions(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.root = Path(self.scratch.name)
        for folder in ("src", "tools"):
            shutil.copytree(REPO / folder, self.root / folder)

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def append(self, relative: str, line: str) -> None:
        path = self.root / relative
        path.write_text(path.read_text("utf-8") + line + "\n", encoding="utf-8")

    def check(self) -> tuple[int, str]:
        done = tool("suppressions", str(self.root))
        return done.returncode, done.stdout + done.stderr

    def test_baseline_the_repository_passes(self) -> None:
        done = tool("suppressions")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_baseline_the_copy_passes(self) -> None:
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_noqa_in_the_package_fails(self) -> None:
        self.append("src/axs/rules.py", "PLANTED = 1  # noqa: E501")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("src/axs/rules.py: 1 unlisted suppression(s) '# noqa: E501'", out)

    def test_plant_type_ignore_in_the_tools_fails(self) -> None:
        self.append("tools/ci/closure.py", "PLANTED: int = 'x'  # type: ignore[assignment]")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("tools/ci/closure.py", out)

    def test_plant_one_more_listed_kind_fails(self) -> None:
        self.append("src/axs/store.py", "PLANTED = 1  # noqa: S608")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("src/axs/store.py: 1 unlisted suppression(s) '# noqa: S608'", out)

    def test_plant_file_level_mypy_directive_fails(self) -> None:
        self.append("src/axs/rules.py", "# mypy: ignore-errors")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("src/axs/rules.py: 1 unlisted suppression(s) '# mypy: ignore-errors'", out)

    def test_plant_file_level_ruff_noqa_fails(self) -> None:
        self.append("tools/hygiene.py", "# ruff: noqa")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("tools/hygiene.py: 1 unlisted suppression(s) '# ruff: noqa'", out)

    def test_plant_unterminated_string_is_unreadable_input(self) -> None:
        self.append("tools/hygiene.py", '"""never closed')
        status, out = self.check()
        self.assertEqual(status, 2, out)
        self.assertIn("hygiene.py", out)

    def test_text_inside_a_string_is_not_a_suppression(self) -> None:
        self.append("src/axs/rules.py", "PLANTED = '# noqa: E501'")
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_removed_listed_line_fails_until_the_list_shrinks(self) -> None:
        path = self.root / "src" / "axs" / "store.py"
        text = path.read_text("utf-8")
        self.assertIn("  # noqa: S608", text)
        path.write_text(text.replace("  # noqa: S608", "", 1), encoding="utf-8")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("shrink LISTED", out)


if __name__ == "__main__":
    unittest.main()
