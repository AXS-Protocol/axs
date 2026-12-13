"""Planted violations: each damages one thing in a copy of a healthy commons; the audit fails."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import patch

from axs import audit, cli, store
from axs.journal import event_hash


def _ok(*argv: str) -> dict[str, Any]:
    """Run a command that must succeed."""
    ended = cli.run(list(argv))
    assert ended.exit_status() == 0, ended.document()
    return dict(ended.document())


class AuditSchema(unittest.TestCase):
    def test_projections_match_rebuilt_schema(self):
        with (
            closing(sqlite3.connect(":memory:")) as stored,
            closing(sqlite3.connect(":memory:")) as rebuilt,
        ):
            for db, schema in ((stored, store.SCHEMA), (rebuilt, audit._REBUILT_SCHEMA)):
                for sql in schema:
                    db.execute(sql)
            tables = {
                r[0] for r in rebuilt.execute("SELECT name FROM sqlite_schema WHERE type='table'")
            }
            self.assertEqual({table.name for table in audit._TABLES}, tables)
            for table in audit._TABLES:
                expected = [
                    r[0]
                    for r in rebuilt.execute(
                        "SELECT name FROM pragma_table_info(?) ORDER BY cid", (table.name,)
                    )
                ]
                for db, sql in (
                    (stored, table.stored_query or table.query),
                    (rebuilt, table.query),
                ):
                    with self.subTest(table=table.name, sql=sql):
                        self.assertEqual([c[0] for c in db.execute(sql).description], expected)
                        self.assertEqual(
                            sql.split(" ORDER BY ")[1].split(", "), expected[: table.key_length]
                        )


class Plants(unittest.TestCase):
    """The audit passes on the healthy copy, then fails on the planted damage."""

    healthy: ClassVar[str]
    digest: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        temporary = tempfile.mkdtemp(prefix="axs-audit-")
        cls.addClassCleanup(shutil.rmtree, temporary, True)
        cls.healthy = os.path.join(temporary, "commons")
        folder = cls.healthy
        _ok("init", "--commons", folder, "--name", "audited")
        for name in ("alice", "bob"):
            _ok("enroll", "--commons", folder, name)
        _ok("enroll", "--commons", folder, "carol")

        def as_(name: str, *argv: str) -> dict[str, Any]:
            return _ok(*argv, "--enrollment", os.path.join(folder, "enrollments", f"{name}.json"))

        as_("alice", "submit", "--to", "bob", "--kind", "request", "--body", "Build the parser.")
        as_("bob", "worklist")
        as_("bob", "receive", "alice-1")
        Path(folder, "work", "bob", "outgoing", "log.txt").write_text("build log\n")
        cls.digest = as_("bob", "artifact", "put", "log.txt")["artifact"]["sha256"]
        as_(
            "bob",
            "submit",
            "--to",
            "alice",
            "--kind",
            "result",
            "--body",
            "Built.",
            "--cause",
            "alice-1",
            "--ref",
            cls.digest,
        )
        as_(
            "alice", "submit", "--to", "bob,carol", "--kind", "finding", "--body", "Tests are slow."
        )
        as_(
            "alice",
            "submit",
            "--to",
            "bob,carol",
            "--kind",
            "correction",
            "--body",
            "Only one is.",
            "--cause",
            "alice-2",
        )
        as_("carol", "worklist")
        as_("carol", "receive", "alice-2")
        _ok(
            "set-signal",
            "--commons",
            folder,
            "carol",
            "--signal-command",
            json.dumps([sys.executable, "-c", "pass"]),
        )
        as_("alice", "signal", "carol")
        cli.run(
            [
                "receipt",
                "nobody-1",
                "--enrollment",
                os.path.join(folder, "enrollments", "alice.json"),
            ]
        )

    def setUp(self) -> None:
        self.folder = tempfile.mkdtemp(prefix="axs-plant-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        os.rmdir(self.folder)
        shutil.copytree(self.healthy, self.folder)

    def execute(self, *statements: tuple[str, tuple[object, ...]]) -> None:
        conn = sqlite3.connect(os.path.join(self.folder, "commons.sqlite"), isolation_level=None)
        try:
            for sql, params in statements:
                conn.execute(sql, params)
        finally:
            conn.close()

    def one(self, sql: str, *params: object) -> tuple[Any, ...]:
        conn = sqlite3.connect(os.path.join(self.folder, "commons.sqlite"))
        try:
            row = conn.execute(sql, params).fetchone()
        finally:
            conn.close()
        assert row is not None, sql
        return tuple(row)

    def audit(self, *options: str) -> tuple[int, dict[str, Any]]:
        ended = cli.run(["audit", "--commons", self.folder, *options])
        return ended.exit_status(), dict(ended.document())

    def assert_plant_caught(self, plant: Callable[[], None], *options: str) -> dict[str, Any]:
        status, document = self.audit(*options)
        self.assertEqual(status, 0, document)
        plant()
        status, document = self.audit(*options)
        self.assertEqual(status, 3, document)
        failure = document["failure"]
        self.assertEqual((failure["code"], failure["committed"]), ("audit_failed", "no"))
        self.assertIsInstance(failure["position"], int)
        return dict(failure)

    def event_position(self, event_type: str) -> int:
        return int(self.one("SELECT min(position) FROM events WHERE type = ?", event_type)[0])

    # The plants named in the brief.

    def test_body_byte(self) -> None:
        data = self.one("SELECT bytes FROM records WHERE label = 'alice-1'")[0]
        damaged = data.replace(b"parser", b"pArser")
        caught = self.assert_plant_caught(
            lambda: self.execute(
                ("UPDATE records SET bytes = ? WHERE label = 'alice-1'", (damaged,))
            )
        )
        self.assertEqual(
            caught["position"], self.one("SELECT position FROM records WHERE label = 'alice-1'")[0]
        )

    def test_deleted_event_in_the_middle(self) -> None:
        caught = self.assert_plant_caught(
            lambda: self.execute(("DELETE FROM events WHERE position = 6", ()))
        )
        self.assertEqual(caught["position"], 6)

    def test_deleted_last_event(self) -> None:
        self.assert_plant_caught(
            lambda: self.execute(
                ("DELETE FROM events WHERE position = (SELECT max(position) FROM events)", ())
            )
        )

    def test_payload_changed_without_its_hash(self) -> None:
        position = self.event_position("record.received")
        caught = self.assert_plant_caught(
            lambda: self.execute(
                (
                    "UPDATE events SET payload = replace(payload, '\"bob\"', '\"carol\"') "
                    "WHERE position = ?",
                    (position,),
                )
            )
        )
        self.assertEqual(caught["position"], position)

    def rehash(self, position: int, member: str, value: object) -> None:
        """Change one payload member of an event and give the event its new hash."""
        at_ms, event_type, payload, previous = self.one(
            "SELECT at_ms, type, payload, previous FROM events WHERE position = ?", position
        )
        changed = json.loads(payload)
        if value is None:
            del changed[member]
        else:
            changed[member] = value
        text = json.dumps(changed, separators=(",", ":"), sort_keys=True)
        digest = event_hash(position, at_ms, event_type, changed, previous)
        self.execute(
            ("UPDATE events SET payload = ?, hash = ? WHERE position = ?", (text, digest, position))
        )

    def test_payload_and_its_hash_changed_but_not_the_chain(self) -> None:
        position = self.event_position("participant.enrolled")
        caught = self.assert_plant_caught(lambda: self.rehash(position, "runtime", "changed"))
        self.assertEqual(caught["position"], position + 1)
        self.assertIn("hash of the event before it", caught["detail"])

    def test_rehashed_payload_that_breaks_a_rule(self) -> None:
        position = self.event_position("record.received")
        caught = self.assert_plant_caught(lambda: self.rehash(position, "by", "carol"))
        self.assertEqual(caught["position"], position)

    def test_state_changed_without_an_event(self) -> None:
        self.assert_plant_caught(
            lambda: self.execute(
                (
                    "UPDATE recipients SET state = 'received' "
                    "WHERE recipient = 'carol' AND state = 'presented'",
                    (),
                )
            )
        )

    def test_presentation_removed_but_reception_kept(self) -> None:
        self.assert_plant_caught(
            lambda: self.execute(
                (
                    "UPDATE recipients SET presented_position = NULL, presented_at_ms = NULL "
                    "WHERE recipient = 'bob' AND received_position IS NOT NULL",
                    (),
                )
            )
        )

    def test_label_changed(self) -> None:
        self.assert_plant_caught(
            lambda: self.execute(
                ("UPDATE records SET label = 'alice-9' WHERE label = 'alice-2'", ())
            )
        )

    def test_record_without_an_admission_event(self) -> None:
        def plant() -> None:
            row = self.one("SELECT * FROM records WHERE label = 'alice-1'")
            record_id = "ffffffff-0000-4000-8000-000000000000"
            self.execute(
                (
                    "INSERT INTO records "
                    "VALUES (?, 'alice-99', 'alice', 99, ?, 'note', ?, ?, 9999, ?)",
                    (record_id, record_id, row[6], row[7], row[9]),
                ),
            )

        caught = self.assert_plant_caught(plant)
        self.assertEqual(caught["position"], 9999)

    def test_two_events_swapped(self) -> None:
        def plant() -> None:
            first = self.one(
                "SELECT at_ms, type, payload, previous, hash FROM events WHERE position = 4"
            )
            second = self.one(
                "SELECT at_ms, type, payload, previous, hash FROM events WHERE position = 5"
            )
            update = (
                "UPDATE events SET at_ms = ?, type = ?, payload = ?, previous = ?, hash = ? "
                "WHERE position = ?"
            )
            self.execute((update, (*second, 4)), (update, (*first, 5)))

        caught = self.assert_plant_caught(plant)
        self.assertEqual(caught["position"], 4)

    def test_refusals_table_is_not_audited(self) -> None:
        status, _ = self.audit()
        self.assertEqual(status, 0)
        self.assertGreater(self.one("SELECT count(*) FROM refusals")[0], 0)
        self.execute(
            ("UPDATE refusals SET code = 'name_taken', detail = 'planted'", ()),
            (
                "INSERT INTO refusals (at_ms, participant, command, code, detail) "
                "VALUES (1, NULL, 'x', 'y', 'z')",
                (),
            ),
        )
        status, document = self.audit()
        self.assertEqual(status, 0, document)

    # One plant for every other derived table and for the files.

    def test_cause_removed(self) -> None:
        self.assert_plant_caught(
            lambda: self.execute(
                (
                    "DELETE FROM causes WHERE ordinal = 0 "
                    "AND record_id = (SELECT id FROM records WHERE label = 'alice-3')",
                    (),
                )
            )
        )

    def test_answer_removed(self) -> None:
        self.assert_plant_caught(
            lambda: self.execute(("UPDATE recipients SET answered_position = NULL", ()))
        )

    def test_ref_size_is_not_a_boolean(self):
        enrollment = os.path.join(self.folder, "enrollments", "alice.json")
        Path(self.folder, "work", "alice", "outgoing", "byte").write_bytes(b"x")
        ref = _ok("artifact", "put", "byte", "--enrollment", enrollment)["ref"]
        record = _ok(
            "submit",
            "--to",
            "bob",
            "--kind",
            "note",
            "--body",
            "x",
            "--ref",
            ref,
            "--enrollment",
            enrollment,
        )["record"]

        def plant():
            stored = json.loads(
                self.one("SELECT bytes FROM records WHERE id = ?", (record["id"]))[0]
            )
            stored["refs"][0]["size"] = True
            data = json.dumps(stored, sort_keys=True, separators=(",", ":")).encode()
            fingerprint = hashlib.sha256(data).hexdigest()
            self.execute(
                (
                    "UPDATE records SET bytes=?, fingerprint=? WHERE id=?",
                    (data, fingerprint, record["id"]),
                )
            )
            self.rehash(record["position"], "fingerprint", fingerprint)

        failure = self.assert_plant_caught(plant)
        self.assertIn("refs", failure["detail"])

    def test_linked_artifacts_directory(self):
        def plant():
            folder = Path(self.folder, "artifacts")
            folder.symlink_to(
                folder.rename(folder.with_name("elsewhere")), target_is_directory=True
            )

        failure = self.assert_plant_caught(plant, "--artifacts")
        self.assertEqual(failure["position"], self.event_position("artifact.stored"))

    def test_boolean_identity(self):
        def plant():
            path = Path(self.folder, "commons.json")
            obj = json.loads(path.read_bytes())
            obj["axs"] = True
            path.write_text(json.dumps(obj))

        self.assertEqual(self.assert_plant_caught(plant)["position"], 1)

    def test_linked_identity(self):
        def plant():
            path = Path(self.folder, "commons.json")
            path.symlink_to(path.rename(path.with_name("elsewhere")))

        self.assertEqual(self.assert_plant_caught(plant)["position"], 1)

    def test_unhashable_event(self):
        failure = self.assert_plant_caught(
            lambda: self.execute(("UPDATE events SET at_ms = ? WHERE position = 1", (2**53,)))
        )
        self.assertEqual(failure["position"], 1)

    def test_artifact_io_error(self):
        with patch.object(audit.os, "read", side_effect=OSError("read failed")):
            status, reply = self.audit("--artifacts")
        self.assertEqual(status, 3)
        self.assertEqual(reply["failure"]["code"], "audit_failed")
        self.assertEqual(reply["failure"]["position"], self.event_position("artifact.stored"))

    def test_artifact_too_long_is_not_hashed(self):
        path = Path(self.folder, "artifacts", self.digest)
        path.chmod(0o600)
        with path.open("ab") as out:
            out.write(b"x")
        with patch.object(audit.os, "read", side_effect=AssertionError("unexpected read")):
            status, reply = self.audit("--artifacts")
        self.assertEqual(status, 3)
        self.assertEqual(reply["failure"]["position"], self.event_position("artifact.stored"))

    def test_earliest_projection_defect(self):
        self.execute(("UPDATE records SET label = label || 'x'", ()))
        status, reply = self.audit()
        self.assertEqual(status, 3)
        self.assertEqual(
            reply["failure"]["position"], self.one("SELECT min(position) FROM records")[0]
        )

    def test_artifact_size_changed(self) -> None:
        self.assert_plant_caught(lambda: self.execute(("UPDATE artifacts SET size = size + 1", ())))

    def automatic_cue(self) -> tuple[str, int]:
        enrollment = os.path.join(self.folder, "enrollments", "carol.json")
        _ok("worklist", "--enrollment", enrollment)
        sent = _ok(
            "submit",
            "--enrollment",
            os.path.join(self.folder, "enrollments", "alice.json"),
            "--to",
            "carol",
            "--kind",
            "note",
            "--body",
            "new",
        )
        self.assertEqual(sent["signals"], {"carol": "queued"})
        position, raw = self.one(
            "SELECT position, payload FROM events WHERE type='signal.intended' "
            "ORDER BY position DESC LIMIT 1"
        )
        self.assertEqual(json.loads(raw)["record"], sent["record"]["id"])
        return sent["record"]["id"], position

    def test_manual_signal_too_soon_after_automatic_cue(self) -> None:
        self.automatic_cue()
        _, position = self.automatic_cue()
        failure = self.assert_plant_caught(lambda: self.rehash(position, "record", None))
        self.assertEqual(failure["position"], position)
        self.assertIn("less than a minute", failure["detail"])

    def test_cue_must_follow_its_admission(self) -> None:
        record, _ = self.automatic_cue()
        position = self.event_position("signal.intended")
        failure = self.assert_plant_caught(lambda: self.rehash(position, "record", record))
        self.assertEqual(failure["position"], position)

    def test_cue_needs_its_recipient(self) -> None:
        _, position = self.automatic_cue()
        (record,) = self.one("SELECT id FROM records WHERE label = 'alice-1'")
        failure = self.assert_plant_caught(lambda: self.rehash(position, "record", record))
        self.assertEqual(failure["position"], position)

    def test_cue_needs_its_author(self) -> None:
        _, position = self.automatic_cue()
        failure = self.assert_plant_caught(lambda: self.rehash(position, "by", "bob"))
        self.assertEqual(failure["position"], position)

    def test_only_one_cue_per_record_and_target(self) -> None:
        record, _ = self.automatic_cue()
        _, position = self.automatic_cue()
        failure = self.assert_plant_caught(lambda: self.rehash(position, "record", record))
        self.assertEqual(failure["position"], position)

    def test_reopening_a_released_obligation(self) -> None:
        enrollment = os.path.join(self.folder, "enrollments", "alice.json")
        args = ("submit", "--to", "bob", "--enrollment", enrollment, "--body", "Check")
        ask = _ok(*args, "--kind", "request")["record"]["id"]
        _ok(*args, "--kind", "release", "--cause", ask)
        self.assert_plant_caught(
            lambda: self.execute(
                (
                    "UPDATE recipients SET asking = 1 WHERE record_id = ? AND recipient = 'bob'",
                    (ask,),
                )
            )
        )

    def test_signal_outcome_changed(self) -> None:
        self.assert_plant_caught(
            lambda: self.execute(("UPDATE signals SET outcome = 'failed'", ()))
        )

    def test_signal_command_removed(self) -> None:
        self.assert_plant_caught(
            lambda: self.execute(
                ("UPDATE participants SET signal_command = NULL WHERE name = 'carol'", ())
            )
        )

    def test_commons_renamed(self) -> None:
        self.assert_plant_caught(lambda: self.execute(("UPDATE commons SET name = 'other'", ())))

    def test_commons_file_changed(self) -> None:
        path = Path(self.folder, "commons.json")

        def plant() -> None:
            identity = json.loads(path.read_text())
            identity["name"] = "other"
            path.write_text(json.dumps(identity))

        caught = self.assert_plant_caught(plant)
        self.assertEqual(caught["position"], 1)

    def test_artifact_file_damaged(self) -> None:
        file = Path(self.folder, "artifacts", self.digest)

        def plant() -> None:
            file.chmod(0o644)
            file.write_text("forged log\n")

        self.assert_plant_caught(plant, "--artifacts")
        status, _ = self.audit()
        self.assertEqual(status, 0, "without --artifacts the files are not re-hashed")

    def test_admission_rule_broken_in_a_consistent_journal(self) -> None:
        """A self-consistent journal whose record breaks section 4 is still caught."""

        def plant() -> None:
            conn = sqlite3.connect(
                os.path.join(self.folder, "commons.sqlite"), isolation_level=None
            )
            try:
                position, digest = conn.execute(
                    "SELECT position, hash FROM events ORDER BY position DESC LIMIT 1"
                ).fetchone()
                record_id = "eeeeeeee-0000-4000-8000-000000000000"
                body = {
                    "axs": 1,
                    "author": "alice",
                    "body": "x",
                    "causes": [],
                    "exchange": record_id,
                    "id": record_id,
                    "kind": "result",
                    "recipients": ["bob"],
                    "refs": [],
                }
                data = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
                fingerprint = hashlib.sha256(data).hexdigest()
                payload = {
                    "author": "alice",
                    "causes": [],
                    "exchange": record_id,
                    "fingerprint": fingerprint,
                    "id": record_id,
                    "kind": "result",
                    "label": "alice-4",
                    "recipients": ["bob"],
                    "refs": [],
                }
                new = position + 1
                conn.execute(
                    "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        new,
                        5,
                        "record.admitted",
                        json.dumps(payload, separators=(",", ":"), sort_keys=True),
                        digest,
                        event_hash(new, 5, "record.admitted", payload, digest),
                    ),
                )
                conn.execute(
                    "INSERT INTO records "
                    "VALUES (?, 'alice-4', 'alice', 4, ?, 'result', ?, ?, ?, 5)",
                    (record_id, record_id, fingerprint, data, new),
                )
                conn.execute(
                    "INSERT INTO recipients (record_id, recipient, author, record_position, "
                    "asking, state) VALUES (?, 'bob', 'alice', ?, 0, 'admitted')",
                    (record_id, new),
                )
            finally:
                conn.close()

        caught = self.assert_plant_caught(plant)
        self.assertIn("result", caught["detail"])


if __name__ == "__main__":
    unittest.main()
