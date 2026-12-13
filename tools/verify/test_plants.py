"""The plant runner's baseline is green only when nothing failed, crashed or erred."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

from tools.verify.plants import (
    COPIED,
    ROOT,
    Verdict,
    baseline_void,
    environment,
    judge_verdict,
    make_copy,
    run,
    run_suites,
    table_path,
    tree_of,
)

GREEN_SUITES = Verdict(False, "both suites OK", 1.0, clean=True)


class Baseline(unittest.TestCase):
    def test_all_rows_pass_is_green(self) -> None:
        judge = judge_verdict(0, "PASS G1    exact: ok\nPASS: 0 row(s) failed\n", "", 1.0)
        self.assertIsNone(baseline_void(judge, GREEN_SUITES))

    def test_a_judge_row_that_crashed_voids_the_baseline(self) -> None:
        out = "PASS G1    exact: ok\nFAIL G3    durable: did not run: boom\nFAIL: 1 row(s) failed\n"
        judge = judge_verdict(1, out, "", 1.0)
        self.assertIsNone(judge.caught, "a crash with no failed check did not run, not a miss")
        reason = baseline_void(judge, GREEN_SUITES)
        self.assertIsNotNone(reason)
        self.assertIn("G3", str(reason))

    def test_a_judge_exit_without_a_row_voids_the_baseline(self) -> None:
        judge = judge_verdict(1, "PASS G1    exact: ok\n", "Traceback", 1.0)
        self.assertIsNotNone(baseline_void(judge, GREEN_SUITES))

    def test_a_test_in_error_only_voids_the_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp)
            (copy / "src").mkdir()
            for folder, body in (
                ("unit", "raise RuntimeError('broken')"),
                ("scenarios", "self.assertTrue(True)"),
            ):
                package = copy / "tests" / folder
                package.mkdir(parents=True)
                (copy / "tests" / "__init__.py").touch()
                (package / "__init__.py").touch()
                (package / "test_e.py").write_text(
                    "import unittest\n\n\nclass T(unittest.TestCase):\n"
                    f"    def test_e(self):\n        {body}\n",
                    encoding="utf-8",
                )
            suites = run_suites(copy)
        self.assertIsNone(suites.caught, "an ERROR-only column did not run, not a miss")
        self.assertIn("ERROR", suites.detail)
        judge = judge_verdict(0, "PASS: 0 row(s) failed\n", "", 1.0)
        self.assertIn("suites", str(baseline_void(judge, suites)))


class Copied(unittest.TestCase):
    def test_the_integration_fixtures_are_copied(self) -> None:
        self.assertIn("integrations", COPIED)

    def test_the_integration_test_passes_in_a_copy(self) -> None:
        """The copied integration test needs the marketplace manifest
        .claude-plugin/marketplace.json in the copy."""
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "copy"
            make_copy(copy)
            manifest = ".claude-plugin/marketplace.json"
            self.assertEqual((copy / manifest).read_bytes(), (ROOT / manifest).read_bytes())
            test = "tests.unit.test_session_integration.SessionIntegration"
            argv = [
                sys.executable,
                "-B",
                "-m",
                "unittest",
                f"{test}.test_claude_watch_start_and_stop",
            ]
            done = run(argv, 120.0, copy, environment(copy))
        self.assertEqual(done.returncode, 0, done.stderr[-600:])


class TablePath(unittest.TestCase):
    def test_a_plain_name_is_written_in_the_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(table_path("t.md", Path(tmp)), Path(tmp).resolve() / "t.md")

    def test_each_path_that_leaves_the_folder_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as out:
            folder = Path(tmp)
            os.symlink(Path(out) / "t.md", folder / "link.md")
            (folder / "sub").mkdir()
            for name in (
                "../t.md",
                "sub/../../t.md",
                str(Path(out) / "t.md"),
                "link.md",
                "..",
                ".",
                "sub",
            ):
                with self.subTest(name=name):
                    self.assertIsNone(table_path(name, folder))


class TreeOf(unittest.TestCase):
    def test_names_the_tree_not_the_commit(self) -> None:
        git = run(["git", "rev-parse", "HEAD^{tree}", "HEAD"], 60, ROOT).stdout.split()
        tree, commit = git[0], git[1]
        self.assertTrue(tree_of(ROOT).startswith(tree))
        self.assertNotIn(commit, tree_of(ROOT))


if __name__ == "__main__":
    unittest.main()
