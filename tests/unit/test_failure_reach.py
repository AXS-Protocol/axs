from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from typing import Any
from unittest.mock import patch

from axs import artifacts, commons, enrollment, store
from axs.outcome import Ending, FailureError

from .support import Commons


class FailureReach(unittest.TestCase):
    def setUp(self) -> None:
        self.c = Commons(self, "alice", "bob")
        self.root = Path(self.c.folder)
        self.head = self.c.head()

    def check_no(self, ended: Ending, code: str) -> None:
        failure = ended.document()["failure"]
        self.assertEqual(
            (ended.exit_status(), failure["code"], failure["committed"]), (3, code, "no")
        )
        self.assertNotIn("next", failure)
        self.assertEqual(self.c.head(), self.head)


class DraftFailures(FailureReach):
    record_id = "ba659217-49ff-4b98-86cf-bf75dfab9504"

    def submit(self) -> Ending:
        return self.c.as_(
            "alice",
            "submit",
            "--to",
            "bob",
            "--kind",
            "note",
            "--body",
            "hello",
            "--id",
            self.record_id,
        )

    def keep_draft(self) -> Path:
        with patch.object(commons, "_admit_draft", side_effect=OSError("before admission")):
            ended = self.submit()
        self.assertEqual(ended.exit_status(), 3)
        draft = self.root / "work" / "alice" / "drafts" / f"{self.record_id}.json"
        self.assertTrue(draft.is_file())
        return draft

    def retry(self, duplicate: bool) -> None:
        reply = self.c.ok_as("alice", "resubmit", self.record_id)
        self.assertIs(reply["duplicate"], duplicate)
        self.assertEqual(reply["record"]["id"], self.record_id)
        self.assertEqual(self.c.query("SELECT id FROM records"), [(self.record_id,)])
        self.assertEqual(self.c.head()[0], self.head[0] + 1)
        self.assertEqual(self.c.drafts("alice"), [])
        self.assertEqual(self.c.audit().exit_status(), 0)

    def test_draft_cannot_be_kept(self) -> None:
        with patch.object(enrollment, "sync", side_effect=OSError("draft sync")) as sync:
            ended = self.submit()
        sync.assert_called_once()
        failure = ended.document()["failure"]
        self.assertEqual(
            (ended.exit_status(), failure["code"], failure["committed"]), (3, "draft_error", "no")
        )
        self.assertEqual(failure["next"], f"axs receipt {self.record_id}")
        self.assertEqual(self.c.head(), self.head)
        self.assertEqual(self.c.drafts("alice"), [])
        self.assertEqual(self.c.query("SELECT id FROM records"), [])
        self.c.refused_as("alice", "unknown_draft", "resubmit", self.record_id)

    def test_kept_draft_cannot_be_read(self) -> None:
        draft = self.keep_draft()
        original = draft.read_bytes()
        for args in (("resubmit", self.record_id), ("drafts",)):
            with self.subTest(args=args):
                with patch.object(enrollment, "open_regular", side_effect=OSError("draft read")):
                    ended = self.c.as_("alice", *args)
                self.assertEqual(ended.exit_status(), 3)
                failure = ended.document()["failure"]
                self.assertEqual((failure["code"], failure["committed"]), ("draft_error", "no"))
                self.assertEqual(failure["next"], f"axs discard {self.record_id}")
                self.assertEqual(self.c.head(), self.head)
                self.assertEqual(draft.read_bytes(), original)
        self.retry(False)

    def test_draft_directory_cannot_be_listed(self) -> None:
        draft = self.keep_draft()
        original = draft.read_bytes()
        for command in ("whoami", "drafts"):
            with self.subTest(command=command):
                with patch.object(os, "listdir", side_effect=OSError("draft list")):
                    ended = self.c.as_("alice", command)
                self.check_no(ended, "draft_error")
                self.assertEqual(draft.read_bytes(), original)
        self.retry(False)

    def test_discard_tells_the_author_to_check_after_failed_unlink_or_sync(self) -> None:
        draft = self.keep_draft()
        for operation in ("unlink", "sync"):
            with self.subTest(operation=operation):
                target = os if operation == "unlink" else enrollment
                with (
                    patch.object(target, operation, side_effect=OSError("discard")) as fail,
                    patch.object(os, "supports_dir_fd", os.supports_dir_fd | {fail}),
                ):
                    ended = self.c.as_("alice", "discard", self.record_id)
                failure = ended.document()["failure"]
                self.assertEqual((failure["code"], failure["committed"]), ("draft_error", "no"))
                self.assertEqual(failure["next"], "axs drafts")
                self.assertEqual(draft.exists(), operation == "unlink")
                self.assertEqual(self.c.head(), self.head)

    def test_published_but_unsynced_draft_can_be_resubmitted(self) -> None:
        with patch.object(enrollment, "sync", side_effect=[None, OSError("folder sync")]):
            failure = self.submit().document()["failure"]
        self.assertEqual((failure["code"], failure["committed"]), ("draft_error", "no"))
        self.assertEqual(failure["next"], f"axs resubmit {self.record_id}")
        self.assertEqual(self.c.head(), self.head)
        self.retry(False)

    def test_late_cleanup_does_not_unlink_a_new_draft(self) -> None:
        draft = self.keep_draft()
        original = draft.read_bytes()
        self.c.ok_as("alice", "discard", self.record_id)
        newer = original.replace(b"hello", b"later")
        self.assertNotEqual(original, newer)
        draft.write_bytes(newer)
        self.assertFalse(
            enrollment.remove_draft(self.c.folder, "alice", self.record_id, expected=original)
        )
        self.assertEqual(draft.read_bytes(), newer)
        self.assertEqual(self.c.head(), self.head)
        self.retry(False)

    def test_failed_removal_reports_a_diagnostic_after_admission(self) -> None:
        remove = os.unlink

        def fail_draft(path, **kwargs):
            if path == f"{self.record_id}.json":
                raise PermissionError("draft unlink")
            remove(path, **kwargs)

        with (
            patch.object(os, "unlink", side_effect=fail_draft) as unlink,
            patch.object(os, "supports_dir_fd", os.supports_dir_fd | {unlink}),
            redirect_stderr(io.StringIO()) as stderr,
        ):
            ended = self.submit()
            with self.assertRaises(FailureError) as raised:
                enrollment.remove_draft(self.c.folder, "alice", self.record_id)
        failure = raised.exception.failure
        self.assertEqual(
            (failure.code, failure.committed, failure.exit_status()), ("draft_error", "no", 3)
        )
        self.assertIn(failure.detail, stderr.getvalue())
        self.assertEqual(ended.exit_status(), 0)
        self.assertIs(ended.document()["duplicate"], False)
        self.assertEqual(self.c.drafts("alice"), [f"{self.record_id}.json"])
        self.assertEqual(self.c.query("SELECT id FROM records"), [(self.record_id,)])
        self.retry(True)

    def test_full_disk_at_record_write(self) -> None:
        self.check_full_disk("INSERT INTO records", 3, "no")

    def test_full_disk_at_commit(self) -> None:
        self.check_full_disk("COMMIT", 4, "unknown")

    def check_full_disk(self, statement: str, status: int, committed: str) -> None:
        connect = sqlite3.connect
        hits = []

        class Connection(sqlite3.Connection):
            def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
                if self.in_transaction and sql.startswith(statement):
                    hits.append(sql)
                    error = sqlite3.OperationalError("database or disk is full")
                    error.sqlite_errorcode = sqlite3.SQLITE_FULL
                    raise error
                return super().execute(sql, *args)

        with patch.object(
            sqlite3, "connect", side_effect=lambda *a, **kw: connect(*a, factory=Connection, **kw)
        ):
            ended = self.submit()
        self.assertEqual(len(hits), 1)
        failure = ended.document()["failure"]
        self.assertEqual(
            (ended.exit_status(), failure["code"], failure["committed"]),
            (status, "storage_error", committed),
        )
        self.assertEqual(failure["next"], f"axs resubmit {self.record_id}")
        self.assertEqual(self.c.head(), self.head)
        self.assertEqual(self.c.query("SELECT id FROM records"), [])
        self.assertEqual(self.c.audit().exit_status(), 0)
        self.retry(False)

    def test_commit_request_failed_before_sqlite_applied_it(self) -> None:
        self.check_commit_failure(applied=False)

    def test_commit_request_failed_after_sqlite_applied_it(self) -> None:
        self.check_commit_failure(applied=True)

    def check_commit_failure(self, *, applied: bool) -> None:
        commits: list[bool] = []
        connect = sqlite3.connect

        class Connection(sqlite3.Connection):
            def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
                if sql != "COMMIT":
                    return super().execute(sql, *args)
                commits.append(self.in_transaction)
                if applied:
                    super().execute(sql, *args)
                raise sqlite3.OperationalError("commit response unavailable")

        with patch.object(
            sqlite3, "connect", side_effect=lambda *a, **kw: connect(*a, factory=Connection, **kw)
        ):
            ended = self.submit()
        self.assertEqual(commits, [True])
        failure = ended.document()["failure"]
        self.assertEqual(
            (ended.exit_status(), failure["code"], failure["committed"]),
            (4, "storage_error", "unknown"),
        )
        self.assertIn("commit response unavailable", failure["detail"])
        self.assertEqual(failure["next"], f"axs resubmit {self.record_id}")
        self.assertEqual(self.c.drafts("alice"), [f"{self.record_id}.json"])
        self.assertEqual(
            self.c.query("SELECT id FROM records"), [(self.record_id,)] if applied else []
        )
        if applied:
            self.assertEqual(self.c.head()[0], self.head[0] + 1)
        else:
            self.assertEqual(self.c.head(), self.head)
        self.retry(applied)


