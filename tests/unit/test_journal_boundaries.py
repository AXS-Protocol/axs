from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from axs import commons, store
from axs.canonical import JsonObject
from axs.outcome import Progress

from .support import Commons, run_axs


class JournalBoundaries(unittest.TestCase):
    def setUp(self) -> None:
        self.c = Commons(self, "alice", "bob")

    def test_reader_blocks_commit_after_submit_has_written(self) -> None:
        c = self.c
        head = c.head()
        trace: list[str] = []
        connect = store.connect

        def traced(folder: str, *, writable: bool) -> sqlite3.Connection:
            conn = connect(folder, writable=writable, timeout=0.05)
            if writable:
                conn.set_trace_callback(trace.append)
            return conn

        with closing(c.connect()) as reader, patch.object(store, "connect", traced):
            reader.execute("BEGIN")
            reader.execute("SELECT position FROM events").fetchall()
            ended = c.as_("alice", "submit", "--to", "bob", "--kind", "note", "--body", "held")
        self.assertIn("COMMIT", trace)
        failure = ended.document()["failure"]
        assert isinstance(failure, dict)
        self.assertEqual(
            (failure["code"], failure["committed"], ended.exit_status()), ("storage_busy", "no", 3)
        )
        self.assertEqual(c.head(), head)
        self.assertEqual(len(c.drafts("alice")), 1)

    def test_worklist_repeats_a_competing_presentation_without_appending(self) -> None:
        self.check_racing_worklist(receive=False)

    def test_worklist_emptied_by_a_competing_reader_appends_nothing(self) -> None:
        self.check_racing_worklist(receive=True)

    def check_racing_worklist(self, *, receive: bool) -> None:
        c = self.c
        rid = c.submit("alice", "bob")["id"]
        present = commons._present
        heads: list[tuple[int, str]] = []

        def compete(
            ctx: commons.Context, opened: store.Store, name: str, limit: int, bound: int | None
        ) -> JsonObject:
            status, reply, _ = run_axs(["worklist", "--enrollment", c.enrollment("bob")])
            self.assertEqual(status, 0, reply)
            self.assertEqual([i["record"]["id"] for i in reply["items"]], [rid])
            if receive:
                c.ok_as("bob", "receive", rid)
            heads.append(c.head())
            return present(ctx, opened, name, limit, bound)

        with patch.object(commons, "_present", compete):
            reply = c.ok_as("bob", "worklist")
        self.assertEqual([i["record"]["id"] for i in reply["items"]], [] if receive else [rid])
        self.assertEqual(heads, [c.head()])
        self.assertEqual(c.ok_as("bob", "worklist")["items"], reply["items"])
        self.assertEqual(c.head(), heads[0])

    def test_receive_fault_follows_exactly_one_uncommitted_row(self) -> None:
        c = self.c
        ids = [c.submit("alice", "bob")["id"] for _ in range(2)]
        items = c.ok_as("bob", "worklist")["items"]
        head = c.head()
        sql = "SELECT record_id, received_position FROM recipients WHERE recipient = 'bob'"
        before = dict.fromkeys(ids)
        self.assertEqual(dict(c.query(sql)), before)
        with closing(c.connect()) as writer:
            opened = store.Store(writer, Progress())

            def interrupt(stage: str) -> None:
                self.assertEqual(stage, "die_after_first_receive_row")
                self.assertTrue(writer.in_transaction)
                self.assertEqual(dict(writer.execute(sql)), {ids[0]: head[0] + 1, ids[1]: None})
                self.assertEqual(dict(c.query(sql)), before)
                raise InterruptedError(stage)

            with (
                self.assertRaisesRegex(InterruptedError, "die_after_first_receive_row"),
                patch.object(store, "fault_point", interrupt),
                opened.writing(),
            ):
                opened.receive("bob", ids, items[0]["presented_at_ms"] + 1)
            self.assertFalse(writer.in_transaction)

        self.assertEqual(c.head(), head)
        self.assertEqual(dict(c.query(sql)), before)
        received = c.ok_as("bob", "receive", *ids)["received"]
        self.assertEqual([(r["id"], r["duplicate"]) for r in received], [(i, False) for i in ids])
        self.assertEqual(dict(c.query(sql)), dict.fromkeys(ids, head[0] + 1))
        self.assertEqual(c.audit().exit_status(), 0)
