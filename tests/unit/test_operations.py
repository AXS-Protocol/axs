"""Operations through commons.py, run in this process: the flows and refusals of section 6."""

from __future__ import annotations

import json
import os
import stat
import unittest
from pathlib import Path
from unittest import mock

from axs import store, vocabulary

from .support import Commons, run_axs

RECEIVED = "received"


class SubmitAndRead(unittest.TestCase):
    """Submit records and read by label, exchange and journal position."""

    def setUp(self) -> None:
        self.c = Commons(self, "alice", "bob", "carol")

    def test_refusals_table_keeps_the_latest(self) -> None:
        c = self.c
        with mock.patch.object(vocabulary, "REFUSALS_KEPT", 3):
            for number in range(5):
                c.refused_as("alice", "unknown_record", "receipt", f"alice-{number + 1}")
        details = [row[0] for row in c.query("SELECT detail FROM refusals ORDER BY id")]
        self.assertEqual(len(details), 3)
        self.assertIn("alice-5", details[-1])

    def test_note_reports_only_its_authors_open_causes_in_admission_order(self) -> None:
        c = self.c
        first = c.submit("alice", "bob,carol", "request")
        second = c.submit("alice", "bob", "question", "Why?", "--cause", first["label"])
        other = c.submit("alice", "carol", "request", "Else?", "--cause", first["label"])
        args = (
            "submit",
            "--id",
            "61de0b98-513a-4911-af01-d0a4156f4171",
            "--kind",
            "note",
            "--to",
            "alice",
            "--body",
            "Working",
            "--cause",
            other["id"],
            "--cause",
            second["label"],
            "--cause",
            first["id"],
        )
        reply = c.ok_as("bob", *args)
        self.assertEqual(reply["still_owed"], [first["label"], second["label"]])
        retry = c.ok_as("bob", *args)
        self.assertTrue(retry["duplicate"])
        self.assertEqual(retry["still_owed"], reply["still_owed"])
        c.submit("bob", "alice", "result", "Done", "--cause", first["id"])
        self.assertEqual(c.ok_as("bob", *args)["still_owed"], [second["label"]])
        c.submit("bob", "alice", "result", "Done", "--cause", second["id"])
        self.assertNotIn("still_owed", c.ok_as("bob", *args))

    def test_corrected_by(self) -> None:
        c = self.c
        first = c.submit("alice", "bob", "finding", "The build is red.")
        c.submit("alice", "bob", "correction", "It was green.", "--cause", "alice-1")
        c.submit("bob", "alice", "note", "Noted.", "--cause", "alice-1")
        self.assertEqual(c.ok_as("bob", "read", first["id"])["corrected_by"], ["alice-2"])
        items = c.ok_as("bob", "read", "--exchange", "alice-2")["items"]
        self.assertEqual([item["label"] for item in items], ["alice-1", "alice-2", "bob-1"])
        self.assertEqual(items[0]["corrected_by"], ["alice-2"])

    def test_filter_search_crosses_a_batch_and_folds_only_ascii(self) -> None:
        c = self.c
        for _ in range(64):
            c.submit("alice", "bob", "note", "match without a subject")
        hit = c.submit("alice", "bob", "finding", "ÉCHO", "--subject", "Launch")
        read = ("read", "--since", "0", "--limit", "1")
        page = c.ok_as("bob", *read, "--text", "Éch", "--subject-contains", "UNcH")
        self.assertEqual([i["label"] for i in page["items"]], [hit["label"]])
        self.assertEqual((page["next"], page["more"]), (hit["position"], False))
        for option, value in (
            ("--text", "écho"),
            ("--author", "ali"),
            ("--subject-contains", "absent"),
        ):
            empty = c.ok_as("bob", *read, option, value)
            self.assertEqual(empty["items"], [])
            self.assertEqual(empty["next"], hit["position"])

    def test_read_filters_require_valid_arguments_and_since(self) -> None:
        c = self.c
        for option, value in (
            ("--author", "A"),
            ("--kind", "Note"),
            ("--text", ""),
            ("--subject-contains", ""),
        ):
            c.refused_as("alice", "invalid_argument", "read", "--since", "0", option, value)
            for form in (("alice-1",), ("--exchange", "alice-1", "--since", "0")):
                self.assertEqual(c.as_("alice", "read", *form, option, value).exit_status(), 64)
        self.assertEqual(
            c.as_("alice", "read", "--since", "0", "--text", "a", "--text", "b").exit_status(), 64
        )

    def test_overflow_record_starts_the_next_page(self) -> None:
        c = self.c
        opening = c.submit("alice", "bob", "note", "x" * 60000)
        for _ in range(4):
            c.submit("alice", "bob", "note", "x" * 60000, "--cause", opening["id"])
        for mode in ((), ("--all", "--text", "X"), ("--exchange", opening["label"])):
            first = c.ok_as("bob", "read", "--since", "0", *mode)
            self.assertEqual(len(first["items"]), 4)
            self.assertTrue(first["more"])
            self.assertEqual(first["next"], first["items"][-1]["position"])
            last = c.ok_as("bob", "read", "--since", str(first["next"]), *mode)
            self.assertEqual([item["label"] for item in last["items"]], ["alice-5"])
            self.assertFalse(last["more"])

    def test_read_since_and_paging(self) -> None:
        c = self.c
        for number in range(3):
            c.submit("alice", "bob", "note", f"to bob {number}")
        c.submit("bob", "carol", "note", "between them")
        mine = c.ok_as("alice", "read", "--since", "0")
        self.assertEqual(
            [item["label"] for item in mine["items"]], ["alice-1", "alice-2", "alice-3"]
        )
        self.assertFalse(mine["more"])
        page = c.ok_as("alice", "read", "--since", "0", "--all", "--limit", "2")
        self.assertEqual([item["label"] for item in page["items"]], ["alice-1", "alice-2"])
        self.assertTrue(page["more"])
        rest = c.ok_as("alice", "read", "--since", str(page["next"]), "--all")
        self.assertEqual([item["label"] for item in rest["items"]], ["alice-3", "bob-1"])
        self.assertFalse(rest["more"])
        empty = c.ok_as("alice", "read", "--since", "999")
        self.assertEqual(empty["items"], [])
        self.assertEqual(empty["next"], 999)

    def test_duplicate_and_conflict_by_id(self) -> None:
        c = self.c
        record_id = "6a6b6c6d-1111-4222-8333-444455556666"
        first = c.submit("alice", "bob", "note", "same", "--id", record_id)
        head = c.head()
        again = c.ok_as(
            "alice", "submit", "--to", "bob", "--kind", "note", "--body", "same", "--id", record_id
        )
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["record"], first)
        self.assertEqual(c.head(), head)
        c.refused_as(
            "alice",
            "id_conflict",
            "submit",
            "--to",
            "bob",
            "--kind",
            "note",
            "--body",
            "other",
            "--id",
            record_id,
        )
        c.refused_as(
            "bob",
            "id_conflict",
            "submit",
            "--to",
            "alice",
            "--kind",
            "note",
            "--body",
            "same",
            "--id",
            record_id,
        )


