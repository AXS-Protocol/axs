"""Operator commands (section 6.2, Appendix A): init, enroll, set-signal, status; layout."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import time
from contextlib import closing

from .harness import (
    HEX64_RE,
    KEY_RE,
    UUID_RE,
    ScenarioCase,
    Window,
    recording_command,
)


def mode(path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


class SessionMarkers(ScenarioCase):
    def send(self, c, sender, target, marker):
        return self.ok(
            c.sym(
                sender,
                "submit",
                "--to",
                target,
                "--kind",
                "note",
                "--body",
                "hello",
                env={"AXS_SESSION": marker},
            )
        )

    def test_marker_form_and_nonwriting_commands(self):
        c = self.commons("a", "b")
        before = c.head()
        for bad in ("", "a" * 129, "a b", "λ", "a\n", "a/b"):
            self.refuse(c, "invalid_argument", "a", "whoami", env={"AXS_SESSION": bad})
        self.ok(c.op("status", env={"AXS_SESSION": "invalid!"}))
        self.ok(c.sym("a", "whoami", env={"AXS_SESSION": "A.1:b_-"}))
        self.assertEqual(c.status()["participants"]["a"]["markers"], [])
        self.assertEqual(c.head(), before)
        self.send(c, "a", "b", "x" * 128)
        self.assertEqual(c.status()["participants"]["a"]["markers"][0]["marker"], "x" * 128)

    def test_bad_marker_refusal_is_counted_for_the_submitter(self):
        c = self.commons("a", "b")
        args = ("submit", "--to", "b", "--kind", "note", "--body", "hello")
        reply = self.refuse(c, "invalid_argument", "a", *args, env={"AXS_SESSION": "bad marker"})
        self.assertEqual(reply.err, b"")
        status = c.status()
        self.assertEqual(
            status["participants"]["a"]["refusals"]["by_command"],
            {"submit": {"invalid_argument": 1}},
        )
        self.assertEqual(status["refusals"]["last_24h"], {"invalid_argument": 1})
        self.assertEqual(status["participants"]["a"]["markers"], [])

    def test_bad_marker_reports_when_the_refusal_cannot_be_kept(self):
        c = self.commons("a")
        before = c.head()
        with closing(sqlite3.connect(c.store, isolation_level=None)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            reply = c.sym("a", "whoami", env={"AXS_SESSION": "bad marker"})
        self.assertEqual(reply.status, 2)
        self.assertEqual(reply["refusal"]["code"], "invalid_argument")
        self.assertIn(b"the refusal could not be noted", reply.err)
        self.assertEqual(c.head(), before)

    def test_every_event_and_only_committed_events(self):
        c = self.commons("a", "b")
        trace = self.root / "trace"
        c.set_signal("b", recording_command(trace))
        env = {"AXS_SESSION": "A.1:b_-", "AXS_FAULT": "die_before_commit"}
        self.killed(
            c.sym(
                "a", "submit", "--to", "b", "--kind", "note", "--body", "killed", env=env, raw=True
            )
        )
        self.assertEqual(c.status()["participants"]["a"]["markers"], [])
        first = self.send(c, "a", "b", "A.1:b_-")["record"]["position"]
        self.ok(c.sym("b", "worklist", env={"AXS_SESSION": "other"}))
        self.ok(c.sym("b", "receive", "a-1", env={"AXS_SESSION": "other"}))
        info = c.status()
        self.assertEqual(
            info["participants"]["a"]["markers"],
            [{"marker": "A.1:b_-", "first": first, "last": first + 2, "events": 3}],
        )
        self.assertEqual(
            info["participants"]["b"]["markers"],
            [{"marker": "other", "first": first + 3, "last": first + 4, "events": 2}],
        )
        self.assertEqual(info["shared_markers"], [])

    def test_shared_over_history_even_when_older_than_latest_eight(self):
        c = self.commons("a", "b")
        for marker in ("z", "a"):
            self.send(c, "a", "b", marker)
            self.send(c, "b", "a", marker)
        for i in range(9):
            self.send(c, "a", "b", str(i))
        status = c.status()
        self.assertEqual(status["shared_markers"], ["a", "z"])
        latest = status["participants"]["a"]["markers"]
        self.assertEqual([m["marker"] for m in latest], list("87654321"))


class Init(ScenarioCase):
    def check_new_commons(self, c, obj, window):
        self.assertRegex(obj["commons"]["id"], UUID_RE)
        self.assertEqual(obj["commons"]["name"], "team")
        self.check_path(obj["folder"], c.dir)
        self.assertEqual(mode(c.dir), 0o700, "section 3.2: the commons folder is private (0700)")
        identity = json.loads((c.dir / "commons.json").read_text(encoding="utf-8"))
        self.assertEqual(set(identity), {"axs", "id", "name", "created_at_ms"})
        self.assertEqual(
            (identity["axs"], identity["id"], identity["name"]), (1, obj["commons"]["id"], "team")
        )
        self.assertTrue(window.holds(identity["created_at_ms"]))
        self.assertTrue(c.store.is_file(), "section 3.2: commons.sqlite")
        status = self.check_status(c.status(), c)
        self.assertEqual(status["journal"]["position"], 1)
        self.assertEqual(
            (status["records"], status["artifacts"], status["participants"]), (0, 0, {})
        )

    def test_init_in_an_absent_folder_creates_the_commons(self):
        """Section 6.2 init: an absent folder becomes a commons with the layout of section 3.2."""
        c = self.bare()
        with Window() as w:
            obj = c.init("team")
        self.check_new_commons(c, obj, w)

    def test_init_in_an_empty_folder_creates_the_commons(self):
        """Section 6.2 init: an empty folder becomes a commons."""
        c = self.bare()
        c.dir.mkdir(mode=0o755)
        with Window() as w:
            obj = c.init("team")
        self.check_new_commons(c, obj, w)

    def test_init_in_a_folder_that_is_not_empty_is_refused_commons_exists(self):
        """Section 6.2 init: a folder that is not empty is refused commons_exists, untouched."""
        c = self.bare()
        c.dir.mkdir()
        (c.dir / "notes.txt").write_text("somebody's file\n", encoding="utf-8")
        self.refusal(c.op("init", "--name", "team"), "commons_exists")
        self.assertEqual(sorted(os.listdir(c.dir)), ["notes.txt"])
        self.assertEqual((c.dir / "notes.txt").read_text(encoding="utf-8"), "somebody's file\n")

    def test_init_on_an_existing_commons_is_refused_commons_exists(self):
        """Section 6.2 init: a commons is never created twice in one folder."""
        c = self.commons("a")
        identity = (c.dir / "commons.json").read_bytes()
        self.refuse_op(c, "commons_exists", "init", "--name", "team")
        self.assertEqual((c.dir / "commons.json").read_bytes(), identity)

    def test_two_commons_have_different_ids(self):
        """Section 3.2: each commons has its own uuid."""
        first = self.commons("a", folder="one")
        second = self.commons("a", folder="two")
        self.assertNotEqual(first.id, second.id)

    def test_commons_name_outside_the_pattern_is_refused_invalid_argument(self):
        """Section 3.3: a commons name follows the participant pattern; else invalid_argument."""
        for n, name in enumerate(("Team", "1team", "a" * 33, "under_score", "dot.name", "")):
            with self.subTest(name=name):
                c = self.bare(f"refused-{n}")
                self.refusal(c.op("init", "--name", name), "invalid_argument")
                self.assertFalse(c.dir.exists(), "the absent folder stays absent")
        c = self.bare("longest")
        self.assertEqual(c.init("a" * 32)["commons"]["name"], "a" * 32)


class Enroll(ScenarioCase):
    def test_enroll_writes_the_enrollment_the_folders_and_the_wrapper(self):
        """Sections 3.2, 3.4, Appendix A enroll: files, modes, contents and the reply."""
        c = self.commons()
        obj = self.advanced(c, 1, lambda: self.ok(c.op("enroll", "builder", "--runtime", "human")))
        self.assertEqual(obj["participant"], "builder")
        self.check_path(obj["enrollment"], c.enrollment("builder"))
        self.check_path(obj["command"], c.wrapper("builder"))

        self.assertEqual(
            mode(c.enrollment("builder")), 0o600, "section 3.2: the enrollment is private"
        )
        content = c.enrollment_content("builder")
        self.assertEqual(set(content), {"axs", "commons_id", "name", "key"})
        self.assertEqual(
            (content["axs"], content["commons_id"], content["name"]), (1, c.id, "builder")
        )
        self.assertRegex(content["key"], KEY_RE)

        wrapper = c.wrapper("builder")
        self.assertTrue(wrapper.is_file())
        self.assertTrue(mode(wrapper) & stat.S_IXUSR, "Appendix A: the wrapper is executable")
        self.assertTrue(wrapper.read_bytes().startswith(b"#!"), "Appendix A: a shell script")
        for sub in ("drafts", "outgoing", "incoming"):
            self.assertTrue(c.work("builder", sub).is_dir(), f"section 3.2: work/builder/{sub}/")

        status = self.check_status(c.status(), c)
        self.assertEqual(status["participants"]["builder"]["runtime"], "human")
        self.assertIs(status["participants"]["builder"]["signals"], False)
        self.check_whoami(c.whoami("builder"), c, "builder", [])

    def test_keys_differ_between_participants(self):
        """Section 3.4: each enrollment carries its own key."""
        c = self.commons("a", "b")
        self.assertNotEqual(c.enrollment_content("a")["key"], c.enrollment_content("b")["key"])

    def test_enroll_at_any_time_after_records_exist(self):
        """Section 6.2 enroll: a participant may be enrolled at any time and takes part fully."""
        c = self.commons("a", "b")
        old = self.admit(c, "a", "b")
        self.advanced(c, 1, lambda: c.enroll("late"))
        self.assertEqual(c.worklist("late")["items"], [])
        self.assertEqual(sorted(c.whoami("a")["others"]), ["b", "late"])
        new = self.admit(c, "a", ["b", "late"])
        self.assertEqual([i["record"]["id"] for i in self.present(c, "late")], [new["id"]])
        self.assertEqual(c.read_record("late", old["id"])["record"]["id"], old["id"])
        reply = self.admit(c, "late", "a", "note", causes=[new["id"]])
        self.assertEqual(reply["label"], "late-1")

    def test_name_taken_is_refused(self):
        """Section 6.2 enroll: a name already enrolled is refused name_taken."""
        c = self.commons("a")
        self.refuse_op(c, "name_taken", "enroll", "a", "--runtime", "other")
        self.assertEqual(c.status()["participants"]["a"]["runtime"], "scenario")

    def test_invalid_names_are_refused_invalid_argument(self):
        """Section 3.3: [a-z][a-z0-9-]{0,31}, not operator or commons."""
        c = self.commons()
        for name in (
            "Upper",
            "a" * 33,
            "1abc",
            "operator",
            "commons",
            "with_underscore",
            "dot.ted",
            "sp ace",
        ):
            with self.subTest(name=name):
                self.refuse_op(c, "invalid_argument", "enroll", name, "--runtime", "scenario")
                self.assertFalse(c.enrollment(name).exists())
                self.assertFalse(c.wrapper(name).exists())
        self.assertEqual(c.status()["participants"], {})

    def test_names_at_the_edges_of_the_pattern_are_accepted(self):
        """Section 3.3: one letter, 32 characters, digits and hyphens after the first letter."""
        c = self.commons()
        for name in ("z", "a" * 32, "r2-d2", "x-"):
            with self.subTest(name=name):
                self.assertEqual(c.enroll(name)["participant"], name)
        self.assertEqual(sorted(c.status()["participants"]), sorted(["z", "a" * 32, "r2-d2", "x-"]))

    def test_signal_command_must_be_a_json_array_of_1_to_16_strings(self):
        """Appendix A: a signal command is a JSON array of 1 to 16 strings."""
        c = self.commons()
        bad = [
            "[]",
            json.dumps(["x"] * 17),
            "[1]",
            '["ok", 2]',
            "not json",
            '"a string"',
            '{"a": "b"}',
        ]
        for n, command in enumerate(bad):
            with self.subTest(command=command):
                self.refuse_op(
                    c, "invalid_argument", "enroll", f"s{n}", "--signal-command", command
                )
                self.assertFalse(c.enrollment(f"s{n}").exists())
        sixteen = recording_command(self.root / "x") + ["pad"] * (
            16 - len(recording_command(self.root / "x"))
        )
        self.assertEqual(len(sixteen), 16)
        c.enroll("full", signal_command=sixteen)
        self.assertIs(c.status()["participants"]["full"]["signals"], True)
        self.refuse_op(c, "invalid_argument", "set-signal", "full", "--signal-command", "[]")

    def test_enroll_without_runtime_is_accepted(self):
        """Section 6.2 enroll: --runtime is optional."""
        c = self.commons()
        self.assertEqual(c.enroll("plain", runtime=None)["participant"], "plain")
        status = self.check_status(c.status(), c)
        self.assertEqual(status["participants"]["plain"]["runtime"], "unspecified")

    def test_set_signal_none_without_a_command_succeeds_and_appends_nothing(self):
        """Section 6.2 set-signal: --none for a participant with no command changes nothing."""
        c = self.commons("a")
        obj = self.unchanged(c, lambda: c.set_signal("a"))
        self.assertEqual((obj["participant"], obj["signals"]), ("a", False))


class Status(ScenarioCase):
    def test_status_counts_and_times(self):
        """Section 6.2 status: records, artifacts and per-participant worklist, owed and times."""
        c = self.commons("a", "b", "c")
        status = self.check_status(c.status(), c)
        for name in ("a", "b", "c"):
            entry = status["participants"][name]
            self.assertEqual(
                (
                    entry["worklist"],
                    entry["owed"],
                    entry["oldest_unreceived_ms"],
                    entry["last_wrote_ms"],
                    entry["last_read_ms"],
                ),
                (0, 0, None, None, None),
                name,
            )
        c.put_artifact("a", "x.txt", b"x\n")
        first = self.admit(c, "a", ["b", "c"], "request")
        with Window() as wrote:
            self.admit(c, "a", "b", "note")
        with Window() as read:
            self.present(c, "b", 1)
        with Window() as received:
            c.receive("b", first["id"])
        status = self.check_status(c.status(), c)
        self.assertEqual((status["records"], status["artifacts"]), (2, 1))
        a, b, cc = (status["participants"][n] for n in ("a", "b", "c"))
        self.assertEqual((a["worklist"], b["worklist"], cc["worklist"]), (0, 1, 1))
        self.assertEqual((a["owed"], b["owed"], cc["owed"]), (0, 1, 1))
        self.assertTrue(wrote.holds(a["last_wrote_ms"]), "section 6.2: its latest admission")
        self.assertTrue(received.holds(b["last_wrote_ms"]), "section 6.2: a reception is a write")
        self.assertIsNone(cc["last_wrote_ms"])
        self.assertTrue(read.holds(b["last_read_ms"]), "section 6.2: a worklist reply is a read")
        self.assertIsNone(cc["last_read_ms"])
        self.assertEqual(cc["oldest_unreceived_ms"], first["admitted_at_ms"])
        self.assertIsNone(a["oldest_unreceived_ms"])

    def test_last_read_moves_with_each_reading_command(self):
        """Section 6.2: last_read_ms follows whoami, worklist, watch, read and pending."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        steps = (
            ("whoami", lambda: c.whoami("b")),
            ("watch", lambda: self.ok(c.sym("b", "watch", "--seconds", 1))),
            ("read", lambda: c.read_record("b", record["id"])),
            ("pending", lambda: c.pending("b")),
            ("worklist", lambda: c.worklist("b")),
            ("worklist again", lambda: c.worklist("b")),
        )
        previous = c.status()["participants"]["b"]["last_read_ms"]
        self.assertIsNone(previous)
        for name, step in steps:
            with self.subTest(command=name):
                time.sleep(0.01)
                with Window() as w:
                    step()
                moved = c.status()["participants"]["b"]["last_read_ms"]
                self.assertTrue(w.holds(moved), f"{name} sets last_read_ms")
                self.assertGreaterEqual(moved, previous or 0)
                previous = moved
        self.assertIsNone(c.status()["participants"]["a"]["last_read_ms"])

    def test_status_is_the_same_with_an_enrollment(self):
        """Section 6.2: any participant may run status with its enrollment."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        as_operator = self.check_status(c.status(), c)
        as_participant = self.check_status(self.ok(c.sym("b", "status")), c)
        self.assertEqual(as_participant["journal"], as_operator["journal"])
        self.assertEqual(
            (as_participant["records"], as_participant["artifacts"]),
            (as_operator["records"], as_operator["artifacts"]),
        )
        self.assertEqual(sorted(as_participant["participants"]), ["a", "b"])

    def test_audit_runs_with_an_enrollment_too(self):
        """Section 6.2: audit accepts --commons or an enrollment."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        by_operator = self.check_audit_pass(self.ok(c.audit()))
        by_participant = self.check_audit_pass(self.ok(c.sym("a", "audit")))
        self.assertEqual(by_participant, by_operator)
        self.assertRegex(by_operator["hash"], HEX64_RE)


class ReadMarkers(ScenarioCase):
    def test_status_counts_only_regular_read_markers(self):
        c = self.commons("alice", "bob")
        marker = c.work("bob", "last-read")
        target = self.root / "unrelated"
        target.touch()
        before = target.stat().st_mtime_ns
        for kind in ("directory", "link", "file"):
            with self.subTest(kind=kind):
                if kind == "directory":
                    marker.mkdir()
                elif kind == "link":
                    marker.symlink_to(target)
                else:
                    marker.touch()
                try:
                    self.ok(c.sym("bob", "whoami"))
                    seen = self.ok(c.sym("alice", "status"))["participants"]["bob"]["last_read_ms"]
                    wanted = marker.stat().st_mtime_ns // 1_000_000 if kind == "file" else None
                    self.assertEqual(seen, wanted)
                    self.assertEqual(target.stat().st_mtime_ns, before)
                finally:
                    if kind == "directory":
                        marker.rmdir()
                    else:
                        marker.unlink()