class FileRetries(FailureReach):
    def test_enroll_after_partial_wrapper_write(self) -> None:
        write = enrollment.write_all
        wrappers = self.root / "bin"
        before = set(wrappers.iterdir())

        def interrupt_wrapper(fd: int, data: bytes) -> None:
            if data.startswith(b"#!/bin/sh"):
                write(fd, data[:10])
                raise OSError("interrupted wrapper")
            write(fd, data)

        with patch.object(enrollment, "write_all", interrupt_wrapper):
            ended = self.c.run("enroll", "--commons", self.c.folder, "carol")
        self.check_no(ended, "file_error")
        self.assertIn("interrupted wrapper", ended.document()["failure"]["detail"])
        self.assertEqual(set(wrappers.iterdir()), before)
        work = self.root / "work" / "carol"
        self.assertEqual(sorted(p.name for p in work.iterdir()), ["drafts", "incoming", "outgoing"])
        for folder in work.iterdir():
            self.assertEqual(list(folder.iterdir()), [])
        credential = Path(self.c.enrollment("carol"))
        self.assertEqual(json.loads(credential.read_bytes())["name"], "carol")
        query = "SELECT name FROM participants WHERE name = 'carol'"
        self.assertEqual(self.c.query(query), [])
        reply = self.c.enroll("carol")
        self.assertEqual(Path(reply["command"]), wrappers / "carol")
        self.assertTrue(os.access(reply["command"], os.X_OK))
        self.assertEqual(self.c.ok_as("carol", "whoami")["participant"], "carol")
        self.assertEqual(self.c.query(query), [("carol",)])
        self.assertEqual(self.c.head()[0], self.head[0] + 1)
        self.assertEqual(self.c.audit().exit_status(), 0)

    payload = b"sample bytes"
    digest = hashlib.sha256(payload).hexdigest()

    def write_sample(self) -> None:
        (self.c.outgoing("alice") / "sample.txt").write_bytes(self.payload)

    def check_copy(self, folder: Path) -> None:
        self.assertEqual(list(folder.iterdir()), [folder / self.digest])
        self.assertEqual((folder / self.digest).read_bytes(), self.payload)

    def test_put_after_registration_rollback(self) -> None:
        self.write_sample()
        register = store.Store.store_artifact

        def interrupt_registration(*args: Any) -> None:
            register(*args)
            raise sqlite3.OperationalError("interrupted registration")

        with patch.object(store.Store, "store_artifact", interrupt_registration):
            ended = self.c.as_("alice", "artifact", "put", "sample.txt")
        self.check_no(ended, "storage_error")
        self.assertIn("interrupted registration", ended.document()["failure"]["detail"])
        self.check_copy(self.root / "artifacts")
        query = "SELECT sha256, size FROM artifacts"
        self.assertEqual(self.c.query(query), [])
        reply = self.c.ok_as("alice", "artifact", "put", "sample.txt")
        self.assertIs(reply["duplicate"], False)
        self.assertEqual(reply["artifact"]["sha256"], self.digest)
        self.check_copy(self.root / "artifacts")
        self.assertEqual(self.c.query(query), [(self.digest, len(self.payload))])
        self.assertEqual(self.c.head()[0], self.head[0] + 1)
        self.assertEqual(self.c.audit("--artifacts").exit_status(), 0)

    def test_get_after_incoming_directory_sync_failure(self) -> None:
        self.write_sample()
        self.c.ok_as("alice", "artifact", "put", "sample.txt")
        self.head = self.c.head()
        incoming = self.root / "work" / "bob" / "incoming"
        sync = artifacts.sync

        def interrupt_directory(fd: int) -> None:
            if os.path.samestat(os.fstat(fd), incoming.stat()):
                raise OSError("interrupted directory sync")
            sync(fd)

        with patch.object(artifacts, "sync", interrupt_directory):
            ended = self.c.as_("bob", "artifact", "get", self.digest)
        self.check_no(ended, "file_error")
        self.assertTrue(ended.document()["failure"]["detail"].endswith("(OSError)."))
        self.assertNotIn("interrupted directory sync", json.dumps(ended.document()))
        self.check_copy(incoming)
        with patch.object(artifacts, "create_exclusive", side_effect=PermissionError):
            reply = self.c.ok_as("bob", "artifact", "get", self.digest)
        self.assertEqual(Path(reply["file"]), incoming / self.digest)
        self.check_copy(incoming)
        self.assertEqual(self.c.head(), self.head)
        self.assertEqual(self.c.audit("--artifacts").exit_status(), 0)
