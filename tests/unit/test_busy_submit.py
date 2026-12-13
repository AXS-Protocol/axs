"""Section 3.2: submit ends when the lock wait is exhausted."""

from __future__ import annotations

import sqlite3
import unittest
from contextlib import closing
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from .support import Commons


class BusySubmit(unittest.TestCase):
    def test_first_busy_ends_the_attempt(self) -> None:
        c = Commons(self, "alice", "bob")
        head = c.head()
        record_id = str(uuid4())
        connect = sqlite3.connect
        calls: list[str] = []
        locks: list[int] = []

        def record(method: Any) -> Any:
            def call(receiver, *args, **kwargs):
                calls.append(f"{method.__name__} {args[:1]}")
                try:
                    return method(receiver, *args, **kwargs)
                except sqlite3.Error as error:
                    code = getattr(error, "sqlite_errorcode", None)
                    if isinstance(code, int) and code & 0xFF in (
                        sqlite3.SQLITE_BUSY,
                        sqlite3.SQLITE_LOCKED,
                    ):
                        locks.append(len(calls))
                    raise

            return call

        class Cursor(sqlite3.Cursor):
            execute = record(sqlite3.Cursor.execute)
            executemany = record(sqlite3.Cursor.executemany)
            executescript = record(sqlite3.Cursor.executescript)

        class Observed(sqlite3.Connection):
            """Shortcuts and iterdump use observed cursors. A busy prepare can precede tracing."""

            commit = record(sqlite3.Connection.commit)
            rollback = record(sqlite3.Connection.rollback)

            def cursor(self, factory=sqlite3.Cursor):
                if factory is not sqlite3.Cursor:
                    raise AssertionError("unobserved cursor factory")
                return super().cursor(Cursor)

            def execute(self, *args, **kwargs):
                return self.cursor().execute(*args, **kwargs)

            def executemany(self, *args, **kwargs):
                return self.cursor().executemany(*args, **kwargs)

            def executescript(self, *args, **kwargs):
                return self.cursor().executescript(*args, **kwargs)

            def __exit__(self, *args):
                if self.in_transaction:
                    return record(sqlite3.Connection.__exit__)(self, *args)
                return super().__exit__(*args)

        def observed(database: str, **options: Any) -> sqlite3.Connection:
            options.update(timeout=0.05, factory=Observed)
            conn = connect(database, **options)
            conn.set_trace_callback(calls.append)
            return conn

        with closing(c.connect()) as holder:
            holder.execute("BEGIN EXCLUSIVE")
            with patch.object(sqlite3, "connect", observed):
                note = ("--to", "bob", "--kind", "note", "--body", "held")
                ended = c.as_("alice", "submit", *note, "--id", record_id)

        failure = ended.document()["failure"]
        assert isinstance(failure, dict)
        self.assertEqual(ended.exit_status(), 3)
        self.assertEqual(failure["code"], "storage_busy")
        self.assertEqual(failure["committed"], "no")
        self.assertEqual(c.head(), head)
        self.assertEqual(c.query("SELECT id FROM records"), [])
        drafts = c.ok_as("alice", "drafts")["drafts"]
        self.assertEqual([draft["id"] for draft in drafts], [record_id])
        self.assertEqual(
            locks,
            [len(calls)],
            f"With the lock held from the start, SQL must end at the first lock error. {calls}",
        )