class ArgumentBytes(unittest.TestCase):
    def test_undecodable_record_references(self) -> None:
        c = Commons(self, "alice", "bob")
        for args in (("read", b"\xff"), ("read", "--exchange", b"\xff")):
            self.check_bytes(c, "unknown_record", *args)
        self.check_submit(c, "unknown_cause", ["--cause", b"\xff"])

    def test_repeated_undecodable_cause_is_a_logged_form_refusal(self) -> None:
        c = Commons(self, "alice", "bob")
        self.check_submit(c, "invalid_record", ["--cause", b"\xff", "--cause", b"\xff"])
        self.assertEqual(c.query("SELECT code FROM refusals"), [("invalid_record",)])

    def test_undecodable_id(self) -> None:
        self.check_submit(Commons(self, "alice", "bob"), "invalid_record", [], uid=b"\xff")

    def test_undecodable_recipient(self) -> None:
        self.check_submit(Commons(self, "alice", "bob"), "invalid_record", [], recipient=b"\xff")

    def check_submit(
        self, c, code, extra, *, uid="42424242-1111-4222-8333-444455556666", recipient="bob"
    ):
        self.check_bytes(
            c,
            code,
            "submit",
            "--id",
            uid,
            "--kind",
            "note",
            "--to",
            recipient,
            "--body",
            "x",
            *extra,
        )

    def check_bytes(self, c, code, *args):
        before = c.head()
        status, doc, _ = run_axs([*args, "--enrollment", c.enrollment("alice")])
        self.assertEqual(status, 2, doc)
        self.assertEqual(doc["refusal"]["code"], code)
        self.assertEqual(c.head(), before)


class Enrollment(unittest.TestCase):
    def setUp(self) -> None:
        self.c = Commons(self, "alice")

    def test_layout_and_modes(self) -> None:
        c = self.c
        reply = c.enroll("bob", "--runtime", "codex")
        self.assertEqual(reply["enrollment"], c.enrollment("bob"))
        self.assertEqual(stat.S_IMODE(os.stat(c.folder).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(reply["enrollment"]).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(reply["command"]).st_mode), 0o700)
        for part in ("drafts", "outgoing", "incoming"):
            self.assertEqual(
                stat.S_IMODE(os.stat(Path(c.folder, "work", "bob", part)).st_mode), 0o700
            )
        self.assertEqual(
            c.events("participant.enrolled")[-1],
            {"name": "bob", "runtime": "codex", "signals": False},
        )
        self.assertEqual(c.events("participant.enrolled")[0]["runtime"], "unspecified")
        identity = json.loads(Path(c.folder, "commons.json").read_text())
        self.assertEqual(sorted(identity), ["axs", "created_at_ms", "id", "name"])

    def test_init_refusals(self) -> None:
        c = self.c
        self.assertEqual(
            c.run("init", "--commons", c.folder, "--name", "x").document()["refusal"]["code"],
            "commons_exists",
        )
        busy = Path(c.temporary, "busy")
        busy.mkdir()
        (busy / "file").write_text("x")
        self.assertEqual(
            c.run("init", "--commons", str(busy), "--name", "x").document()["refusal"]["code"],
            "commons_exists",
        )
        self.assertEqual(
            c.run(
                "init", "--commons", str(Path(c.temporary, "new")), "--name", "Bad Name"
            ).document()["refusal"]["code"],
            "invalid_argument",
        )
        empty = Path(c.temporary, "empty")
        empty.mkdir()
        self.assertEqual(c.run("init", "--commons", str(empty), "--name", "fresh").exit_status(), 0)
        self.assertEqual(sorted(os.listdir(c.temporary)), sorted(["commons", "busy", "empty"]))


