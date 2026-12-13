"""Crashes at commit and interruptions during draft cleanup."""

from __future__ import annotations

import sys
import unittest
from types import CodeType, FrameType

from axs import cli, commons, enrollment
from axs.store import Transaction

from .support import Commons, environment, run_axs

RECORD_ID = "c0c1c2c3-1111-4222-8333-444455556666"


class Crash(unittest.TestCase):
    """A draft survives a crash; resubmit admits it exactly once (G3, G4)."""

    def setUp(self) -> None:
        self.c = Commons(self, "alice", "bob")
        self.env = environment(AXS_ENROLLMENT=self.c.enrollment("alice"))
        self.argv = [
            "submit",
            "--to",
            "bob",
            "--kind",
            "note",
            "--body",
            "crash",
            "--id",
            RECORD_ID,
        ]

    def crash(self, stage: str) -> None:
        env = dict(self.env, AXS_FAULT=stage)
        status, document, raw = run_axs(self.argv, env=env)
        self.assertEqual((status, raw), (137, b""))
        self.assertEqual(document, {})
        self.assertEqual(self.c.drafts("alice"), [f"{RECORD_ID}.json"])

    def test_die_before_commit(self) -> None:
        self.crash("die_before_commit")
        status, document, _ = run_axs(["read", RECORD_ID], env=self.env)
        self.assertEqual((status, document["refusal"]["code"]), (2, "unknown_record"))
        status, document, _ = run_axs(["drafts"], env=self.env)
        self.assertEqual([draft["id"] for draft in document["drafts"]], [RECORD_ID])
        status, document, _ = run_axs(["resubmit", RECORD_ID], env=self.env)
        self.assertEqual((status, document["duplicate"]), (0, False), document)
        self.assertEqual(document["record"]["label"], "alice-1")
        self.assertEqual(self.c.drafts("alice"), [])
        self.assertEqual(self.c.query("SELECT count(*) FROM records")[0][0], 1)
        self.assertEqual(len(self.c.events("record.admitted")), 1)

    def test_die_after_commit(self) -> None:
        self.crash("die_after_commit")
        status, observed, _ = run_axs(["read", RECORD_ID], env=self.env)
        self.assertEqual(status, 0)
        self.assertEqual(observed["record"]["id"], RECORD_ID)
        position = self.c.query("SELECT position FROM records WHERE id = ?", RECORD_ID)[0][0]
        status, document, _ = run_axs(["resubmit", RECORD_ID], env=self.env)
        self.assertEqual((status, document["duplicate"]), (0, True), document)
        self.assertEqual(document["record"]["position"], position)
        self.assertEqual(self.c.drafts("alice"), [])
        status, document, _ = run_axs(["resubmit", RECORD_ID], env=self.env)
        self.assertEqual((status, document["refusal"]["code"]), (2, "unknown_draft"))
        self.assertEqual(len(self.c.events("record.admitted")), 1)

    def test_fault_aid_is_ignored_elsewhere(self) -> None:
        env = dict(self.env, AXS_FAULT="die_before_commit")
        status, _, _ = run_axs(["whoami"], env=env)
        self.assertEqual(status, 0)
        status, _, _ = run_axs(["enroll", "--commons", self.c.folder, "carol"], env=env)
        self.assertEqual(status, 0)


class InterruptedAdmission(unittest.TestCase):
    def test_hint_through_cleanup(self) -> None:
        for command, handler in (("submit", cli._submit), ("resubmit", cli._resubmit)):
            for function, event, action, kept in (
                (Transaction.commit, "line", "resubmit", True),
                (Transaction.commit, "return", "resubmit", True),
                (commons._remove_draft, "call", "resubmit", True),
                (enrollment.remove_draft, "call", "read", True),
                (enrollment.remove_draft, "return", "read", False),
                (commons._remove_draft, "return", "read", False),
                (commons._admitted, "return", "read", False),
                (handler, "return", "read", False),
            ):
                for explicit in (False, True):
                    point = f"{function.__module__}.{function.__qualname__} {event}"
                    with self.subTest(command=command, point=point, explicit=explicit):
                        self.check_hint(command, explicit, function.__code__, event, action, kept)

    def check_hint(
        self, command: str, explicit: bool, target: CodeType, event: str, action: str, kept: bool
    ) -> None:
        c = Commons(self, "alice", "bob")
        argv = ["submit", "--to", "bob", "--kind", "note", "--body", "held"]
        if explicit:
            argv.extend(["--id", RECORD_ID])
        if command == "resubmit":
            env = environment(AXS_ENROLLMENT=c.enrollment("alice"), AXS_FAULT="die_before_commit")
            self.assertEqual(run_axs(argv, env=env, timeout=10)[0], 137)
            (draft,) = c.ok_as("alice", "drafts")["drafts"]
            argv = ["resubmit", draft["id"]]

        def interrupt(frame: FrameType, kind: str, arg: object) -> object:
            if frame.f_code is target:
                if kind == event:
                    if kind == "line" and not frame.f_locals["self"]._progress.commit_attempted:
                        return interrupt
                    raise KeyboardInterrupt
                return interrupt
            return None

        start = c.head()
        previous = sys.gettrace()
        try:
            sys.settrace(interrupt)
            result = c.as_("alice", *argv)
        finally:
            sys.settrace(previous)
        self.assertEqual(result.exit_status(), 4, result.document())
        failure = result.document()["failure"]
        self.assertEqual((failure["code"], failure["committed"]), ("storage_error", "unknown"))
        head = c.head()
        committed = event != "line"
        self.assertEqual(head[0], start[0] + int(committed))
        hint = failure["next"]
        record_id = hint.rsplit(" ", 1)[-1]
        self.assertEqual(hint, f"axs {action} {record_id}")
        if explicit:
            self.assertEqual(record_id, RECORD_ID)
        drafts = [d["id"] for d in c.ok_as("alice", "drafts")["drafts"]]
        self.assertEqual(drafts, [record_id] if kept else [])
        reply = c.ok_as("alice", action, record_id)
        record = c.ok_as("bob", "read", "alice-1")["record"]
        self.assertEqual(record["id"], record_id)
        self.assertEqual(record["body"], "held")
        self.assertEqual(reply["record"]["id"], record_id)
        if action == "resubmit":
            self.assertIs(reply["duplicate"], committed)
            self.assertEqual(reply["record"]["position"], start[0] + 1)
            self.assertEqual(c.drafts("alice"), [])
        else:
            self.assertEqual(reply["record"], record)
        self.assertEqual(len(c.events("record.admitted")), 1)
        if committed:
            self.assertEqual(c.head(), head)


if __name__ == "__main__":
    unittest.main()
