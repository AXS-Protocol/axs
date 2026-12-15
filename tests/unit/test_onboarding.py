"""The operator and participant shortcuts keep the ordinary failure boundaries."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from axs import cli, commons, enrollment, guidance, vocabulary
from axs.outcome import COMMITTED_UNKNOWN, FailureError, Progress, Success

from .support import Commons


class Onboarding(unittest.TestCase):
    def test_all_installed_commands_have_offline_help_and_examples(self) -> None:
        for command in guidance.EXAMPLES:
            with self.subTest(command=command):
                result = cli.run(["help", *command.split()])
                self.assertEqual(result.exit_status(), 0)
                self.assertTrue(result.document()["example"])

    def test_failed_second_enrollment_leaves_no_keys_or_target(self) -> None:
        with tempfile.TemporaryDirectory() as parent:
            target = Path(parent, ".axs")
            argv = ["setup", "lead", "builder", "--commons", str(target)]
            original = enrollment.write_wrapper

            def fail(folder: str, name: str, team: str, path: str) -> str:
                self.assertEqual(Path(folder, ".gitignore").read_bytes(), b"*\n")
                if name == "builder":
                    raise OSError("write interrupted")
                return original(folder, name, team, path)

            with patch.object(enrollment, "write_wrapper", fail):
                result = cli.run(argv)
            self.assertEqual(result.exit_status(), 3)
            self.assertEqual(list(Path(parent).iterdir()), [])
            uncertain = FailureError(vocabulary.STORAGE_ERROR, COMMITTED_UNKNOWN, "staging")
            with patch.object(commons, "_enroll", side_effect=uncertain):
                self.assertEqual(cli.run(argv).exit_status(), 3)
            self.assertEqual(list(Path(parent).iterdir()), [])
            self.assertTrue(cli.run(argv).document()["created"])

    def test_unverified_bindings_are_never_reprinted(self) -> None:
        with tempfile.TemporaryDirectory() as parent:
            target = Path(parent, ".axs")
            argv = ["setup", "a", "b", "--commons", str(target)]
            self.assertTrue(cli.run(argv).document()["created"])
            wrapper = target / "bin/a"
            wrapper.chmod(0o600)
            self.assertEqual(cli.run(argv).exit_status(), 2)
            wrapper.chmod(0o700)
            self.assertFalse(cli.run(argv).document()["created"])
            a, b = (target / f"enrollments/{name}.json" for name in ("a", "b"))
            a.write_bytes(b.read_bytes())
            self.assertEqual(cli.run(argv).exit_status(), 2)

    def test_setup_checks_identity_before_opening_a_store(self) -> None:
        with tempfile.TemporaryDirectory() as parent:
            target = Path(parent, ".axs")
            argv = ["setup", "a", "b", "--commons", str(target)]
            self.assertTrue(cli.run(argv).document()["created"])
            with patch("axs.store.Store.open") as opened:
                for data in (b"{}", b'{"axs":true}', b'{"axs":1,"name":"team","id":"bad"}'):
                    (target / "commons.json").write_bytes(data)
                    self.assertEqual(cli.run(argv).document()["refusal"]["code"], "commons_exists")
                    opened.assert_not_called()

    def test_check_rolls_back_when_draft_listing_fails(self) -> None:
        c = Commons(self, "a", "b")
        c.ok_as("a", "ask", "b", "hello")
        before = c.head()
        with patch.object(enrollment, "draft_ids", side_effect=OSError("cannot list")):
            self.assertEqual(c.as_("b", "check").exit_status(), 3)
        self.assertEqual(c.head(), before)
        c.refused_as("b", "not_presented", "receive", "a-1")
        self.assertEqual(c.ok_as("b", "check")["items"][0]["label"], "a-1")

    def test_lost_shortcut_output_names_the_admitted_id(self) -> None:
        c = Commons(self, "a", "b")
        for name, args in (("a", ["ask", "b", "port?"]), ("b", ["answer", "a-1", "8443"])):
            with patch.object(cli, "_write", side_effect=[BrokenPipeError(), None]) as output:
                code = cli.main([*args, "--enrollment", c.enrollment(name)])
            self.assertEqual(code, 74)
            admitted = c.ok_as(name, "read", f"{name}-1")["record"]["id"]
            self.assertIn(admitted.encode(), output.call_args.args[1])
            self.assertEqual(c.drafts(name), [])

    def test_demo_stops_on_an_empty_worklist(self) -> None:
        with patch.object(commons, "check", return_value=Success({"items": []})):
            result = cli.run(["demo"])
        self.assertEqual(result.exit_status(), 3)
        self.assertEqual(result.document()["failure"]["committed"], "no")

    def test_demo_never_borrows_the_callers_identity_or_progress(self) -> None:
        progress = Progress()
        with patch.dict(os.environ, AXS_ENROLLMENT="/missing", AXS_SESSION="invalid marker"):
            self.assertEqual(cli.run(["demo"], progress=progress).exit_status(), 0)
        self.assertEqual(progress, Progress())
