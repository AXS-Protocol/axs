"""Storage identity and transaction boundaries."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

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
                [col[0] for col in page.description],
                [*record, "state", "presented_at_ms", "asking", "answered_position"],
            )

    def test_identity_and_layout(self) -> None:
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("PRAGMA application_id").fetchone(), (0x41585331,))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone(), (2,))
            tables = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")
            }
            self.assertTrue(
                {"commons", "participants", "records", "events", "recipients"} <= tables
            )
            self.assertTrue({"markers", "skips"} <= tables)

    def test_unknown_format_refused_before_reconfiguration(self) -> None:
        for pragma in ["PRAGMA application_id=1", "PRAGMA user_version=3"]:
            with self.subTest(pragma=pragma):
                with closing(sqlite3.connect(self.db)) as db:
                    db.execute("PRAGMA application_id=0x41585331")
                    db.execute("PRAGMA user_version=2")
                    db.execute(pragma)
                    self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
                before = self.db.read_bytes()
                for writable in [False, True]:
                    with self.assertRaises(FailureError) as refused:
                        store.connect(self.folder, writable=writable)
                    self.assertEqual(refused.exception.failure.code, "commons_unavailable")
                    self.assertEqual(refused.exception.failure.committed, "no")
                self.assertEqual(before, self.db.read_bytes())

    def test_upgrade_is_atomic_with_the_first_write(self) -> None:
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript("DROP TABLE markers; DROP TABLE skips; PRAGMA user_version=1;")
        with closing(store.Store.open(self.folder, Progress(), writable=False)) as reader:
            start = reader.head()
            self.assertEqual(list(reader.marker_history()), [])
            self.assertEqual(list(reader.skip_history()), [])
            self.assertEqual(reader.conn.execute("PRAGMA user_version").fetchone(), (1,))

        def deny_markers(action, table, column, database, trigger):
            if action == sqlite3.SQLITE_CREATE_TABLE and table == "markers":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        with closing(store.Store.open(self.folder, Progress(), writable=True)) as opened:
            opened.conn.set_authorizer(deny_markers)
            with self.assertRaises(FailureError), opened.writing():
                opened.enroll("alice", "cli", "digest", None, 2)
            opened.conn.set_authorizer(None)
            self.assertEqual(opened.head(), start)
            self.assertEqual(opened.conn.execute("PRAGMA user_version").fetchone(), (1,))
            tables = {row[0] for row in opened.conn.execute("SELECT name FROM sqlite_schema")}
            self.assertFalse({"markers", "skips"} & tables)
            with opened.writing():
                opened.enroll("alice", "cli", "digest", None, 2)
            self.assertEqual(opened.head()[0], start[0] + 1)
            self.assertEqual(opened.conn.execute("PRAGMA user_version").fetchone(), (2,))

    def test_enrollment_and_event_rollback_together(self) -> None:
        with closing(store.Store.open(self.folder, Progress(), writable=True)) as opened:
            start = opened.head()
            with self.assertRaises(InterruptedError), opened.writing():
                opened.enroll("alice", "cli", "digest", None, 2)
                raise InterruptedError
            self.assertEqual(start, opened.head())
            self.assertFalse(opened.is_enrolled("alice"))
            with opened.writing():
                opened.enroll("alice", "cli", "digest", None, 2)
            self.assertTrue(opened.is_enrolled("alice"))
            self.assertEqual(opened.head()[0], start[0] + 1)


class RefusalOnVersionOne(unittest.TestCase):
    def setUp(self) -> None:
        self.c = Commons(self, "alice", "bob")
        self.record = self.c.submit("alice", "bob")
        with closing(self.c.connect()) as conn:
            conn.executescript("DROP TABLE markers; DROP TABLE skips; PRAGMA user_version=1;")

    def test_refused_reads_keep_the_note_without_migrating(self) -> None:
        c = self.c
        with patch.dict(os.environ, AXS_SESSION="invalid marker"):
            for args in (
                ("worklist",),
                ("receipt", self.record["id"]),
                ("await", self.record["id"], "--until", "received", "--seconds", "0"),
                ("watch", "--seconds", "0"),
                ("pending",),
                ("status",),
            ):
                with self.subTest(command=args[0]):
                    c.refused_as("bob", "invalid_argument", *args)
                    self.assertEqual(
                        c.query("SELECT command, code FROM refusals ORDER BY id DESC LIMIT 1"),
                        [(args[0], "invalid_argument")],
                    )
                    self.assertEqual(c.query("PRAGMA user_version"), [(1,)])

    def test_first_presentation_upgrades_and_preserves_the_refusal(self) -> None:
        c = self.c
        c.refused_as("bob", "unknown_record", "receipt", "alice-2")
        before = c.head()
        self.assertEqual(c.query("PRAGMA user_version"), [(1,)])
        (item,) = c.ok_as("bob", "worklist")["items"]
        self.assertEqual(item["label"], self.record["label"])
        self.assertEqual(c.query("PRAGMA user_version"), [(2,)])
        self.assertEqual(
            c.query("SELECT command, code FROM refusals"), [("receipt", "unknown_record")]
        )
        self.assertEqual(
            c.query("SELECT position, type, previous FROM events ORDER BY position DESC LIMIT 1"),
            [(before[0] + 1, "record.presented", before[1])],
        )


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