class Artifacts(unittest.TestCase):
    """artifact put and get: digests, duplicates, limits and safe file access."""

    def setUp(self) -> None:
        self.c = Commons(self, "alice", "bob")

    def test_put_cite_and_get(self) -> None:
        c = self.c
        (c.outgoing("alice") / "log.txt").write_bytes(b"line\n" * 100)
        stored = c.ok_as("alice", "artifact", "put", "log.txt")
        digest = stored["artifact"]["sha256"]
        self.assertEqual(stored["artifact"]["size"], 500)
        self.assertFalse(stored["duplicate"])
        file = Path(c.folder, "artifacts", digest)
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o400)
        head = c.head()
        again = c.ok_as("alice", "artifact", "put", "log.txt")
        self.assertTrue(again["duplicate"])
        self.assertEqual(c.head(), head)
        record = c.submit("alice", "bob", "note", "See the log.", "--ref", digest)
        body = json.loads(c.query("SELECT bytes FROM records WHERE id = ?", record["id"])[0][0])
        self.assertEqual(body["refs"], [{"sha256": digest, "size": 500}])
        head = c.head()
        fetched = c.ok_as("bob", "artifact", "get", digest)
        self.assertEqual(Path(fetched["file"]).read_bytes(), b"line\n" * 100)
        self.assertEqual(c.head(), head, "fetching appended an event")
        self.assertEqual(c.audit("--artifacts").exit_status(), 0)

    def test_refusals(self) -> None:
        c = self.c
        c.refused_as("alice", "unknown_file", "artifact", "put", "nothing")
        c.refused_as("alice", "invalid_argument", "artifact", "put", ".hidden")
        c.refused_as("alice", "unknown_artifact", "artifact", "get", "f" * 64)
        c.refused_as(
            "alice",
            "unknown_artifact",
            "submit",
            "--to",
            "bob",
            "--kind",
            "note",
            "--body",
            "x",
            "--ref",
            "f" * 64,
        )
        with open(c.outgoing("alice") / "big.bin", "wb") as big:
            big.truncate(vocabulary.ARTIFACT_BYTES + 1)
        c.refused_as("alice", "artifact_too_large", "artifact", "put", "big.bin")
        with open(c.outgoing("alice") / "max.bin", "wb") as limit:
            limit.truncate(vocabulary.ARTIFACT_BYTES)
        self.assertEqual(
            c.ok_as("alice", "artifact", "put", "max.bin")["artifact"]["size"],
            vocabulary.ARTIFACT_BYTES,
        )

    def test_damaged_artifact_is_not_fetched(self) -> None:
        c = self.c
        (c.outgoing("alice") / "data").write_bytes(b"original")
        digest = c.ok_as("alice", "artifact", "put", "data")["artifact"]["sha256"]
        file = Path(c.folder, "artifacts", digest)
        file.chmod(0o644)
        file.write_bytes(b"damaged!")
        ended = c.as_("bob", "artifact", "get", digest)
        self.assertEqual(ended.exit_status(), 3)
        self.assertEqual(ended.document()["failure"]["code"], "file_error")
        self.assertEqual(os.listdir(Path(c.folder, "work", "bob", "incoming")), [])
        self.assertEqual(c.audit("--artifacts").exit_status(), 3)


class QueryPlans(unittest.TestCase):
    """The lookups that grow with the commons go through an index, never a table scan."""

    def test_record_lookups_use_indexes(self) -> None:
        c = Commons(self, "alice")
        lookups: list[tuple[str, tuple[object, ...] | dict[str, object]]] = [
            (store._SELECT_RECORD_BY_ID, ("x",)),
            (store._SELECT_RECORD_BY_LABEL, ("x",)),
            (store._SELECT_RECORDS_AFTER, (0, 5)),
            (store._SELECT_EXCHANGE_AFTER, ("x", 0, 5)),
            (store._SELECT_MINE_AFTER, {"name": "alice", "since": 0, "count": 5}),
            (store._SELECT_WORKLIST, ("alice", "admitted", "presented", 5)),
        ]
        conn = c.connect()
        try:
            for sql, params in lookups:
                with self.subTest(sql=sql[:60]):
                    plan = " | ".join(
                        row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params)
                    )
                    for table in ("records", "recipients", "causes"):
                        self.assertNotIn(f"SCAN {table}", plan)
                    self.assertNotIn("recipients_by_position (recipient=?)", plan)
        finally:
            conn.close()
