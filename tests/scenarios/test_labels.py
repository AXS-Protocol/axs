"""Labels (section 2, Appendix A): <name>-<N>, gapless from 1, accepted for RECORD."""

from __future__ import annotations

from .harness import ScenarioCase, new_id


class Labels(ScenarioCase):
    def test_labels_count_each_authors_admissions_from_one(self):
        """Appendix A: N counts the author's admitted records from 1, independently per author."""
        c = self.commons("a", "b")
        labels = [
            self.admit(c, author, "a" if author == "b" else "b")["label"]
            for author in ("a", "b", "a", "a", "b")
        ]
        self.assertEqual(labels, ["a-1", "b-1", "a-2", "a-3", "b-2"])

    def test_refusals_duplicates_and_killed_attempts_use_no_label(self):
        """Appendix A: only admissions count, so labels stay gapless."""
        c = self.commons("a", "b")
        rid = new_id()
        self.assertEqual(self.admit(c, "a", "b", body="one", id=rid)["label"], "a-1")
        self.refuse_submit(c, "unknown_recipient", "a", "nobody")
        self.refuse_submit(c, "invalid_record", "a", "b", body=" ")
        self.ok(c.submit("a", "b", body="one", id=rid))
        self.killed(c.submit("a", "b", fault="die_before_commit", raw=True))
        self.assertEqual(self.admit(c, "a", "b")["label"], "a-2")
        killed_id = new_id()
        self.killed(c.submit("a", "b", id=killed_id, fault="die_after_commit", raw=True))
        self.assertEqual(c.receipt("a", killed_id)["record"]["label"], "a-3")
        self.assertEqual(self.admit(c, "a", "b")["label"], "a-4")

    def test_label_is_accepted_wherever_a_record_is(self):
        """Section 2: receipt, read, read --exchange, await, receive and --cause take a label."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "request")
        label = request["label"]
        self.assertEqual(c.receipt("b", label)["record"]["id"], request["id"])
        self.assertEqual(c.read_record("b", label)["record"]["id"], request["id"])
        page = self.check_read_page(c.read_exchange("b", label))
        self.assertEqual([i["record"]["id"] for i in page], [request["id"]])
        self.not_yet(c.sym("a", "await", label, "--until", "presented", "--seconds", 1))
        self.present(c, "b")
        self.ok(c.sym("a", "await", label, "--until", "presented", "--seconds", 1))
        self.assertEqual([r["id"] for r in c.receive("b", label)], [request["id"]])
        result = self.admit(c, "b", "a", "result", causes=[label])
        self.assertEqual(c.read_record("a", result["id"])["record"]["causes"], [request["id"]])

    def test_names_with_hyphens_and_digits_resolve_to_the_right_author(self):
        """Appendix A: code-review-2 and code-review-2-1 resolve to the right authors."""
        c = self.commons("code-review", "code-review-2", "b")
        first = self.admit(c, "code-review", "b", body="first by code-review")
        by_other = self.admit(c, "code-review-2", "b", body="first by code-review-2")
        second = self.admit(c, "code-review", "b", body="second by code-review")
        self.assertEqual(
            (first["label"], by_other["label"], second["label"]),
            ("code-review-1", "code-review-2-1", "code-review-2"),
        )
        self.assertEqual(
            c.read_record("b", "code-review-2")["record"]["body"], "second by code-review"
        )
        self.assertEqual(
            c.read_record("b", "code-review-2-1")["record"]["body"], "first by code-review-2"
        )
        self.assertEqual(c.receipt("b", "code-review-1")["record"]["author"], "code-review")
        self.refuse(c, "unknown_record", "b", "receipt", "code-review-2-2")

    def test_name_ending_in_a_hyphen_has_labels_too(self):
        """Section 3.3: q- is a valid name; its first label is q--1."""
        c = self.commons("q-", "b")
        record = self.admit(c, "q-", "b")
        self.assertEqual(record["label"], "q--1")
        self.assertEqual(c.read_record("b", "q--1")["record"]["author"], "q-")

    def test_unknown_labels_and_ids_are_refused_unknown_record(self):
        """Appendix A: a lower-case UUID is an id, anything else a label; none names a record."""
        c = self.commons("a", "b")
        known = self.admit(c, "a", "b")
        upper = known["id"].upper()
        for record in ("a-2", "a-0", "b-1", "nobody-1", "a", new_id(), upper):
            with self.subTest(record=record):
                self.refuse(c, "unknown_record", "b", "receipt", record)

    def test_label_of_a_drafted_record_does_not_exist(self):
        """Section 5: a drafted record has no label until it is admitted."""
        c = self.commons("a", "b")
        rid = new_id()
        self.killed(c.submit("a", "b", id=rid, fault="die_before_commit", raw=True))
        self.refuse(c, "unknown_record", "b", "receipt", "a-1")
        self.refuse(c, "unknown_record", "b", "receipt", rid)

    def test_label_shown_everywhere_is_the_same(self):
        """Section 6: the label in submit, worklist, receive, receipt and read agree."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        item = self.present(c, "b")[0]
        received = c.receive("b", record["id"])[0]
        receipt = c.receipt("b", record["id"])
        read = c.read_record("b", record["id"])
        self.assertEqual(
            {
                record["label"],
                item["label"],
                received["label"],
                receipt["record"]["label"],
                read["label"],
            },
            {"a-1"},
        )
