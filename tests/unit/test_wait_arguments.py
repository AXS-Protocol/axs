import unittest
from contextlib import closing
from unittest.mock import patch

from axs import commons, store
from axs.outcome import FailureError, Progress

from .support import Commons


class WaitArguments(unittest.TestCase):
    def test_explicit_zero_looks_once(self) -> None:
        self.check_wait("0", 0)

    def test_omitted_seconds_uses_thirty(self) -> None:
        self.check_wait(None, 30)

    def check_wait(self, text: str | None, seconds: int) -> None:
        c = Commons(self, "alice", "bob")
        rid = c.submit("alice", "bob")["id"]
        options = [] if text is None else ["--seconds", text]
        for name, command in (
            ("alice", ["await", rid, "--until", "received"]),
            ("bob", ["watch"]),
        ):
            with (
                self.subTest(command=command[0]),
                patch.object(commons, "time") as clock,
                patch.object(commons, "_poll", return_value=({}, False)) as poll,
            ):
                clock.monotonic.return_value = 1000
                ending = c.as_(name, *command, *options)
                self.assertEqual(ending.exit_status(), 1, ending.document())
                poll.assert_called_once()
                self.assertEqual(poll.call_args.args[1], 1000 + seconds)


class PollDeadline(unittest.TestCase):
    def setUp(self):
        self.c = Commons(self, "alice", "bob")
        self.rid = self.c.submit("alice", "bob")["id"]
        self.reader = store.Store.open(self.c.folder, Progress(), writable=False)
        self.addCleanup(self.reader.close)
        self.reader.conn.execute("PRAGMA busy_timeout = 50")

    def timeout(self):
        return self.reader.conn.execute("PRAGMA busy_timeout").fetchone()[0]

    def test_exclusive_lock_at_expiry_keeps_last_snapshot(self):
        snapshot = self.c.ok_as("alice", "receipt", self.rid)
        snapshot.pop("ok")
        with closing(self.c.connect()) as writer, patch.object(commons, "time") as clock:
            clock.monotonic.return_value = 0.0

            def lock(seconds):
                self.assertEqual(seconds, 0.25)
                writer.execute("BEGIN EXCLUSIVE")
                clock.monotonic.return_value = 1.0

            clock.sleep.side_effect = lock

            def observe():
                with self.reader.reading():
                    row = self.reader.record(self.rid)
                    return commons._receipt(self.reader, row)[0], False

            self.assertEqual(commons._poll(self.reader, 1.0, observe), (snapshot, False))
            clock.sleep.assert_called_once()
            self.assertEqual(self.timeout(), 0)
            self.assertTrue(writer.in_transaction)

    def test_final_change_wins_and_snapshot_rechecks_budget(self):
        with patch.object(commons, "time") as clock:
            clock.monotonic.return_value = 0.0
            clock.time_ns.return_value = 123000000
            version = self.reader.data_version
            probes = []
            snapshots = []

            def probe():
                probes.append(self.timeout())
                clock.monotonic.return_value += 0.125
                return version()

            def observe():
                snapshots.append(self.timeout())
                with self.reader.reading():
                    row = self.reader.record(self.rid)
                    receipt = commons._receipt(self.reader, row)[0]
                return receipt, receipt["state"] == "presented"

            def present(seconds):
                self.c.ok_as("bob", "worklist")
                clock.monotonic.return_value = 0.875

            clock.sleep.side_effect = present
            with patch.object(self.reader, "data_version", probe):
                receipt, ok = commons._poll(self.reader, 1.0, observe)
            self.assertTrue(ok)
            self.assertEqual(receipt["state"], "presented")
            self.assertEqual(probes, [1000, 125])
            self.assertEqual(snapshots, [875, 0])

    def test_lock_between_version_and_snapshot_keeps_latest_receipt(self):
        with closing(self.c.connect()) as writer, patch.object(commons, "time") as clock:
            clock.monotonic.return_value = 0.0
            clock.time_ns.return_value = 123000000

            def advance(seconds):
                if clock.monotonic.return_value == 0:
                    self.c.ok_as("bob", "worklist")
                    clock.monotonic.return_value = 0.5
                else:
                    self.c.submit("alice", "bob")
                    clock.monotonic.return_value = 1.0

            def observe():
                if clock.monotonic.return_value == 1.0:
                    writer.execute("BEGIN EXCLUSIVE")
                with self.reader.reading():
                    row = self.reader.record(self.rid)
                    return commons._receipt(self.reader, row)[0], False

            clock.sleep.side_effect = advance
            receipt, reached = commons._poll(self.reader, 1.0, observe)
            self.assertFalse(reached)
            self.assertTrue(writer.in_transaction)
            self.assertEqual(receipt["state"], "presented")
            self.assertEqual(
                receipt["observed_position"], receipt["recipients"]["bob"]["presented"]["position"]
            )

    def test_no_snapshot_and_non_lock_failures_are_not_deadlines(self):
        with closing(self.c.connect()) as writer:
            writer.execute("BEGIN EXCLUSIVE")
            with self.assertRaises(FailureError) as failure:
                commons._poll(self.reader, 0.0, lambda: self.fail("no snapshot"))
            self.assertEqual(failure.exception.failure.code, "storage_busy")
        for code, budget in (("storage_error", 1.0), ("storage_busy", 30.0)):
            with self.subTest(code=code), patch.object(commons, "time") as clock:
                clock.monotonic.return_value = 0
                with (
                    patch.object(
                        self.reader,
                        "data_version",
                        side_effect=[
                            1,
                            FailureError(code, "no", "error"),
                            AssertionError(f"poll continued after swallowing {code}"),
                        ],
                    ),
                    self.assertRaises(FailureError) as failure,
                ):
                    commons._poll(self.reader, budget, lambda: ({}, False))
                self.assertEqual(failure.exception.failure.code, code)
                self.assertEqual(self.timeout(), min(budget * 1000, 10000))
