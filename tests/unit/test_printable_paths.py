from __future__ import annotations

import os
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from axs import cli, enrollment

from .support import Commons, environment, run_axs


class PrintablePaths(unittest.TestCase):
    bad = "hidden-\udcff"

    def setUp(self) -> None:
        self.c = Commons(self, "alice")
        self.parent = Path(self.c.temporary)
        self.good = self.c.enrollment("alice")
        self.head = self.c.head()

    def check_early_refusal(self, source: str, *args: str) -> None:
        with (
            patch.object(sqlite3, "connect", side_effect=AssertionError) as connect,
            patch.object(enrollment, "read_claim", side_effect=AssertionError) as claim,
            patch.object(enrollment, "check_new_commons", side_effect=AssertionError) as check,
            patch.object(cli, "_read_stdin", side_effect=AssertionError) as stdin,
        ):
            ended = cli.run(list(args))
        for boundary in (connect, claim, check, stdin):
            boundary.assert_not_called()
        self.assertEqual(ended.exit_status(), 2)
        refusal = ended.document()["refusal"]
        expected = "invalid_argument" if source == "--commons" else "not_enrolled"
        self.assertEqual(refusal["code"], expected)
        self.assertIn(source, refusal["detail"])
        self.assertNotIn("hidden-", refusal["detail"])
        refusal["detail"].encode("utf-8")

    def check_unchanged(self) -> None:
        self.assertEqual(list(self.parent.iterdir()), [Path(self.c.folder)])
        self.assertEqual(self.c.head(), self.head)
        self.assertEqual(self.c.query("SELECT code FROM refusals"), [])

    def test_all_commons_entries_before_store_or_staging(self) -> None:
        target = self.parent / self.bad
        for path in (str(target), os.path.relpath(target)):
            for args in (
                ("init", "--name", "team"),
                ("enroll", "bob"),
            ):
                with self.subTest(path=path, args=args):
                    self.check_early_refusal("--commons", *args, "--commons", path)
        self.check_unchanged()

    def test_enrollment_option_and_environment_before_claim_or_body(self) -> None:
        target = self.parent / self.bad / "enrollments" / "alice.json"
        for path in (str(target), os.path.relpath(target)):
            for args in (
                ("whoami",),
                ("submit", "--to", "bob", "--kind", "note", "--body-stdin", "--id", "example"),
            ):
                with self.subTest(path=path, args=args):
                    self.check_early_refusal("--enrollment", *args, "--enrollment", path)
                    with patch.dict(os.environ, AXS_ENROLLMENT=path):
                        self.check_early_refusal("AXS_ENROLLMENT", *args)
        self.check_unchanged()

    def test_missing_enrollment_name_cannot_turn_refusal_into_storage_error(self) -> None:
        bad = str(Path(self.good).with_name(self.bad))
        for source, argv, env in (
            ("--enrollment", ["whoami", "--enrollment", bad], environment()),
            ("AXS_ENROLLMENT", ["whoami"], environment(AXS_ENROLLMENT=bad)),
        ):
            with self.subTest(source=source):
                status, doc, raw = run_axs(argv, env=env)
                self.assertEqual(status, 2, doc)
                self.assertEqual(doc["refusal"]["code"], "not_enrolled")
                self.assertIn(source, doc["refusal"]["detail"])
                self.assertNotIn("hidden-", raw.decode("utf-8"))
        self.check_unchanged()

    def test_dot_dot_cannot_hide_an_unprintable_argument(self) -> None:
        target = self.parent / self.bad / ".." / "commons"
        self.check_early_refusal("--commons", "enroll", "bob", "--commons", str(target))
        self.check_early_refusal(
            "--enrollment", "whoami", "--enrollment", str(target / "enrollments" / "alice.json")
        )
        self.assertFalse(Path(self.c.enrollment("bob")).exists())
        self.assertFalse((Path(self.c.folder) / "work" / "bob").exists())
        self.check_unchanged()

    def test_relative_input_in_an_unprintable_working_directory(self) -> None:
        with patch.object(os, "getcwd", return_value=str(self.parent / self.bad)):
            self.check_early_refusal("--commons", "init", "--commons", "new", "--name", "team")
            self.check_early_refusal("--enrollment", "whoami", "--enrollment", "enrollments/a.json")
            with patch.dict(os.environ, AXS_ENROLLMENT="enrollments/a.json"):
                self.check_early_refusal("AXS_ENROLLMENT", "whoami")
        self.check_unchanged()

    def test_mismatch_does_not_blame_a_different_enrollment(self) -> None:
        child = self.parent / "elsewhere" / "child"
        child.mkdir(parents=True)
        link = Path(self.c.folder) / "link"
        link.symlink_to(child)
        supplied = link / ".." / "enrollments" / "alice.json"
        self.assertFalse(supplied.exists())
        self.assertTrue(Path(self.good).is_file())
        ended = self.c.run("whoami", "--enrollment", str(supplied))
        self.assertEqual(ended.exit_status(), 2)
        refusal = ended.document()["refusal"]
        self.assertEqual(refusal["code"], "not_enrolled")
        self.assertNotIn(self.good, refusal["detail"])
        self.assertEqual(self.c.head(), self.head)

    def test_unicode_paths_round_trip_through_stdout(self) -> None:
        folder = self.parent / "équipe '猫' ?"
        status, doc, _ = run_axs(["init", "--commons", os.path.relpath(folder), "--name", "team"])
        self.assertEqual(status, 0, doc)
        self.assertEqual(doc["folder"], str(folder))
        status, doc, _ = run_axs(["enroll", "--commons", str(folder), "bob"])
        self.assertEqual(status, 0, doc)
        self.assertEqual(doc["enrollment"], str(folder / "enrollments" / "bob.json"))
        self.assertEqual(doc["command"], str(folder / "bin" / "bob"))
        env = environment(AXS_ENROLLMENT=doc["enrollment"])
        status, doc, _ = run_axs(["whoami"], env=env)
        self.assertEqual(status, 0, doc)
        work = folder / "work" / "bob"
        for name in ("outgoing", "incoming"):
            self.assertEqual(doc["folders"][name], str(work / name))
