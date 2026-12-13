"""G2, immutable records: same id and bytes give the original admission; other bytes are refused."""

from __future__ import annotations

from .harness import UUID_RE, ScenarioCase, fingerprint, new_id


class ImmutableRecords(ScenarioCase):
    def test_same_id_and_same_bytes_return_the_original_admission(self):
        """G2, section 6.1: an identical record gives duplicate true and the first admission."""
        c = self.commons("a", "b")
        rid = new_id()
        first = self.ok(c.submit("a", "b", body="the same", id=rid))
        self.check_admission(first, "a")
        self.assertIs(first["duplicate"], False)
        head = c.head()
        again = self.ok(c.submit("a", "b", body="the same", id=rid))
        self.check_admission(again, "a")
        self.assertIs(again["duplicate"], True)
        self.assertEqual(again["record"], first["record"])
        self.assertEqual(again["state"], "admitted")
        self.assertEqual(c.head(), head, "a duplicate admits nothing")
        self.assertEqual(c.status()["records"], 1)
        self.assertEqual(c.whoami("b")["worklist"], 1)

    def test_duplicate_does_not_consume_a_label(self):
        """G2, Appendix A: a duplicate is not an admission, so the next label follows on."""
        c = self.commons("a", "b")
        rid = new_id()
        first = self.admit(c, "a", "b", body="x", id=rid)
        self.ok(c.submit("a", "b", body="x", id=rid))
        nxt = self.admit(c, "a", "b")
        self.assertEqual((first["label"], nxt["label"]), ("a-1", "a-2"))

    def test_same_id_with_another_body_is_refused_id_conflict(self):
        """G2: the same id with other bytes is refused id_conflict and the admitted body stays."""
        c = self.commons("a", "b")
        rid = new_id()
        first = self.admit(c, "a", "b", body="original", id=rid)
        self.refuse_submit(c, "id_conflict", "a", "b", body="altered", id=rid)
        read = c.read_record("a", rid)
        self.assertEqual(read["record"]["body"], "original")
        self.assertEqual(read["receipt"]["record"]["fingerprint"], first["fingerprint"])
        self.assertEqual(c.status()["records"], 1)

    def test_same_id_with_another_kind_is_refused_id_conflict(self):
        """G2: a different kind makes different bytes."""
        c = self.commons("a", "b")
        rid = new_id()
        self.admit(c, "a", "b", "note", body="same body", id=rid)
        self.refuse_submit(c, "id_conflict", "a", "b", "finding", body="same body", id=rid)
        self.assertEqual(c.read_record("a", rid)["record"]["kind"], "note")

    def test_same_id_with_other_recipients_is_refused_id_conflict(self):
        """G2, G1: an admitted record cannot be re-addressed under its id."""
        c = self.commons("a", "b", "c")
        rid = new_id()
        self.admit(c, "a", "b", body="same body", id=rid)
        self.refuse_submit(c, "id_conflict", "a", ["b", "c"], body="same body", id=rid)
        self.assertEqual(c.read_record("a", rid)["record"]["recipients"], ["b"])
        self.assertEqual(c.whoami("c")["worklist"], 0)

    def test_same_id_with_a_cause_added_is_refused_id_conflict(self):
        """G2: a cause changes the causes and the exchange, so it makes other bytes."""
        c = self.commons("a", "b")
        earlier = self.admit(c, "b", "a")
        rid = new_id()
        self.admit(c, "a", "b", body="same body", id=rid)
        self.refuse_submit(
            c, "id_conflict", "a", "b", body="same body", id=rid, causes=[earlier["id"]]
        )
        stored = c.read_record("a", rid)["record"]
        self.assertEqual((stored["causes"], stored["exchange"]), ([], rid))

    def test_same_id_by_another_author_is_refused_id_conflict(self):
        """G2: an id belongs to the one admitted record, whoever submits it again."""
        c = self.commons("a", "b", "c")
        rid = new_id()
        self.admit(c, "a", "b", body="same body", id=rid)
        self.refuse_submit(c, "id_conflict", "c", "b", body="same body", id=rid)
        self.assertEqual(c.read_record("c", rid)["record"]["author"], "a")

    def test_author_chosen_id_is_the_record_id(self):
        """Section 4.1: the id is chosen by the author when the draft is made."""
        c = self.commons("a", "b")
        rid = new_id()
        record = self.admit(c, "a", "b", id=rid)
        self.assertEqual(record["id"], rid)
        self.assertEqual(c.read_record("b", rid)["record"]["id"], rid)

    def test_ids_made_by_the_command_are_distinct_lower_case_uuids(self):
        """Section 4.1: without --id the command makes a lower-case UUID for each draft."""
        c = self.commons("a", "b")
        ids = [self.admit(c, "a", "b")["id"] for _ in range(3)]
        for rid in ids:
            self.assertRegex(rid, UUID_RE)
        self.assertEqual(len(set(ids)), 3)

    def test_fingerprint_is_the_sha256_of_the_canonical_bytes(self):
        """Section 4.2: the fingerprint is SHA-256 over the RFC 8785 form of the nine members."""
        c = self.commons("a", "b", "c")
        opening = self.admit(c, "a", ["b", "c"], "request", body="plain ASCII")
        bodies = [
            'quote " backslash \\ slash / end',
            "line one\nline two\ttabbed\rreturn",
            "control \x01 \x1f \x7f and bell \x07, form feed \x0c, backspace \x08",
            "café € 中文 \U0001f600 mixed widths",
            "<html>&amp; \u2028 \u2029 separators",
        ]
        records = [opening]
        for body in bodies:
            records.append(
                self.admit(c, "b", ["a", "c"], "note", body=body, causes=[opening["id"]])
            )
        for admitted, body in zip(records[1:], bodies, strict=True):
            read = c.read_record("c", admitted["id"])
            self.assertEqual(read["record"]["body"], body)
            self.assertEqual(fingerprint(read["record"]), admitted["fingerprint"])
            self.assertEqual(read["receipt"]["record"]["fingerprint"], admitted["fingerprint"])
        read = c.read_record("c", opening["id"])
        self.assertEqual(fingerprint(read["record"]), opening["fingerprint"])

    def test_fingerprint_covers_refs_and_causes(self):
        """Section 4.2: refs, with their integer sizes, and causes are in the canonical bytes."""
        c = self.commons("a", "b")
        c.put_outgoing("a", "plan.txt", b"a long plan\n" * 50)
        digest = self.ok(c.sym("a", "artifact", "put", "plan.txt"))["artifact"]["sha256"]
        first = self.admit(c, "a", "b")
        record = self.admit(c, "a", "b", causes=[first["id"]], refs=[digest])
        read = c.read_record("b", record["id"])
        self.assertEqual(read["record"]["causes"], [first["id"]])
        self.assertEqual(read["record"]["refs"], [{"sha256": digest, "size": 600}])
        self.assertEqual(fingerprint(read["record"]), record["fingerprint"])

    def test_bytes_never_change_through_presentation_reception_and_answer(self):
        """G2: an admitted record's bytes are the same at every later stage of its life."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b", "request", body="please do it")
        before = c.read_record("a", record["id"])["record"]
        self.present(c, "b")
        self.assertEqual(c.read_record("a", record["id"])["record"], before)
        c.receive("b", record["id"])
        self.assertEqual(c.read_record("a", record["id"])["record"], before)
        self.admit(c, "b", "a", "result", body="done", causes=[record["id"]])
        after = c.read_record("a", record["id"])
        self.assertEqual(after["record"], before)
        self.assertEqual(after["receipt"]["record"]["fingerprint"], record["fingerprint"])
        self.assertEqual(fingerprint(after["record"]), record["fingerprint"])

    def test_duplicate_after_reception_returns_the_admission_and_resets_nothing(self):
        """G2, promise 3: submitting the identical record again later duplicates nothing."""
        c = self.commons("a", "b")
        rid = new_id()
        first = self.admit(c, "a", "b", body="once", id=rid)
        self.take(c, "b", rid)
        head = c.head()
        again = self.ok(c.submit("a", "b", body="once", id=rid))
        self.assertIs(again["duplicate"], True)
        self.assertEqual(again["record"], first)
        self.assertEqual(c.head(), head)
        self.assertEqual(c.receipt("a", rid)["state"], "received")
        self.assertEqual(c.worklist("b")["items"], [])

    def test_refused_conflict_leaves_the_receipt_as_it_was(self):
        """G2, G8: an id_conflict changes nothing that the commons reports about the record."""
        c = self.commons("a", "b")
        rid = new_id()
        self.admit(c, "a", "b", body="original", id=rid)
        self.present(c, "b")
        before = c.receipt("a", rid)
        self.refuse_submit(c, "id_conflict", "a", "b", body="changed", id=rid)
        self.assertEqual(c.receipt("a", rid), before)
