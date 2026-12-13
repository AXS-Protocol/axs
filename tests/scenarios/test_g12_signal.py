"""G12 a signal is only a signal: fixed text, durable intent, no record's state changed."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from .harness import (
    SIGNAL_TEXT_RE,
    SIGNAL_TIMEOUT,
    ScenarioCase,
    Window,
    chattering_command,
    exiting_command,
    find_event_time,
    new_id,
    recorded_lines,
    recording_command,
    sleeping_command,
    slow,
    without,
)


class Signal(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.lines = self.root / "signals.jsonl"
        self.c = self.commons("a", "c")
        self.c.enroll("b", signal_command=recording_command(self.lines))

    def signal(self, sender, to, outcome):
        obj = self.advanced(self.c, 2, lambda: self.ok(self.c.sym(sender, "signal", to)))
        signal = self.check_signal(obj, to)
        self.assertEqual(signal["outcome"], outcome)
        return signal

    def test_signal_and_refusal_counts_belong_to_their_participants(self):
        c = self.c
        c.enroll("d", signal_command=exiting_command(3))
        with Window() as window:
            self.signal("a", "b", "queued")
            self.signal("a", "d", "failed")
            for _ in range(2):
                self.refuse(c, "signal_too_soon", "a", "signal", "b")
        before = c.head()
        status = c.status()["participants"]
        self.assertIn("signals_by", status["a"])
        sending = status["a"]["signals_by"]
        self.assertEqual(without(sending, "last_ms"), {"queued": 1, "failed": 1, "unknown": 0})
        self.assertTrue(window.holds(sending["last_ms"]))
        self.assertEqual(status["b"]["signals_to"]["queued"], 1)
        self.assertEqual(status["d"]["signals_to"]["failed"], 1)
        self.assertEqual(
            status["c"]["signals_by"], {"queued": 0, "failed": 0, "unknown": 0, "last_ms": None}
        )
        refused = status["a"]["refusals"]
        self.assertEqual(refused["by_command"], {"signal": {"signal_too_soon": 2}})
        self.assertTrue(window.holds(refused["last_ms"]))
        self.assertEqual(status["b"]["refusals"], {"by_command": {}, "last_ms": None})
        self.assertEqual(c.head(), before)

    def test_audit_counts_each_event_type_once(self):
        self.signal("a", "b", "queued")
        audit = self.ok(self.c.audit())
        self.assertEqual(
            audit.get("events_by_type"),
            {
                "commons.created": 1,
                "participant.enrolled": 3,
                "signal.intended": 1,
                "signal.outcome": 1,
            },
        )
        self.assertEqual(sum(audit["events_by_type"].values()), audit["events"])

    def test_admission_signals_only_new_work_for_configured_recipients(self):
        c = self.c
        c.enroll("d", signal_command=exiting_command(2))
        sent = self.ok(c.submit("a", ["b", "c", "d"], body="notice"))
        self.assertEqual(sent.get("signals"), {"b": "queued", "d": "failed"})
        self.assertEqual(len(recorded_lines(self.lines)), 1)
        before = c.head()
        again = self.ok(c.submit("a", ["b", "c", "d"], body="notice", id=sent["record"]["id"]))
        self.assertTrue(again["duplicate"])
        self.assertNotIn("signals", again)
        self.assertEqual(c.head(), before)
        self.refuse(c, "signal_too_soon", "a", "signal", "b")
        second = self.ok(c.submit("c", ["b", "d"]))
        self.assertEqual(second["signals"], {"b": "skipped", "d": "skipped"})
        self.assertEqual(len(recorded_lines(self.lines)), 1)
        self.assertEqual(len(self.present(c, "b")), 2)
        third = self.ok(c.submit("a", "b"))
        self.assertEqual(third["signals"], {"b": "queued"})
        lines = recorded_lines(self.lines)
        self.assertEqual(len(lines), 2)
        self.assertNotEqual(lines[0], lines[1])
        for line in lines:
            self.assertEqual(len(line), 1)
            self.assertRegex(line[0], SIGNAL_TEXT_RE)
        self.assertNotIn("signals", self.ok(c.submit("a", "c")))

    def test_resubmit_signals_only_on_first_admission(self):
        c = self.c
        rid = new_id()
        self.killed(c.submit("a", "b", id=rid, fault="die_before_commit", raw=True))
        self.assertEqual(recorded_lines(self.lines), [])
        result = self.ok(c.sym("a", "resubmit", rid))
        self.assertEqual(result.get("signals"), {"b": "queued"})
        self.assertEqual(len(recorded_lines(self.lines)), 1)
        c.whoami("b")
        rid = new_id()
        self.killed(c.submit("a", "b", id=rid, fault="die_after_commit", raw=True))
        duplicate = self.ok(c.sym("a", "resubmit", rid))
        self.assertTrue(duplicate["duplicate"])
        self.assertNotIn("signals", duplicate)
        self.assertEqual(len(recorded_lines(self.lines)), 1)

    def test_configured_recipients_run_together(self):
        c = self.c
        c.enroll("d")
        code = (
            "import pathlib,sys,time\n"
            "pathlib.Path(sys.argv[1]).touch()\n"
            "deadline = time.monotonic() + 4\n"
            "while not pathlib.Path(sys.argv[2]).exists():\n"
            "    if time.monotonic() >= deadline: sys.exit(2)\n"
            "    time.sleep(0.01)\n"
        )
        for me, peer in (("b", "d"), ("d", "b")):
            c.set_signal(
                me, [sys.executable, "-c", code, str(self.root / me), str(self.root / peer)]
            )
        result = self.ok(c.submit("a", ["b", "d"]))
        self.assertEqual(result.get("signals"), {"b": "queued", "d": "queued"})

    def test_signal_runs_the_command_with_the_fixed_text_as_last_argument(self):
        """Section 8: "AXS: worklist <16 hex>" is the last argument; queued; two events."""
        signal = self.signal("a", "b", "queued")
        lines = recorded_lines(self.lines)
        self.assertEqual(len(lines), 1, "the command ran once")
        self.assertEqual(len(lines[0]), 1, "AXS appends exactly one argument")
        match = SIGNAL_TEXT_RE.match(lines[0][0])
        self.assertIsNotNone(match, f"the text is fixed (section 8): {lines[0][0]!r}")
        self.assertEqual(match.group(1), signal["nonce"])

    def test_signal_changes_no_records_state(self):
        """G12: before and after a signal, every receipt and every count is the same."""
        self.c.set_signal("b")
        shown = self.admit(self.c, "a", "b", "request")
        self.present(self.c, "b")
        waiting = self.admit(self.c, "c", "b", "note")
        self.c.set_signal("b", recording_command(self.lines))
        before = {
            r: without(self.c.receipt("a", r), "observed_position")
            for r in (shown["id"], waiting["id"])
        }
        whoami = without(self.c.whoami("b"), "version")
        records = self.c.status()["records"]
        self.signal("a", "b", "queued")
        after = {
            r: without(self.c.receipt("a", r), "observed_position")
            for r in (shown["id"], waiting["id"])
        }
        self.assertEqual(after, before)
        self.assertEqual(without(self.c.whoami("b"), "version"), whoami)
        self.assertEqual(self.c.status()["records"], records)
        self.assertEqual(after[waiting["id"]]["state"], "admitted", "a signal presents nothing")

    def test_command_ending_with_status_3_gives_failed(self):
        """Section 8: any status other than 0 is failed; the attempt is still journalled twice."""
        self.c.set_signal("b", exiting_command(3))
        self.signal("a", "b", "failed")

    def test_command_that_cannot_be_started_gives_failed(self):
        """Section 8: a command that could not be started is failed."""
        self.c.set_signal("b", [str(self.root / "no-such-program"), "argument"])
        self.signal("a", "b", "failed")

    def test_failed_signal_counts_toward_the_minute(self):
        """Section 8: the minute counts from the latest intent, whatever its outcome."""
        self.c.set_signal("b", exiting_command(3))
        self.signal("a", "b", "failed")
        self.c.set_signal("b", recording_command(self.lines))
        self.refuse(self.c, "signal_too_soon", "c", "signal", "b")
        self.assertEqual(recorded_lines(self.lines), [])

    def test_second_signal_within_a_minute_is_refused_signal_too_soon(self):
        """Section 8: at most one signal a minute per participant; the refusal runs nothing."""
        self.signal("a", "b", "queued")
        self.refuse(self.c, "signal_too_soon", "a", "signal", "b")
        self.refuse(self.c, "signal_too_soon", "c", "signal", "b")
        self.assertEqual(len(recorded_lines(self.lines)), 1)

    @slow("holds the write lock while the signal outcome is being recorded")
    def test_busy_outcome_leaves_intent_without_a_signal_receipt(self):
        """Sections 8 and 10: the intent survives exit 4 and blocks a second invocation."""
        started = self.root / "started"
        release = self.root / "release"
        code = """
