"""Storage identity and transaction boundaries."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from axs import store
from axs.outcome import FailureError, Progress


class StoreIdentity(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        store.create(self.folder, "commons-id", "demo", 1)
        self.db = Path(self.folder, store.DATABASE)

    def test_record_columns_in_worklist_and_pending(self) -> None:
        record = store._RECORD_COLUMNS.split(", ")
        with closing(sqlite3.connect(self.db)) as conn:
            owed = conn.execute(store._SELECT_OWED_BY, ("bob",))
            self.assertEqual([col[0] for col in owed.description], record)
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
