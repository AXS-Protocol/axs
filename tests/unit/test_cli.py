"""The real command line in subprocesses: output form, exit statuses, wrappers, usage errors."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from axs import cli, enrollment, store

from .support import Commons, run_axs


class Output(unittest.TestCase):
    def test_short_write_continues_with_the_remaining_bytes(self) -> None:
        delivered = bytearray()

        def short(fd: int, data: memoryview) -> int:
            self.assertEqual(fd, 1)
            delivered.extend(data[:3])
            return min(3, len(data))

        body = "Résumé\r\n".encode()
        with mock.patch.object(os, "write", side_effect=short):
            cli._write(1, body)
        self.assertEqual(delivered, body)

    def test_lost_reply_has_one_line_even_with_a_marker_warning(self) -> None:
        c = Commons(self, "reader")
        args = ["whoami", "--enrollment", c.enrollment("reader")]
        with (
            mock.patch.object(enrollment, "touch_last_read", side_effect=OSError("marker")),
            mock.patch.object(cli, "_write", side_effect=[BrokenPipeError(), None]) as write,
        ):
            self.assertEqual(cli.main(args), 74)
        self.assertEqual(write.call_count, 2)
        fd, text = write.call_args.args
        self.assertEqual(fd, 2)
        self.assertEqual(len(text.splitlines()), 1)
        self.assertIn(b"incomplete", text)

    def test_interrupted_diagnostic_preserves_stdout_status(self) -> None:
        c = Commons(self, "reader")
        args = ["whoami", "--enrollment", c.enrollment("reader")]
        for stdout, expected in ((BrokenPipeError(), 74), (None, 0)):
            with (
                self.subTest(expected=expected),
                mock.patch.object(enrollment, "touch_last_read", side_effect=OSError("marker")),
                mock.patch.object(
                    cli, "_write", side_effect=[stdout, KeyboardInterrupt()]
                ) as write,
            ):
                try:
                    status = cli.main(args)
                except KeyboardInterrupt:
                    self.fail("The diagnostic replaced the selected exit status")
                self.assertEqual(status, expected)
                self.assertEqual([call.args[0] for call in write.call_args_list], [1, 2])

    def test_refusal_survives_a_failed_diagnostic_binding(self) -> None:
        c = Commons(self, "alice")
        before = c.head()
        error = UnicodeEncodeError("utf-8", "\udcff", 0, 1, "surrogate")
        with mock.patch.object(store, "note_refusal", side_effect=error):
            c.refused_as("alice", "unknown_record", "read", "missing")
        self.assertEqual(c.head(), before)

    def test_unknown_enrollment_names_the_identity_check(self) -> None:
        c = Commons(self)
        commit = store.Transaction.commit

        def interrupted(transaction):
            commit(transaction)
            raise KeyboardInterrupt

        with mock.patch.object(store.Transaction, "commit", interrupted):
            result = c.run("enroll", "--commons", c.folder, "bob")
        self.assertEqual(result.exit_status(), 4)
        failure = result.document()["failure"]
        self.assertEqual(failure["committed"], "unknown")
        self.assertEqual(c.ok_as("bob", "whoami")["participant"], "bob")
        self.assertIn("whoami", failure.get("next", ""))
        self.assertIn("bob", failure["next"])

    def test_zero_progress_cannot_report_success(self) -> None:
        with mock.patch.object(os, "write", side_effect=[0, 1000]) as write:
            self.assertEqual(cli.main(["version"]), 74)
        self.assertEqual([call.args[0] for call in write.call_args_list], [1, 2])


class Wrapper(unittest.TestCase):
    """bin/<name> works whatever the caller's environment holds."""

    def test_wrapper_runs_in_a_hostile_environment(self) -> None:
        c = Commons(self, "alice", "bob")
        decoy = Path(c.temporary, "decoy")
        (decoy / "axs").mkdir(parents=True)
        (decoy / "axs" / "__init__.py").write_text(
            "raise SystemExit('the wrong axs was imported')\n"
        )
        (decoy / "axs" / "__main__.py").write_text("raise SystemExit(99)\n")
        hostile = {
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(decoy),
            "AXS_ENROLLMENT": c.enrollment("bob"),
        }
        done = subprocess.run(
            [str(Path(c.folder, "bin", "alice")), "whoami"],
            capture_output=True,
            env=hostile,
            cwd=decoy,
            timeout=60,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["participant"], "alice")

    def test_wrapper_preserves_colon_in_package_directory(self) -> None:
        c = Commons(self)
        for name, folder in (("alice", "plain"), ("bob", "root:with space")):
            with self.subTest(folder=folder):
                package = Path(c.temporary, folder, "axs")
                shutil.copytree(Path(enrollment.__file__).parent, package)
                with mock.patch.object(enrollment, "__file__", str(package / "enrollment.py")):
                    wrapper = c.enroll(name)["command"]
                done = subprocess.run(
                    [wrapper, "whoami"],
                    cwd=c.temporary,
                    env={"PATH": "/usr/bin:/bin"},
                    capture_output=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual(json.loads(done.stdout)["participant"], name)

    def test_version_and_module_entry(self) -> None:
        status, document, raw = run_axs(["version"])
        self.assertEqual((status, document), (0, {"ok": True, "axs": 1, "version": "0.5.0"}))
        self.assertEqual(raw, b'{\n  "ok": true,\n  "axs": 1,\n  "version": "0.5.0"\n}\n')


class Retry(unittest.TestCase):
    def setUp(self) -> None:
        self.c = Commons(self, "alice", "bob")
        self.uid = "7b386037-118a-41a5-a8d6-676c89765071"
        self.args = ["submit", "--to", "bob", "--kind", "note", "--body", "one", "--id", self.uid]
        self.before = self.c.head()[0]

    def check_replay(self, *, duplicate: bool) -> None:
        reply = self.c.ok_as("alice", *self.args)
        self.assertIs(reply["duplicate"], duplicate)
        self.assertEqual(reply["record"]["position"], self.before + 1)
        self.assertEqual(reply["record"]["id"], self.uid)
        self.assertEqual(self.c.head()[0], self.before + 1)
        self.c.refused_as("alice", "id_conflict", *["two" if a == "one" else a for a in self.args])

    def test_empty_explicit_enrollment_cannot_act_as_the_environment(self) -> None:
        with mock.patch.dict(os.environ, {"AXS_ENROLLMENT": self.c.enrollment("alice")}):
            reply = cli.run([*self.args, "--enrollment", ""])
            self.assertEqual(reply.exit_status(), 2)
            self.assertEqual(reply.document()["refusal"]["code"], "not_enrolled")
            self.assertEqual(self.c.head()[0], self.before)
            self.assertEqual(cli.run(["whoami"]).document()["participant"], "alice")

    def test_broken_pipe_after_admission(self) -> None:
        with mock.patch.object(cli, "_write", side_effect=[BrokenPipeError(), None]) as write:
            self.assertEqual(cli.main([*self.args, "--enrollment", self.c.enrollment("alice")]), 74)
        fd, diagnostic = write.call_args.args
        self.assertEqual(fd, 2)
        self.assertIn(self.uid.encode(), diagnostic)
        self.check_replay(duplicate=True)

    def test_interrupted_after_commit(self) -> None:
        commit = store.Transaction.commit

        def interrupted(tx: store.Transaction) -> None:
            commit(tx)
            raise KeyboardInterrupt

        with mock.patch.object(store.Transaction, "commit", interrupted):
            ended = self.c.as_("alice", *self.args)
        self.assertEqual(ended.exit_status(), 4)
        failure = ended.document()["failure"]
        self.assertEqual(failure["committed"], "unknown")
        self.assertEqual(failure["next"], f"axs resubmit {self.uid}")
        self.check_replay(duplicate=True)

    def test_interrupted_before_commit(self) -> None:
        with mock.patch.object(store.Transaction, "commit", side_effect=KeyboardInterrupt):
            ended = self.c.as_("alice", *self.args)
        self.assertEqual(ended.exit_status(), 3)
        self.assertEqual(ended.document()["failure"]["committed"], "no")
        self.assertEqual(self.c.head()[0], self.before)
        self.check_replay(duplicate=False)
