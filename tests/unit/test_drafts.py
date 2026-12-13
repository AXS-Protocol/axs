import errno
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from axs import enrollment

from .support import Commons


class Drafts(unittest.TestCase):
    """Drafts: kept before admission, removed once the outcome is known, resubmitted strictly."""

    def setUp(self) -> None:
        self.c = Commons(self, "alice", "bob")

    def write_draft(self, record_id: str, data: bytes) -> None:
        Path(self.c.folder, "work", "alice", "drafts", f"{record_id}.json").write_bytes(data)

    def draft_bytes(self, record_id: str, **changes: object) -> bytes:
        value: dict[str, object] = {
            "axs": 1,
            "id": record_id,
            "author": "alice",
            "recipients": ["bob"],
            "exchange": record_id,
            "kind": "note",
            "body": "kept",
            "causes": [],
            "refs": [],
        }
        value.update(changes)
        return json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()

    def test_file_failure_without_a_reason_never_prints_the_exception(self) -> None:
        for error, expected in (
            (OSError(errno.EIO, "disk error", "private"), "disk error"),
            (OSError(errno.EIO, "", "private"), "OSError, EIO"),
            (OSError(987654, None, "private"), "OSError"),
            (OSError("private"), "OSError"),
        ):
            with self.subTest(error=error):
                failure = enrollment.file_failure("draft_error", "Cannot read", error).failure
                self.assertEqual(failure.detail, f"Cannot read ({expected}).")

    def test_resubmit_reports_the_draft_id_only_once(self) -> None:
        record_id = "7a7b7c7d-1111-4222-8333-444455556666"
        self.write_draft(record_id, self.draft_bytes(record_id))
        filename = f"{record_id}.json"
        real_open = os.open

        def fail_draft(path, *args, **kwargs):
            if path == filename:
                raise OSError(errno.EACCES, "", path)
            return real_open(path, *args, **kwargs)

        with (
            mock.patch.object(os, "open", fail_draft),
            mock.patch.object(os, "supports_dir_fd", os.supports_dir_fd | {fail_draft}),
        ):
            ended = self.c.as_("alice", "resubmit", record_id)
        failure = ended.document()["failure"]
        self.assertEqual(
            (ended.exit_status(), failure["code"], failure["committed"]), (3, "draft_error", "no")
        )
        self.assertEqual(
            failure["detail"], f"The draft {record_id} cannot be read (PermissionError, EACCES)."
        )
        self.assertEqual(self.c.drafts("alice"), [filename])

    def test_maximum_escaped_body_survives_draft_recovery(self) -> None:
        rid = "7a7b7c7d-1111-4222-8333-444455556666"
        body = "\x01" * 65536
        data = self.draft_bytes(rid, body=body)
        self.assertGreater(len(data), 262144)
        self.write_draft(rid, data)
        self.assertEqual(self.c.ok_as("alice", "drafts")["drafts"][0]["bytes"], len(data))
        self.c.ok_as("alice", "resubmit", rid)
        page = self.c.ok_as("bob", "worklist")
        self.assertEqual(page["items"][0]["record"]["body"], body)

    def test_resubmit_of_a_kept_draft(self) -> None:
        record_id = "7a7b7c7d-1111-4222-8333-444455556666"
        self.write_draft(record_id, self.draft_bytes(record_id))
        listed = self.c.ok_as("alice", "drafts")["drafts"]
        self.assertEqual(
            listed,
            [
                {
                    "id": record_id,
                    "kind": "note",
                    "recipients": ["bob"],
                    "bytes": len(self.draft_bytes(record_id)),
                }
            ],
        )
        self.assertEqual(self.c.ok_as("alice", "whoami")["drafts"], 1)
        admitted = self.c.ok_as("alice", "resubmit", record_id)
        self.assertFalse(admitted["duplicate"])
        self.assertEqual(self.c.drafts("alice"), [])
        self.c.refused_as("alice", "unknown_draft", "resubmit", record_id)
        self.c.refused_as("alice", "unknown_draft", "resubmit", "alice-1")

    def test_resubmit_refuses_ill_formed_drafts_and_removes_them(self) -> None:
        record_id = "8a8b8c8d-1111-4222-8333-444455556666"
        other_id = "9a9b9c9d-1111-4222-8333-444455556666"
        good = self.draft_bytes(record_id)
        cases = [
            good.replace(b'"axs":1', b'"axs":1,"axs":1'),
            good.replace(b'"axs":1', b'"axs":1.0'),
            good.replace(b'"kept"', b'"\\ud800"'),
            good.replace(b'"causes":[]', b'"causes":[]' + b',"x":' + b"[" * 9 + b"]" * 9),
            json.dumps(json.loads(good), indent=1).encode(),
            self.draft_bytes(other_id),
            self.draft_bytes(record_id, author="bob", recipients=["alice"]),
            self.draft_bytes(record_id, exchange=other_id),
            b"not json",
        ]
        for data in cases:
            with self.subTest(data=data[:60]):
                self.write_draft(record_id, data)
                self.c.refused_as("alice", "invalid_record", "resubmit", record_id)
                self.assertEqual(self.c.drafts("alice"), [])

    def test_unparsable_drafts_are_still_listed(self) -> None:
        record_id = "aa8b8c8d-1111-4222-8333-444455556666"
        self.write_draft(record_id, b"{broken")
        listed = self.c.ok_as("alice", "drafts")["drafts"]
        self.assertEqual(listed, [{"id": record_id, "kind": None, "recipients": None, "bytes": 7}])

    def test_failed_publication_points_to_read_only_for_an_explicit_id(self) -> None:
        c = self.c
        uid = c.submit("alice", "bob", "note", "hello")["id"]
        for extra in [(), ("--id", uid)]:
            with mock.patch.object(
                enrollment, "create_exclusive", side_effect=OSError(errno.ENOSPC, "disk full")
            ):
                reply = c.as_(
                    "alice", "submit", "--to", "bob", "--kind", "note", "--body", "hello", *extra
                )
            self.assertEqual(reply.exit_status(), 3)
            failure = reply.document()["failure"]
            self.assertEqual(failure["code"], "draft_error")
            self.assertEqual(failure.get("next"), f"axs receipt {uid}" if extra else None)
        self.assertEqual(c.drafts("alice"), [])
        self.assertEqual(len(c.events("record.admitted")), 1)
        self.assertEqual(c.ok_as("alice", "read", uid)["record"]["id"], uid)

    def test_failed_folder_sync_keeps_the_link_and_names_resubmit(self) -> None:
        c = self.c
        with mock.patch.object(enrollment, "sync", side_effect=[None, OSError(errno.EIO, "sync")]):
            reply = c.as_("alice", "submit", "--to", "bob", "--kind", "note", "--body", "held")
        self.assertEqual(reply.exit_status(), 3)
        (draft,) = c.ok_as("alice", "drafts")["drafts"]
        uid = draft["id"]
        self.assertEqual(c.drafts("alice"), [f"{uid}.json"])
        self.assertEqual(reply.document()["failure"]["next"], f"axs resubmit {uid}")
        self.assertEqual(c.events("record.admitted"), [])
        self.assertFalse(c.ok_as("alice", "resubmit", uid)["duplicate"])
        self.assertEqual(len(c.events("record.admitted")), 1)
