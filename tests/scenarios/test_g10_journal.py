"""G10 one journal: positions count events, each event chains onto the previous hash (section 9)."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

from .harness import (
    ZERO_HASH,
    ScenarioCase,
    Window,
    find_event_time,
    recorded_lines,
    recording_command,
    without,
)


class StoreVersion(ScenarioCase):
    def form(self, c):
        with closing(sqlite3.connect(c.store)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            kept = db.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' "
                "AND name IN ('skips', 'markers') ORDER BY name"
            )
            return version, [row[0] for row in kept]

    def prior_store(self):
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        with closing(sqlite3.connect(c.store)) as db:
            db.executescript(
                "DROP TABLE IF EXISTS skips; DROP TABLE IF EXISTS markers; PRAGMA user_version = 1;"
            )
        return c

    def test_new_store_and_upgrade_on_first_event(self):
        self.assertEqual(self.form(self.commons("a", folder="fresh")), (2, ["markers", "skips"]))
        c = self.prior_store()
        before = self.ok(c.audit())
        self.assertEqual(c.status()["participants"]["b"]["skipped"]["records"], 0)
        self.assertEqual(self.form(c), (1, []))
        self.refuse(c, "unknown_record", "a", "receipt", "nobody-1")
        self.assertEqual(self.form(c), (1, []))
        self.assertEqual(self.ok(c.audit()), before)
        self.present(c, "b")
        self.assertEqual(self.form(c), (2, ["markers", "skips"]))
        self.assertEqual(c.head()[0], before["position"] + 1)

    def test_killed_first_write_leaves_the_old_store(self):
        c = self.prior_store()
        before = self.ok(c.audit())
        self.killed(c.submit("a", "b", fault="die_before_commit", raw=True))
        self.assertEqual(self.ok(c.audit()), before)
        self.assertEqual(self.form(c), (1, []))
        self.present(c, "b")
        self.assertEqual(self.form(c), (2, ["markers", "skips"]))
        self.assertEqual(c.head()[0], before["position"] + 1)


class Positions(ScenarioCase):
    def test_positions_count_events_from_one(self):
        """Section 9: positions 1, 2, 3 ...; every change of state is exactly one event."""
        c = self.bare()
        c.init()
        self.assertEqual(c.head()[0], 1, "commons.created is event 1")
        self.advanced(c, 1, lambda: c.enroll("a"))
        self.advanced(c, 1, lambda: c.enroll("b"))
        record = self.advanced(c, 1, lambda: self.admit(c, "a", "b"))
        self.assertEqual(record["position"], 4)
        self.assertEqual(
            c.head()[0], record["position"], "the record's position is its admission event's"
        )
        self.advanced(c, 1, lambda: c.worklist("b"))
        self.advanced(c, 1, lambda: c.receive("b", record["id"]))
        self.advanced(c, 1, lambda: c.put_artifact("a", "f.txt", b"bytes"))
        self.advanced(c, 1, lambda: c.set_signal("b", recording_command(self.root / "s.jsonl")))
        self.advanced(c, 1, lambda: c.set_signal("b"))
        self.assertEqual(c.head()[0], 9)

    def test_status_and_audit_report_the_same_head(self):
        """Sections 6.2 and 9: the audit's position and hash are the journal head status reports."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        self.take(c, "b", record["id"])
        status = self.check_status(c.status(), c)
        audit = self.check_audit_pass(self.ok(c.audit()))
        self.assertEqual(
            (audit["position"], audit["hash"]),
            (status["journal"]["position"], status["journal"]["hash"]),
        )
        self.assertEqual(audit["events"], status["journal"]["position"])
        self.assertEqual(audit["records"], status["records"])
        self.assertEqual(audit["records"], 1)

    def test_each_event_changes_the_head_hash(self):
        """Section 9: the hash chain moves with every event."""
        c = self.commons("a", "b")
        hashes = [c.head()[1]]
        self.admit(c, "a", "b")
        hashes.append(c.head()[1])
        self.present(c, "b")
        hashes.append(c.head()[1])
        self.assertEqual(len(set(hashes)), 3)


