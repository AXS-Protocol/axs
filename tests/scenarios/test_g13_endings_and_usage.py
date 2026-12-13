"""G13 five endings, and Appendix A command-line conventions: usage, output form, failures."""

from __future__ import annotations

import json
import os
import shutil
import subprocess

from .harness import ScenarioCase, axs, base_env, new_id, run


class Usage(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.c = self.commons("a", "b")

    def bare_run(self, *args, env=None):
        """``axs ARGS`` with neither --enrollment nor AXS_ENROLLMENT."""
        return run(axs(*args), cwd=self.root, env=env)

    def test_participant_command_without_an_enrollment_is_usage(self):
        """Appendix A: a participant command without an enrollment ends with exit status 64."""
        before = self.c.head()
        for args in (
            ("whoami",),
            ("worklist",),
            ("drafts",),
            ("pending",),
            ("submit", "--to", "b", "--kind", "note", "--body", "x"),
            ("signal", "b"),
        ):
            with self.subTest(command=args[0]):
                self.usage(self.bare_run(*args))
        self.assertEqual(self.c.head(), before)

    def test_operator_command_without_a_commons_is_usage(self):
        """Appendix A: an operator command without --commons ends with exit status 64."""
        for args in (
            ("init", "--name", "team"),
            ("enroll", "x", "--runtime", "scenario"),
            ("set-signal", "a", "--none"),
            ("status",),
            ("audit",),
        ):
            with self.subTest(command=args[0]):
                self.usage(self.bare_run(*args))
        self.assertFalse((self.root / "team").exists())

    def test_unsupported_or_ambiguous_syntax_stops_before_admission(self):
        args = ["submit", "--to", "b", "--kind", "note", "--body", "hello"]
        before = self.c.head()
        for form in [
            [*args, "--body-file", "two"],
            [*args, "--id", new_id(), "--id", new_id()],
            [*args, "--id", new_id(), "--body-stdin"],
            ["read", "--body", "--since", "0"],
            ["read", "--si", "0"],
            ["worklist", "--limit", "1", "--limit", "2"],
            ["pending", "extra"],
            ["receive"],
            ["status", "extra"],
            ["receipt"],
            ["await", "alice-1"],
            ["resubmit"],
        ]:
            self.usage(self.c.sym("a", *form))
        self.assertEqual(self.c.head(), before)

    def test_unknown_command_is_usage(self):
        """Section 10: a command line naming no command of AXS 1 is exit status 64."""
        self.usage(self.bare_run("frobnicate"))
        self.usage(self.c.sym("a", "frobnicate"))
        self.usage(self.bare_run())

    def test_unknown_option_is_usage(self):
        """Section 10: an option no command takes is exit status 64."""
        self.usage(self.c.sym("a", "whoami", "--frobnicate"))
        self.usage(self.c.sym("a", "worklist", "--verbose"))
        self.usage(self.c.op("status", "--frobnicate"))

    def test_incomplete_or_contradictory_submit_is_usage(self):
        """Section 6.1 submit syntax: --to, --kind and exactly one body option are required."""
        before = self.c.head()
        lines = (
            ("submit", "--kind", "note", "--body", "x"),
            ("submit", "--to", "b", "--body", "x"),
            ("submit", "--to", "b", "--kind", "note"),
            ("submit", "--to", "b", "--kind", "note", "--body", "x", "--body-stdin"),
        )
        for args in lines:
            with self.subTest(command=" ".join(args)):
                self.usage(self.c.sym("a", *args))
        self.assertEqual(self.c.head(), before)
        self.assertEqual(self.c.drafts("a"), [])

    def test_missing_arguments_are_usage(self):
        """Section 6: RECORD, ID, NAME and --until are required where the syntax shows them."""
        for args in (
            ("receipt",),
            ("receive",),
            ("resubmit",),
            ("read",),
            ("artifact", "put"),
            ("artifact", "get"),
            ("signal",),
        ):
            with self.subTest(command=" ".join(args)):
                self.usage(self.c.sym("a", *args))
        record = self.admit(self.c, "a", "b")
        self.usage(self.c.sym("a", "await", record["id"]))
        self.usage(self.c.op("set-signal", "a"))
        self.usage(self.c.op("enroll"))

    def test_version_needs_no_enrollment(self):
        """Appendix A: axs version prints {"ok": true, "axs": 1, "version": ...}."""
        obj = self.ok(self.bare_run("version"))
        self.assertEqual(obj["axs"], 1)
        self.assertIsInstance(obj["version"], str)
        self.assertEqual(self.c.whoami("a")["version"], obj["version"])


class OutputForm(ScenarioCase):
    def test_lost_submit_reply_names_the_generated_id(self):
        c = self.commons("a", "b")
        before = c.head()
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as sink:
            result = subprocess.run(
                axs("submit", "--to", "b", "--kind", "note", "--body", "one copy"),
                cwd=self.root,
                env=base_env({"AXS_ENROLLMENT": c.enrollment("a"), "PYTHONUNBUFFERED": "1"}),
                stdout=sink,
                check=False,
                stderr=subprocess.PIPE,
                timeout=20,
            )
        self.assertEqual(result.returncode, 74)
        self.assertEqual(len(result.stderr.splitlines()), 1)
        record = c.read_record("a", "a-1")["record"]
        self.assertIn(record["id"].encode(), result.stderr)
        self.assertEqual(record["body"], "one copy")
        self.assertEqual(c.head()[0], before[0] + 1)

    def assert_two_space_form(self, reply):
        text = reply.out.decode("utf-8")
        self.assertTrue(text.endswith("}\n"), "one object, then a newline")
        self.assertEqual(text.count("\n") >= 2, True)
        lines = text.split("\n")
        self.assertEqual(lines[0], "{")
        self.assertTrue(
            lines[1].startswith('  "'), f"indented by two spaces (Appendix A): {lines[1]!r}"
        )
        for line in lines[1:-1]:
            indent = len(line) - len(line.lstrip(" "))
            self.assertNotIn("\t", line)
            self.assertEqual(indent % 2, 0, f"indentation in steps of two spaces: {line!r}")
        self.assertEqual(json.loads(text), reply.obj)

    def test_every_ending_prints_one_object_indented_by_two_spaces(self):
        """Appendix A: one JSON object, UTF-8, indented by two spaces, ending in a newline."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b", body="café €")
        replies = {
            "success": c.sym("b", "read", record["id"]),
            "not yet": c.sym("a", "await", record["id"], "--until", "received", "--seconds", 1),
            "refusal": c.sym("a", "receipt", "a-99"),
            "usage": c.sym("a", "whoami", "--frobnicate"),
            "operator": c.op("status"),
            "version": run(axs("version"), cwd=self.root),
        }
        self.assertEqual(
            {k: r.status for k, r in replies.items()},
            {"success": 0, "not yet": 1, "refusal": 2, "usage": 64, "operator": 0, "version": 0},
        )
        for name, reply in replies.items():
            with self.subTest(ending=name):
                self.assert_two_space_form(reply)
        self.assertEqual(replies["success"].obj["record"]["body"], "café €")


class Failures(ScenarioCase):
    def test_folder_without_a_commons_is_a_failure_commons_unavailable(self):
        """Section 10: a commons that cannot be opened is a failure, exit 3, nothing committed."""
        empty = self.root / "empty"
        empty.mkdir()
        for args in (
            ("status", "--commons", empty),
            ("audit", "--commons", empty),
            ("enroll", "--commons", empty, "x"),
            ("status", "--commons", self.root / "absent"),
        ):
            with self.subTest(command=args[0]):
                self.failure(run(axs(*args), cwd=self.root), "commons_unavailable", status=3)
        self.assertEqual(list(empty.iterdir()), [])

    def test_enrollment_outside_any_commons_is_a_failure_commons_unavailable(self):
        """Section 3.4: the commons is the folder that contains the enrollments folder."""
        c = self.commons("a")
        elsewhere = self.root / "elsewhere" / "enrollments"
        elsewhere.mkdir(parents=True)
        shutil.copy(c.enrollment("a"), elsewhere / "a.json")
        self.failure(
            c.sym("a", "whoami", enrollment=elsewhere / "a.json"), "commons_unavailable", status=3
        )