import json, pathlib, sys, time
pathlib.Path(sys.argv[1]).touch()
deadline = time.monotonic() + 25
while not pathlib.Path(sys.argv[2]).exists():
    if time.monotonic() >= deadline:
        sys.exit(1)
    time.sleep(0.01)
with open(sys.argv[3], "a") as log:
    print(json.dumps(sys.argv[4:]), file=log)
"""
        c = self.c
        c.set_signal("b", [sys.executable, "-c", code, str(started), str(release), str(self.lines)])
        before = c.status()
        audit = self.check_audit_pass(self.ok(c.audit()))
        with ThreadPoolExecutor(max_workers=1) as pool, Window() as window:
            pending = pool.submit(c.sym, "a", "signal", "b", timeout=60)
            try:
                deadline = time.monotonic() + 20
                while not started.exists():
                    self.assertFalse(pending.done(), "signal ended before its command ran")
                    self.assertLess(time.monotonic(), deadline, "signal command did not start")
                    time.sleep(0.01)
                with closing(sqlite3.connect(c.store, timeout=0, isolation_level=None)) as lock:
                    lock.execute("BEGIN IMMEDIATE")
                    intent = c.head()
                    release.touch()
                    reply = pending.result(timeout=60)
            finally:
                release.touch()
        failure = self.failure(reply, "storage_busy", status=4)
        self.assertEqual(failure["committed"], "unknown")
        self.assertIn("axs status", failure["next"])
        self.assertIn("axs receipt RECORD", failure["next"])
        self.assertIn("do not repeat", failure["next"].lower())
        lines = recorded_lines(self.lines)
        self.assertEqual(len(lines), 1)
        self.assertEqual(len(lines[0]), 1)
        match = SIGNAL_TEXT_RE.fullmatch(lines[0][0])
        self.assertIsNotNone(match)
        nonce = match.group(1)
        self.assertEqual(intent[0], before["journal"]["position"] + 1)
        self.assertIsNotNone(
            find_event_time(
                intent[1],
                intent[0],
                "signal.intended",
                {"nonce": nonce, "to": "b", "by": "a"},
                before["journal"]["hash"],
                window.start - Window.SLACK_MS,
                window.end + Window.SLACK_MS,
            )
        )
        self.assertIn("signals_by", before["participants"]["a"])
        unknown = {"queued": 0, "failed": 0, "unknown": 1, "last_ms": None}
        for status in (c.status(), self.ok(c.sym("a", "status"))):
            unknown["last_ms"] = status["participants"]["a"]["signals_by"]["last_ms"]
            self.assertTrue(window.holds(unknown["last_ms"]))
            before["participants"]["a"]["signals_by"] = unknown
            before["participants"]["b"]["signals_to"] = unknown
            self.assertEqual(status["journal"], {"position": intent[0], "hash": intent[1]})
            self.assertEqual(without(status, "journal"), without(before, "journal"))
        audit["events_by_type"]["signal.intended"] = 1
        for report in (c.audit(), c.sym("a", "audit")):
            after = self.check_audit_pass(self.ok(report))
            self.assertEqual(
                after,
                {**audit, "events": audit["events"] + 1, "position": intent[0], "hash": intent[1]},
            )
        self.refuse(c, "signal_too_soon", "a", "signal", "b")
        self.assertEqual(recorded_lines(self.lines), lines)

    def test_limit_is_per_participant(self):
        """Section 8: signalling one participant does not hold back a signal to another."""
        other = self.root / "other.jsonl"
        self.c.set_signal("c", recording_command(other))
        first = self.signal("a", "b", "queued")
        second = self.signal("a", "c", "queued")
        self.assertNotEqual(first["nonce"], second["nonce"])
        self.assertEqual(len(recorded_lines(other)), 1)

    def test_participant_without_a_signal_command_is_refused_signal_unsupported(self):
        """Section 8: without a signal command the request is refused signal_unsupported."""
        self.refuse(self.c, "signal_unsupported", "b", "signal", "a")

    def test_set_signal_none_removes_the_command(self):
        """Section 6.2 set-signal --none: the participant can no longer be signalled."""
        obj = self.advanced(self.c, 1, lambda: self.c.set_signal("b"))
        self.assertEqual((obj["participant"], obj["signals"]), ("b", False))
        self.assertIs(self.c.status()["participants"]["b"]["signals"], False)
        self.refuse(self.c, "signal_unsupported", "a", "signal", "b")
        self.assertEqual(recorded_lines(self.lines), [])

    def test_set_signal_gives_a_command_to_a_participant_enrolled_without_one(self):
        """Section 6.2 set-signal --signal-command: the participant can then be signalled."""
        other = self.root / "a.jsonl"
        self.assertIs(self.c.status()["participants"]["a"]["signals"], False)
        obj = self.advanced(self.c, 1, lambda: self.c.set_signal("a", recording_command(other)))
        self.assertEqual((obj["participant"], obj["signals"]), ("a", True))
        self.assertIs(self.c.status()["participants"]["a"]["signals"], True)
        self.signal("c", "a", "queued")
        self.assertEqual(len(recorded_lines(other)), 1)

    def test_signal_to_an_unknown_participant_is_refused_unknown_participant(self):
        """Section 10: a name never enrolled is unknown_participant."""
        self.refuse(self.c, "unknown_participant", "a", "signal", "nobody")

    def test_signal_commands_output_does_not_reach_standard_output(self):
        """Appendix A: nothing but the reply's JSON object is written to standard output."""
        self.c.set_signal("b", chattering_command(self.lines))
        reply = self.c.sym("a", "signal", "b")
        obj = self.ok(reply)
        self.assertNotIn("leak", obj)
        self.check_signal(obj, "b")
        self.assertEqual(json.loads(reply.out.decode("utf-8")), obj)

    @slow("waits for the 30-second signal limit")
    def test_command_running_past_the_limit_gives_unknown(self):
        """Section 8: a command running past 30 seconds gives unknown; both events written."""
        self.c.set_signal("b", sleeping_command(SIGNAL_TIMEOUT * 3))
        before = self.c.head()
        reply = self.c.sym("a", "signal", "b", timeout=SIGNAL_TIMEOUT * 4)
        obj = self.ok(reply)
        self.assertEqual(self.check_signal(obj, "b")["outcome"], "unknown")
        self.assertGreaterEqual(reply.seconds, SIGNAL_TIMEOUT - 1, "the limit is 30 seconds")
        self.assertLess(
            reply.seconds, SIGNAL_TIMEOUT * 2, "the command is not waited for past the limit"
        )
        self.assertEqual(self.c.head()[0], before[0] + 2)
