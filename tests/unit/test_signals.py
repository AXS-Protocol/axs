from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from axs import commons, store, vocabulary
from axs.outcome import FailureError, Progress, Refusal, Success

from .support import Commons


class Signals(unittest.TestCase):
    """signal: intent and outcome journalled, fixed text, once a minute."""

    UNKNOWN_HINT = (
        "Check the commons with axs status. It shows totals, not the outcome of this attempt. "
        "Read the receipt of the record the signal was about with axs receipt RECORD. "
        "Do not repeat this signal: what waits is in the worklist "
        "whether or not a signal arrives."
    )

    def setUp(self) -> None:
        self.c = Commons(self, "alice")
        self.log = Path(self.c.temporary, "signals.log")
        recorder = [
            sys.executable,
            "-c",
            "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + '\\n')",
            str(self.log),
        ]
        self.c.enroll("bob", "--signal-command", json.dumps(recorder))

    def test_batch_collects_each_command_under_one_deadline(self) -> None:
        pause = [sys.executable, "-c", "import time; time.sleep(10)"]
        commands = {
            "a": pause,
            "b": [sys.executable, "-c", "pass"],
            "c": [str(self.log)],
            "d": pause,
        }
        start = time.monotonic()
        outcomes = commons.signal.run(commands, start + 1.0)
        self.assertEqual(outcomes, {"a": "unknown", "b": "queued", "c": "failed", "d": "unknown"})
        self.assertLess(time.monotonic() - start, 1.9)

    def test_exit_first_observed_at_expiry_is_unknown(self) -> None:
        with (
            mock.patch.object(commons.signal, "time") as clock,
            mock.patch.object(commons.signal.subprocess, "Popen") as start,
        ):
            clock.monotonic.return_value = 0.0

            def finish(timeout=None):
                clock.monotonic.return_value = 1.0
                return 0

            start.return_value.wait.side_effect = finish
            start.return_value.poll.side_effect = finish
            result = commons.signal.run({"bob": ["test"]}, 1.0)
        self.assertEqual(result, {"bob": "unknown"})

    def test_cleanup_does_not_grant_another_wait_at_expiry(self) -> None:
        child = mock.Mock()
        with (
            mock.patch.object(commons.signal, "time") as clock,
            mock.patch.object(commons.signal.os, "killpg") as kill,
            mock.patch.object(commons.signal.subprocess, "Popen") as start,
        ):
            clock.monotonic.return_value = 0.0

            def launch(*args, **kwargs):
                clock.monotonic.return_value = 1.0
                return child

            start.side_effect = launch
            child.poll.return_value = None
            commons.signal.run({"bob": ["test"]}, 1.0)
        kill.assert_called_once()
        for call in child.wait.call_args_list:
            self.assertEqual(call.kwargs["timeout"], 0.0)

    def test_expired_outcome_rolls_back_and_leaves_the_intent_unknown(self) -> None:
        save = store.Store.signal_outcome
        with mock.patch.object(time, "monotonic", return_value=0.0) as clock:

            def expire(opened, *args):
                save(opened, *args)
                clock.return_value = vocabulary.SIGNAL_TIMEOUT_SECONDS

            with mock.patch.object(store.Store, "signal_outcome", expire):
                reply = self.c.ok_as(
                    "alice", "submit", "--to", "bob", "--kind", "note", "--body", "one"
                )
        self.assertEqual(reply["signals"], {"bob": "unknown"})
        self.assertEqual(len(self.c.events("signal.intended")), 1)
        self.assertEqual(self.c.events("signal.outcome"), [])

    def test_failed_automatic_intent_does_not_launch_or_undo_admission(self) -> None:
        busy = FailureError("storage_busy", "no", "journal busy")
        with mock.patch.object(store.Store, "intend_signal", side_effect=busy):
            reply = self.c.ok_as(
                "alice", "submit", "--to", "bob", "--kind", "note", "--body", "one"
            )
        self.assertEqual(reply.get("signals"), {"bob": "not_sent"})
        self.assertEqual(len(self.c.events("record.admitted")), 1)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.c.events("signal.intended"), [])

    def test_signal_does_not_identify_sender_session_to_recipient(self) -> None:
        with mock.patch.dict(os.environ, AXS_SESSION="session:private"):
            reply = commons.signal.run(
                {
                    "bob": [
                        sys.executable,
                        "-c",
                        "import os, sys; sys.exit('AXS_SESSION' in os.environ)",
                    ]
                },
                time.monotonic() + 5,
            )
        self.assertEqual(reply, {"bob": "queued"})

    def test_command_removed_between_admission_and_intent(self) -> None:
        prepare = commons._prepare_signal

        def remove(*args):
            self.c.ok("set-signal", "--commons", self.c.folder, "bob", "--none")
            return prepare(*args)

        with mock.patch.object(commons, "_prepare_signal", side_effect=remove):
            reply = self.c.ok_as(
                "alice", "submit", "--to", "bob", "--kind", "note", "--body", "one"
            )
        self.assertNotIn("signals", reply)
        self.assertFalse(self.log.exists())
        self.assertEqual(self.c.events("signal.intended"), [])

    def test_unknown_intent_commit_never_launches(self) -> None:
        commit = store.Transaction.commit

        def lose_response(transaction):
            commit(transaction)
            if self.c.events("signal.intended"):
                raise FailureError("storage_error", "unknown", "commit response lost")

        with mock.patch.object(store.Transaction, "commit", lose_response):
            reply = self.c.ok_as(
                "alice", "submit", "--to", "bob", "--kind", "note", "--body", "one"
            )
        self.assertEqual(reply["signals"], {"bob": "unknown"})
        self.assertFalse(self.log.exists())
        self.assertEqual(len(self.c.events("signal.intended")), 1)
        self.assertEqual(self.c.events("signal.outcome"), [])

    def test_automatic_command_observation_lost_after_intent(self) -> None:
        with mock.patch.object(commons.signal, "run", side_effect=OSError("wait lost")) as run:
            reply = self.c.ok_as(
                "alice", "submit", "--to", "bob", "--kind", "note", "--body", "one"
            )
        run.assert_called_once()
        self.assertEqual(reply.get("signals"), {"bob": "unknown"})
        self.assertEqual(len(self.c.events("record.admitted")), 1)
        (intent,) = self.c.events("signal.intended")
        self.assertEqual(
            self.c.events("signal.outcome"), [{"nonce": intent["nonce"], "outcome": "unknown"}]
        )

    def test_unrecorded_automatic_outcome_keeps_the_intent(self) -> None:
        busy = FailureError("storage_busy", "no", "journal busy")
        with mock.patch.object(store.Store, "signal_outcome", side_effect=busy):
            reply = self.c.ok_as(
                "alice", "submit", "--to", "bob", "--kind", "note", "--body", "one"
            )
        self.assertEqual(reply.get("signals"), {"bob": "unknown"})
        self.assertEqual(len(self.c.events("record.admitted")), 1)
        self.assertEqual(len(self.c.events("signal.intended")), 1)
        self.assertEqual(self.c.events("signal.outcome"), [])
        self.assertEqual(len(self.log.read_text().splitlines()), 1)

    def test_queued_signal_is_journalled_and_recorded(self) -> None:
        c = self.c
        sent = c.ok_as("alice", "signal", "bob")["signal"]
        self.assertEqual(sent["outcome"], "queued")
        self.assertRegex(sent["nonce"], r"^[0-9a-f]{16}$")
        self.assertEqual(self.log.read_text(), f"AXS: worklist {sent['nonce']}\n")
        self.assertEqual(
            c.events("signal.intended"), [{"nonce": sent["nonce"], "to": "bob", "by": "alice"}]
        )
        self.assertEqual(
            c.events("signal.outcome"), [{"nonce": sent["nonce"], "outcome": "queued"}]
        )
        c.refused_as("alice", "signal_too_soon", "signal", "bob")
        c.refused_as("alice", "signal_unsupported", "signal", "alice")
        c.refused_as("alice", "unknown_participant", "signal", "nobody")

    def test_signal_intent_commit_denied(self) -> None:
        def authorize(action, operation, *_):
            if action == sqlite3.SQLITE_TRANSACTION and operation == "COMMIT":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        conn = store.connect(self.c.folder, writable=True)
        conn.set_authorizer(authorize)
        with mock.patch.object(store, "connect", return_value=conn):
            ended = self.c.as_("alice", "signal", "bob")
        self.assertFalse(self.log.exists())
        self.assertEqual(self.c.events("signal.intended"), [])
        self.assertEqual(ended.exit_status(), 4)
        self.assertEqual(ended.document()["failure"]["next"], self.UNKNOWN_HINT)

    def test_signal_interrupted_after_intent(self) -> None:
        with mock.patch.object(commons.signal, "run", side_effect=KeyboardInterrupt):
            ended = self.c.as_("alice", "signal", "bob")
        self.assertEqual(len(self.c.events("signal.intended")), 1)
        self.assertEqual(self.c.events("signal.outcome"), [])
        self.assertEqual(ended.exit_status(), 4)
        self.assertEqual(ended.document()["failure"]["next"], self.UNKNOWN_HINT)

    def test_signal_outcome_not_journalled(self) -> None:
        busy = FailureError("storage_busy", "no", "journal busy")
        with mock.patch.object(store.Store, "signal_outcome", side_effect=busy):
            ended = self.c.as_("alice", "signal", "bob")
        failure = ended.document()["failure"]
        self.assertEqual((ended.exit_status(), failure["committed"]), (4, "unknown"))
        (intent,) = self.c.events("signal.intended")
        self.assertEqual(self.log.read_text(), f"AXS: worklist {intent['nonce']}\n")
        self.assertEqual(self.c.events("signal.outcome"), [])
        self.assertEqual(failure["next"], self.UNKNOWN_HINT)

    def test_the_minute_counts_from_the_latest_intent(self) -> None:
        c = self.c
        progress = Progress()
        clock = iter([1_000_000, 1_000_000, 1_059_999, 1_060_000, 1_060_000, 1_060_000])
        context = commons.Context.for_enrollment(c.enrollment("alice"), progress)
        context.clock = lambda: next(clock)
        self.assertIsInstance(commons.send_signal(context, "bob", 10.0), Success)
        refused = commons.send_signal(context, "bob", 10.0)
        assert isinstance(refused, Refusal)
        self.assertEqual(refused.code, "signal_too_soon")
        self.assertIsInstance(commons.send_signal(context, "bob", 10.0), Success)

    def test_outcomes_of_other_commands(self) -> None:
        c = self.c
        for name, command, outcome in (
            ("carol", ["/bin/sh", "-c", "exit 3"], "failed"),
            ("dave", [str(Path(c.temporary, "missing-program"))], "failed"),
        ):
            c.enroll(name, "--signal-command", json.dumps(command))
            with self.subTest(name=name):
                self.assertEqual(c.ok_as("alice", "signal", name)["signal"]["outcome"], outcome)

    def test_set_signal(self) -> None:
        c = self.c
        c.enroll("carol")
        head = c.head()
        self.assertEqual(
            c.ok("set-signal", "--commons", c.folder, "carol", "--none"),
            {"ok": True, "participant": "carol", "signals": False},
        )
        self.assertEqual(c.head(), head)
        c.ok("set-signal", "--commons", c.folder, "carol", "--signal-command", '["/bin/true"]')
        self.assertEqual(c.events("participant.signal_set")[-1], {"name": "carol", "signals": True})
        c.ok("set-signal", "--commons", c.folder, "carol", "--signal-command", '["/bin/true"]')
        self.assertEqual(len(c.events("participant.signal_set")), 2, "replacing a command appends")
        self.assertTrue(c.ok("status", "--commons", c.folder)["participants"]["carol"]["signals"])
        c.ok("set-signal", "--commons", c.folder, "carol", "--none")
        self.assertEqual(
            c.events("participant.signal_set")[-1], {"name": "carol", "signals": False}
        )
        self.assertFalse(c.ok("status", "--commons", c.folder)["participants"]["carol"]["signals"])
        ended = c.run("set-signal", "--commons", c.folder, "nobody", "--none")
        self.assertEqual(ended.document()["refusal"]["code"], "unknown_participant")
        ended = c.run("set-signal", "--commons", c.folder, "carol", "--signal-command", "[]")
        self.assertEqual(ended.document()["refusal"]["code"], "invalid_argument")
