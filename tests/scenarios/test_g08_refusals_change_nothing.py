"""G8 a refusal changes nothing: every refusal code provoked, the journal head compared.

Codes provoked in other modules as well: capacity_exhausted (test_g11_capacity),
artifact_too_large (test_artifacts), signal_too_soon (test_g12_signal).  The
last test here checks that the suite as a whole provokes every code of the
vocabulary.
"""

from __future__ import annotations

import os
import re

from .harness import HERE, REFUSALS, ScenarioCase, new_id, recording_command


class EachRefusal(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.c = self.commons("a", "b", "c")

    def snapshot(self):
        status = self.c.status()
        return (
            status["journal"],
            status["records"],
            status["artifacts"],
            sorted(status["participants"]),
        )

    def test_not_enrolled(self):
        """G8 not_enrolled: an enrollment whose key does not match changes nothing."""
        content = self.c.enrollment_content("a")
        content["key"] = "0" * 64 if content["key"] != "0" * 64 else "1" * 64
        path = self.c.plant_enrollment("stranger.json", content)
        self.before_audit(lambda: path.unlink(missing_ok=True))
        before = self.snapshot()
        self.refuse(self.c, "not_enrolled", "a", "whoami", enrollment=path)
        self.refuse_submit(self.c, "not_enrolled", "a", "b", enrollment=path)
        self.assertEqual(self.snapshot(), before)

    def test_invalid_record(self):
        """G8 invalid_record: a blank body changes nothing and keeps no draft."""
        before = self.snapshot()
        self.refuse_submit(self.c, "invalid_record", "a", "b", body="   ")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.c.drafts("a"), [])

    def test_invalid_argument(self):
        """G8 invalid_argument: an ill-formed name for enroll changes nothing, writes no file."""
        before = self.snapshot()
        self.refuse_op(self.c, "invalid_argument", "enroll", "Upper", "--runtime", "scenario")
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.c.enrollment("Upper").exists())
        self.assertFalse(self.c.wrapper("Upper").exists())

    def test_id_conflict(self):
        """G8 id_conflict: other bytes under an admitted id change nothing."""
        rid = new_id()
        self.admit(self.c, "a", "b", body="first", id=rid)
        before = self.snapshot()
        self.refuse_submit(self.c, "id_conflict", "a", "b", body="second", id=rid)
        self.assertEqual(self.snapshot(), before)

    def test_unknown_recipient(self):
        """G8 unknown_recipient: nothing reaches the recipient that does exist."""
        before = self.snapshot()
        self.refuse_submit(self.c, "unknown_recipient", "a", ["b", "nobody"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.c.whoami("b")["worklist"], 0)

    def test_self_addressed(self):
        """G8 self_addressed: a record naming its author changes nothing."""
        before = self.snapshot()
        self.refuse_submit(self.c, "self_addressed", "a", "a")
        self.refuse_submit(self.c, "self_addressed", "a", ["a", "c"])
        self.assertEqual(self.snapshot(), before)

    def test_unknown_cause(self):
        """G8 unknown_cause."""
        before = self.snapshot()
        self.refuse_submit(self.c, "unknown_cause", "a", "b", causes=[new_id()])
        self.assertEqual(self.snapshot(), before)

    def test_exchange_mismatch(self):
        """G8 exchange_mismatch: causes from two exchanges change nothing."""
        first = self.admit(self.c, "a", "b")
        second = self.admit(self.c, "a", "b")
        before = self.snapshot()
        self.refuse_submit(
            self.c, "exchange_mismatch", "b", "a", causes=[first["id"], second["id"]]
        )
        self.assertEqual(self.snapshot(), before)

    def test_nothing_to_answer(self):
        """G8 nothing_to_answer: the request stays open."""
        request = self.admit(self.c, "a", "b", "request")
        before = self.snapshot()
        self.refuse_submit(self.c, "nothing_to_answer", "c", "a", "result", causes=[request["id"]])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.c.receipt("a", request["id"])["answer"], "open")

    def test_nothing_to_correct(self):
        """G8 nothing_to_correct: corrected_by stays empty."""
        note = self.admit(self.c, "a", "b")
        before = self.snapshot()
        self.refuse_submit(
            self.c, "nothing_to_correct", "b", "a", "correction", causes=[note["id"]]
        )
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.c.read_record("b", note["id"])["corrected_by"], [])

    def test_unknown_artifact(self):
        """G8 unknown_artifact: a ref to a digest not stored, and a get of it, change nothing."""
        digest = "ab" * 32
        before = self.snapshot()
        self.refuse_submit(self.c, "unknown_artifact", "a", "b", refs=[digest])
        self.refuse(self.c, "unknown_artifact", "a", "artifact", "get", digest)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.c.work("a", "incoming") / digest).exists())

    def test_unknown_record(self):
        """G8 unknown_record: receipt, read and await of a record that does not exist."""
        before = self.snapshot()
        self.refuse(self.c, "unknown_record", "a", "receipt", new_id())
        self.refuse(self.c, "unknown_record", "a", "read", "b-1")
        self.refuse(
            self.c, "unknown_record", "a", "await", new_id(), "--until", "presented", "--seconds", 1
        )
        self.assertEqual(self.snapshot(), before)

    def test_not_a_recipient(self):
        """G8 not_a_recipient: c cannot receive a record sent to b."""
        record = self.admit(self.c, "a", "b")
        self.present(self.c, "b")
        before = self.snapshot()
        self.refuse(self.c, "not_a_recipient", "c", "receive", record["id"])
        self.assertEqual(self.snapshot(), before)

    def test_not_presented(self):
        """G8 not_presented."""
        record = self.admit(self.c, "a", "b")
        before = self.snapshot()
        self.refuse(self.c, "not_presented", "b", "receive", record["label"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.c.receipt("a", record["id"])["state"], "admitted")

    def test_unknown_draft(self):
        """G8 unknown_draft."""
        before = self.snapshot()
        self.refuse(self.c, "unknown_draft", "a", "resubmit", new_id())
        self.assertEqual(self.snapshot(), before)

    def test_unknown_participant(self):
        """G8 unknown_participant: set-signal and signal for a name never enrolled."""
        before = self.snapshot()
        self.refuse_op(self.c, "unknown_participant", "set-signal", "nobody", "--none")
        self.refuse_op(
            self.c,
            "unknown_participant",
            "set-signal",
            "nobody",
            "--signal-command",
            '["/bin/true"]',
        )
        self.refuse(self.c, "unknown_participant", "a", "signal", "nobody")
        self.assertEqual(self.snapshot(), before)

    def test_name_taken(self):
        """G8 name_taken: enrolling a name again leaves the first enrollment as it was."""
        enrollment = self.c.enrollment("b").read_bytes()
        before = self.snapshot()
        self.refuse_op(self.c, "name_taken", "enroll", "b", "--runtime", "scenario")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.c.enrollment("b").read_bytes(), enrollment)
        self.assertEqual(self.c.whoami("b")["participant"], "b")

    def test_unknown_file(self):
        """G8 unknown_file: artifact put and --body-file of a name not in outgoing."""
        before = self.snapshot()
        self.refuse(self.c, "unknown_file", "a", "artifact", "put", "absent.txt")
        self.refuse_submit(self.c, "unknown_file", "a", "b", body_file="absent.txt")
        self.assertEqual(self.snapshot(), before)

    def test_signal_unsupported(self):
        """G8 signal_unsupported: a participant without a signal command."""
        before = self.snapshot()
        self.refuse(self.c, "signal_unsupported", "a", "signal", "b")
        self.assertEqual(self.snapshot(), before)

    def test_signal_too_soon(self):
        """G8 signal_too_soon: a second signal within the minute changes and runs nothing."""
        lines = self.root / "signals.jsonl"
        self.c.set_signal("b", recording_command(lines))
        self.ok(self.c.sym("a", "signal", "b"))
        before = self.snapshot()
        self.refuse(self.c, "signal_too_soon", "c", "signal", "b")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(lines.read_text(encoding="utf-8").splitlines()), 1)

    def test_commons_exists(self):
        """G8 commons_exists: init on an existing commons keeps its identity and journal."""
        identity = (self.c.dir / "commons.json").read_bytes()
        before = self.snapshot()
        self.refuse_op(self.c, "commons_exists", "init", "--name", "again")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((self.c.dir / "commons.json").read_bytes(), identity)

    def test_refusals_are_counted_beside_the_journal(self):
        """Sections 6.2 and 9: status counts recent refusals by code, outside the journal."""
        before = self.c.status()["refusals"]["last_24h"]
        self.refuse_submit(self.c, "unknown_recipient", "a", "nobody")
        self.refuse_submit(self.c, "unknown_recipient", "b", "nobody")
        self.refuse_submit(self.c, "self_addressed", "a", "a")
        after = self.check_status(self.c.status(), self.c)["refusals"]["last_24h"]
        self.assertEqual(after.get("unknown_recipient", 0) - before.get("unknown_recipient", 0), 2)
        self.assertEqual(after.get("self_addressed", 0) - before.get("self_addressed", 0), 1)


class SuiteCoverage(ScenarioCase):
    def test_suite_provokes_every_refusal_code(self):
        """Section 10: every refusal code of the vocabulary is required by some scenario."""
        text = ""
        for name in sorted(os.listdir(HERE)):
            if name.startswith("test_") and name.endswith(".py"):
                text += (HERE / name).read_text(encoding="utf-8")
        missing = [
            code for code in sorted(REFUSALS) if not re.search(r'["\']' + code + r'["\']', text)
        ]
        self.assertEqual(missing, [], "refusal codes no scenario provokes")