class HashChain(ScenarioCase):
    """Section 9: hash = SHA-256(canonical({position, at_ms, type, payload, previous})).

    No command reports an event's time, so each event's ``at_ms`` is searched
    within the wall-clock window of the command that wrote it.
    """

    def chained(self, c, type_, action, payload_of, hints_of=lambda value: (), label=None):
        """Run ``action`` (one event of ``type_``), check the new head hash, return its value."""
        before = c.head()
        with Window() as w:
            value = action()
        after = c.head()
        with self.subTest(event=label or type_):
            self.assertEqual(after[0], before[0] + 1, f"{type_}: one event")
            payload = payload_of(value)
            found = find_event_time(
                after[1],
                after[0],
                type_,
                payload,
                before[1],
                w.start - Window.SLACK_MS,
                w.end + Window.SLACK_MS,
                hints_of(value),
            )
            self.assertIsNotNone(
                found,
                f"no time in the command's window makes the {type_} event with payload "
                f"{json.dumps(payload, sort_keys=True)} at position {after[0]} "
                "hash to the reported head (section 9)",
            )
        return value

    def test_first_event_is_commons_created_chained_on_zeros(self):
        """Section 9: the first event is commons.created with previous = 64 zeros."""
        c = self.bare()
        with Window() as w:
            obj = c.init("team")
        identity = json.loads((c.dir / "commons.json").read_text(encoding="utf-8"))
        position, digest = c.head()
        self.assertEqual(position, 1)
        payload = {"id": obj["commons"]["id"], "name": "team", "axs": 1}
        found = find_event_time(
            digest,
            1,
            "commons.created",
            payload,
            ZERO_HASH,
            w.start - Window.SLACK_MS,
            w.end + Window.SLACK_MS,
            [identity.get("created_at_ms")],
        )
        self.assertIsNotNone(
            found, "the head after init is not the hash of commons.created (section 9)"
        )

    def test_repeating_a_replacement_appends_and_keeps_the_new_command(self):
        """Sections 6.2 and 10: status shows a flag, each set writes, the replacement runs."""
        c = self.commons("a")
        old = self.root / "old.jsonl"
        new = self.root / "new.jsonl"
        c.enroll("b", signal_command=recording_command(old))
        before = without(c.status(), "journal")
        self.assertIs(before["participants"]["b"]["signals"], True)
        command = recording_command(new)
        for attempt in ("replace", "repeat"):
            obj = self.chained(
                c,
                "participant.signal_set",
                lambda: c.set_signal("b", command),
                lambda _: {"name": "b", "signals": True},
                label=attempt,
            )
            self.assertEqual(obj["participant"], "b")
            self.assertIs(obj["signals"], True)
            self.assertEqual(without(c.status(), "journal"), before)
        self.assertEqual(recorded_lines(new), [])
        sent = self.advanced(c, 2, lambda: self.ok(c.sym("a", "signal", "b")))
        signal = self.check_signal(sent, "b")
        self.assertEqual(signal["outcome"], "queued")
        self.assertEqual(recorded_lines(new), [[f"AXS: worklist {signal['nonce']}"]])
        self.assertEqual(recorded_lines(old), [])

    def test_repeating_a_removal_appends_nothing(self):
        """Sections 6.2 and 10: only the first removal changes the participant."""
        c = self.commons("a")
        lines = self.root / "signals.jsonl"
        c.enroll("b", signal_command=recording_command(lines))
        first = self.chained(
            c,
            "participant.signal_set",
            lambda: c.set_signal("b"),
            lambda _: {"name": "b", "signals": False},
        )
        self.assertEqual(first["participant"], "b")
        self.assertIs(first["signals"], False)
        again = self.unchanged(c, lambda: c.set_signal("b"))
        self.assertEqual(again["participant"], "b")
        self.assertIs(again["signals"], False)
        self.assertIs(c.status()["participants"]["b"]["signals"], False)
        self.refuse(c, "signal_unsupported", "a", "signal", "b")
        self.assertEqual(recorded_lines(lines), [])

    def test_each_event_type_hashes_as_section_9_says(self):
        """Section 9: each event type's hash follows the formula and chains on the previous."""
        c = self.commons()
        self.chained(
            c,
            "participant.enrolled",
            lambda: c.enroll("a", runtime="scenario"),
            lambda _: {"name": "a", "runtime": "scenario", "signals": False},
        )
        self.chained(
            c,
            "participant.enrolled",
            lambda: c.enroll(
                "b", runtime="human", signal_command=recording_command(self.root / "s")
            ),
            lambda _: {"name": "b", "runtime": "human", "signals": True},
            label="participant.enrolled with a signal command",
        )
        self.chained(
            c,
            "participant.signal_set",
            lambda: c.set_signal("b"),
            lambda _: {"name": "b", "signals": False},
        )
        self.chained(
            c,
            "participant.enrolled",
            lambda: c.enroll("plain", runtime=None),
            lambda _: {"name": "plain", "runtime": "unspecified", "signals": False},
            label="participant.enrolled without --runtime",
        )
        data = b"artifact bytes\n"
        artifact = self.chained(
            c,
            "artifact.stored",
            lambda: c.put_artifact("a", "a.txt", data),
            lambda art: {"sha256": art["sha256"], "size": len(data), "by": "a"},
        )

        def admitted_payload(admitted):
            stored = c.read_record("a", admitted["id"])["record"]
            return {
                "id": admitted["id"],
                "label": admitted["label"],
                "fingerprint": admitted["fingerprint"],
                "author": stored["author"],
                "recipients": stored["recipients"],
                "exchange": stored["exchange"],
                "kind": stored["kind"],
                "causes": stored["causes"],
                "refs": stored["refs"],
            }

        record = self.chained(
            c,
            "record.admitted",
            lambda: self.admit(c, "a", "b", "request", refs=[artifact["sha256"]]),
            admitted_payload,
            lambda r: [r["admitted_at_ms"]],
            label="record.admitted with a ref",
        )
        self.chained(
            c,
            "record.admitted",
            lambda: self.admit(c, "b", "a", "result", causes=[record["id"]]),
            admitted_payload,
            lambda r: [r["admitted_at_ms"]],
            label="record.admitted with a cause",
        )
        self.chained(
            c,
            "record.presented",
            lambda: c.worklist("b")["items"],
            lambda items: {"to": "b", "records": [record["id"]]},
            lambda items: [items[0]["presented_at_ms"]],
        )
        self.chained(
            c,
            "record.received",
            lambda: c.receive("b", record["id"]),
            lambda _: {"by": "b", "records": [record["id"]]},
        )
