"""Storage identity and transaction boundaries."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from axs import store
from axs.outcome import FailureError, Progress

from .support import Commons


class StoreIdentity(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        store.create(self.folder, "commons-id", "demo", 1)
        self.db = Path(self.folder, store.DATABASE)

    def test_record_columns_in_worklist_and_pending(self) -> None:
        record = store._RECORD_COLUMNS.split(", ")
        with closing(sqlite3.connect(self.db)) as conn:
            fields = ["id", "label", "kind", "author", "admitted_at_ms"]
            owed = conn.execute(store._SELECT_OWED_BY, ("bob",))
            self.assertEqual([col[0] for col in owed.description], fields)
            waiting = conn.execute(store._SELECT_OWED_TO, ("alice",))
            self.assertEqual([col[0] for col in waiting.description], [*fields, "recipient"])
            page = conn.execute(store._SELECT_WORKLIST, ("bob", "admitted", "presented", 8))
            self.assertEqual(
                [col[0] for col in page.description], [*record, "state", "presented_at_ms"]
            )

    def test_identity_and_layout(self) -> None:
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA application_id").fetchone(), (0x41585331,))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (1,))
            tables = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")
            }
            self.assertTrue(
                {"commons", "participants", "records", "events", "recipients"} <= tables
            )
            self.assertFalse({"markers", "skips"} & tables)

    def test_unknown_format_refused_before_reconfiguration(self) -> None:
        for pragma in ["PRAGMA application_id=1", "PRAGMA user_version=2"]:
            with self.subTest(pragma=pragma):
                with closing(sqlite3.connect(self.db)) as db:
                    db.execute("PRAGMA application_id=0x41585331")
                    db.execute("PRAGMA user_version=1")
                    db.execute(pragma)
                    self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
                before = self.db.read_bytes()
                for writable in [False, True]:
                    with self.assertRaises(FailureError) as refused:
                        store.connect(self.folder, writable=writable)
                    self.assertEqual(refused.exception.failure.code, "commons_unavailable")
                    self.assertEqual(refused.exception.failure.committed, "no")
                self.assertEqual(before, self.db.read_bytes())

    def test_enrollment_and_event_rollback_together(self) -> None:
        with closing(store.Store.open(self.folder, Progress(), writable=True)) as opened:
            start = opened.head()
            with self.assertRaises(InterruptedError), opened.writing():
                opened.enroll("alice", "cli", "digest", 2)
                raise InterruptedError
            self.assertEqual(start, opened.head())
            self.assertFalse(opened.is_enrolled("alice"))
            with opened.writing():
                opened.enroll("alice", "cli", "digest", 2)
            self.assertTrue(opened.is_enrolled("alice"))
            self.assertEqual(opened.head()[0], start[0] + 1)


class PendingQueries(unittest.TestCase):
    def setUp(self) -> None:
        c = Commons(self, "alice", "bob", "cara")
        c.submit("alice", "cara,bob", "request")
        c.submit("alice", "bob", "question")
        self.db = self.enterContext(closing(store.Store.open(c.folder, Progress(), writable=False)))

    def test_pending_never_reads_record_bodies(self) -> None:
        def metadata_only(action, table, column, database, trigger):
            if action == sqlite3.SQLITE_READ and table == "records" and column == "bytes":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        self.db.conn.set_authorizer(metadata_only)
        with self.assertRaises(sqlite3.DatabaseError):
            self.db.conn.execute("SELECT bytes FROM records")
        with self.subTest(direction="by"):
            self.assertEqual([r.label for r in self.db.owed_by("bob")], ["alice-1", "alice-2"])
        with self.subTest(direction="to"):
            self.assertEqual(
                [a.waiting_on for a in self.db.owed_to("alice")], [("bob", "cara"), ("bob",)]
            )

    def test_owed_to_uses_one_query_for_multiple_asks(self) -> None:
        queries: list[str] = []
        self.db.conn.set_trace_callback(queries.append)
        asks = list(self.db.owed_to("alice"))
        self.assertEqual([a.record.label for a in asks], ["alice-1", "alice-2"])
        self.assertEqual(len(queries), 1)
