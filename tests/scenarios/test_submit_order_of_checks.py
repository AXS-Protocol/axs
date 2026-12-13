"""Section 6.1 submit, order of checks: with several defects, the earliest check wins."""

from __future__ import annotations

import os

from .harness import BODY_MAX, ScenarioCase, new_id

TOO_LONG = "x" * (BODY_MAX + 1)
UNKNOWN_DIGEST = "0" * 63 + "1"


class OrderOfChecks(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.c = self.commons("a", "b", "c")

    def altered_enrollment(self):
        content = self.c.enrollment_content("a")
        content["key"] = ("f" if content["key"][0] != "f" else "e") + content["key"][1:]
        path = self.c.plant_enrollment("altered-a.json", content)
        self.before_audit(lambda: path.unlink(missing_ok=True))
        return path

    def file_defects(self):
        outgoing = self.c.work("a", "outgoing")
        self.assertFalse((outgoing / "../absent.txt").exists())
        self.assertFalse((outgoing / "absent.txt").exists())
        (outgoing / "directory.txt").mkdir()
        target = self.c.put_outgoing("a", "target.txt", b"valid body")
        link = outgoing / "link.txt"
        link.symlink_to(target)
        self.before_audit(link.unlink)
        return (
            ("../absent.txt", "invalid_argument"),
            ("absent.txt", "unknown_file"),
            ("directory.txt", "unknown_file"),
            ("link.txt", "unknown_file"),
        )

    def invalid_bodies(self):
        bodies = {
            "empty.txt": b"",
            "blank.txt": b" \n",
            "oversized.txt": b"x" * (BODY_MAX + 1),
            "non-utf8.txt": b"\xff",
        }
        for name, body in bodies.items():
            self.c.put_outgoing("a", name, body)
        return bodies

    def form_defects(self):
        return (
            {"id": "not-a-uuid"},
            {"kind": "outside"},
            {"to": [f"x{n:02d}" for n in range(17)]},
            {"refs": ["not-a-digest"]},
        )

    def test_enrollment_before_body_file_defects(self):
        """Section 6.1: not_enrolled precedes every body-file refusal."""
        path = self.altered_enrollment()
        for name, _ in self.file_defects():
            with self.subTest(file=name):
                self.refuse_submit(
                    self.c, "not_enrolled", "a", "b", body_file=name, enrollment=path
                )

    def test_enrollment_before_invalid_file_bodies(self):
        """Section 6.1: not_enrolled precedes invalid_record for a file body."""
        path = self.altered_enrollment()
        for name in self.invalid_bodies():
            with self.subTest(file=name):
                self.refuse_submit(
                    self.c, "not_enrolled", "a", "b", body_file=name, enrollment=path
                )

    def test_body_file_defects_before_record_form(self):
        """Section 6.1: body-file name and file checks precede record form."""
        for name, code in self.file_defects():
            for defect in self.form_defects():
                with self.subTest(file=name, defect=defect):
                    self.refuse_submit(self.c, code, "a", body_file=name, **({"to": "b"} | defect))

    def test_invalid_file_bodies_with_other_form_defects(self):
        """Section 6.1: file bodies and other form defects give invalid_record."""
        for name in self.invalid_bodies():
            for defect in ({}, *self.form_defects()):
                with self.subTest(file=name, defect=defect):
                    self.refuse_submit(
                        self.c,
                        "invalid_record",
                        "a",
                        body_file=name,
                        **({"to": "b"} | defect),
                    )

    def test_body_file_that_cannot_be_opened_fails_file_error(self):
        """Section 6.1: an unreadable body file fails file_error."""
        if os.geteuid() == 0:
            self.skipTest("file modes do not stop the superuser from reading")
        path = self.c.put_outgoing("a", "unreadable.txt", b"valid body")
        self.before_audit(lambda: path.chmod(0o600))
        path.chmod(0)
        self.failure(self.c.submit("a", "b", body_file=path.name), "file_error")

    def test_enrollment_before_form(self):
        """Order: not_enrolled before invalid_record."""
        path = self.altered_enrollment()
        self.refuse_submit(self.c, "not_enrolled", "a", "b", body=TOO_LONG, enrollment=path)

    def test_enrollment_before_recipients_causes_and_kind(self):
        """Order: not_enrolled before unknown_recipient, unknown_cause and nothing_to_answer."""
        path = self.altered_enrollment()
        self.refuse_submit(
            self.c, "not_enrolled", "a", "nobody", "result", causes=[new_id()], enrollment=path
        )

    def test_form_before_an_existing_id(self):
        """Order: invalid_record before id_conflict."""
        rid = new_id()
        self.admit(self.c, "a", "b", id=rid)
        self.refuse_submit(self.c, "invalid_record", "a", "b", body=TOO_LONG, id=rid)

    def test_form_before_recipients(self):
        """Order: invalid_record (17 recipients) before unknown_recipient (none enrolled)."""
        names = [f"x{n:02d}" for n in range(1, 18)]
        self.refuse_submit(self.c, "invalid_record", "a", names)

    def test_existing_id_before_recipients_and_causes(self):
        """Order: id_conflict before unknown_recipient and unknown_cause."""
        rid = new_id()
        self.admit(self.c, "a", "b", id=rid)
        self.refuse_submit(self.c, "id_conflict", "a", "nobody", causes=[new_id()], id=rid)

    def test_existing_id_before_the_kind_rule(self):
        """Order: id_conflict before nothing_to_correct."""
        rid = new_id()
        self.admit(self.c, "a", "b", id=rid)
        self.refuse_submit(self.c, "id_conflict", "a", "b", "correction", id=rid)

    def test_unknown_recipient_before_causes(self):
        """Order: unknown_recipient before unknown_cause."""
        self.refuse_submit(self.c, "unknown_recipient", "a", ["b", "nobody"], causes=[new_id()])

    def test_self_addressed_before_causes(self):
        """Order: self_addressed before unknown_cause."""
        self.refuse_submit(self.c, "self_addressed", "a", ["a", "b"], causes=[new_id()])

    def test_unknown_recipient_before_self_addressed(self):
        """Order: unknown_recipient, then self_addressed."""
        self.refuse_submit(self.c, "unknown_recipient", "a", ["a", "nobody"])
        self.refuse_submit(self.c, "unknown_recipient", "a", ["a", "b", "nobody"])

    def test_unknown_cause_before_exchange_mismatch(self):
        """Order: unknown_cause, then exchange_mismatch."""
        first = self.admit(self.c, "a", "b")
        second = self.admit(self.c, "a", "b")
        self.refuse_submit(
            self.c, "unknown_cause", "b", "a", causes=[first["id"], second["id"], new_id()]
        )
        self.refuse_submit(
            self.c, "unknown_cause", "b", "a", causes=["a-99", first["id"], second["id"]]
        )

    def test_causes_before_the_kind_rule(self):
        """Order: unknown_cause and exchange_mismatch before nothing_to_answer."""
        first = self.admit(self.c, "a", "b", "note")
        second = self.admit(self.c, "a", "b", "note")
        self.refuse_submit(self.c, "unknown_cause", "b", "a", "result", causes=[new_id()])
        self.refuse_submit(
            self.c, "exchange_mismatch", "b", "a", "result", causes=[first["id"], second["id"]]
        )

    def test_kind_rule_before_refs(self):
        """Order: nothing_to_answer and nothing_to_correct before unknown_artifact."""
        note = self.admit(self.c, "a", "b", "note")
        self.refuse_submit(
            self.c,
            "nothing_to_answer",
            "b",
            "a",
            "result",
            causes=[note["id"]],
            refs=[UNKNOWN_DIGEST],
        )
        self.refuse_submit(
            self.c,
            "nothing_to_correct",
            "b",
            "a",
            "correction",
            causes=[note["id"]],
            refs=[UNKNOWN_DIGEST],
        )

    def test_three_defects_form_wins(self):
        """Order with three defects: invalid_record before unknown_recipient and unknown_cause."""
        self.refuse_submit(
            self.c, "invalid_record", "a", "nobody", body=TOO_LONG, causes=[new_id()]
        )

    def test_three_defects_recipients_win(self):
        """Order, three defects: unknown_recipient before nothing_to_answer, unknown_artifact."""
        self.refuse_submit(
            self.c, "unknown_recipient", "a", "nobody", "result", refs=[UNKNOWN_DIGEST]
        )

    def test_three_defects_existing_id_wins(self):
        """Order with three defects: id_conflict before self_addressed and unknown_artifact."""
        rid = new_id()
        self.admit(self.c, "a", "b", id=rid)
        self.refuse_submit(self.c, "id_conflict", "a", ["a", "b"], refs=[UNKNOWN_DIGEST], id=rid)

    def test_three_defects_causes_win(self):
        """Order, three defects: exchange_mismatch before nothing_to_correct, unknown_artifact."""
        first = self.admit(self.c, "b", "a")
        second = self.admit(self.c, "b", "a")
        self.refuse_submit(
            self.c,
            "exchange_mismatch",
            "a",
            "b",
            "correction",
            causes=[first["id"], second["id"]],
            refs=[UNKNOWN_DIGEST],
        )

    def test_nothing_was_admitted_by_any_refused_submission(self):
        """G8: after all those refusals, the records are only the ones admitted on purpose."""
        self.refuse_submit(
            self.c, "invalid_record", "a", "nobody", body=TOO_LONG, causes=[new_id()]
        )
        self.refuse_submit(
            self.c, "unknown_recipient", "a", "nobody", "result", refs=[UNKNOWN_DIGEST]
        )
        status = self.c.status()
        self.assertEqual(status["records"], 0)
        self.assertEqual(self.c.drafts("a"), [])
