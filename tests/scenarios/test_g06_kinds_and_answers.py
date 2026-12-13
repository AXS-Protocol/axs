"""G6 answers answer: the result and correction rules, open and answered, corrected_by."""

from __future__ import annotations

from .harness import KINDS, ScenarioCase, new_id


class NoteAdvice(ScenarioCase):
    def test_note_lists_only_open_asks_to_its_author_even_on_repeat(self):
        c = self.commons("a", "b", "c")
        first = self.admit(c, "a", ["b", "c"], "request")
        question = self.admit(c, "a", "b", "question", causes=[first["id"]])
        other = self.admit(c, "a", "c", "request", causes=[first["id"]])
        self.admit(c, "a", "b", "request", causes=[first["id"]])
        self.admit(c, "c", "a", "result", causes=[first["id"]])
        causes = [question["label"], other["id"], first["id"]]
        note = self.ok(c.submit("b", "a", body="holding", causes=causes))
        self.assertEqual(note.get("still_owed"), [first["label"], question["label"]])
        self.admit(c, "b", "a", "result", causes=[first["id"]])
        for expected in ([question["label"]], None):
            before = c.head()
            repeated = self.ok(
                c.submit("b", "a", body="holding", causes=causes, id=note["record"]["id"])
            )
            self.assertTrue(repeated["duplicate"])
            self.assertEqual(c.head(), before)
            if expected:
                self.assertEqual(repeated.get("still_owed"), expected)
                self.admit(c, "b", "a", "result", causes=[question["id"]])
            else:
                self.assertNotIn("still_owed", repeated)

    def test_resubmitted_note_does_not_answer_its_cause(self):
        c = self.commons("a", "b")
        ask = self.admit(c, "a", "b", "question")
        rid = new_id()
        self.killed(
            c.submit("b", "a", id=rid, causes=[ask["id"]], fault="die_after_commit", raw=True)
        )
        repeated = self.ok(c.sym("b", "resubmit", rid))
        self.assertTrue(repeated["duplicate"])
        self.assertEqual(repeated.get("still_owed"), [ask["label"]])

    def test_result_on_a_note_suggests_a_note(self):
        c = self.commons("a", "b")
        note = self.admit(c, "a", "b")
        refused = self.refuse_submit(
            c, "nothing_to_answer", "b", "a", "result", causes=[note["id"]]
        )
        detail = refused.obj["refusal"]["detail"].lower()
        self.assertIn("note", detail)
        self.assertIn("reply", detail)
        self.assertNotIn("still_owed", self.ok(c.submit("b", "a", causes=[note["id"]])))


class Releases(ScenarioCase):
    def test_only_named_recipients_are_released_and_can_still_answer(self):
        c = self.commons("a", "b", "c", "d")
        ask = self.admit(c, "a", ["b", "c", "d"], "request")
        causes = [ask["label"]]
        self.admit(c, "a", "b", "correction", causes=causes)
        self.assertEqual(c.whoami("b")["owed_by_me"], 1)
        release = self.admit(c, "a", ["b", "c"], "release", "Only d needs to reply.", causes=causes)
        receipt = c.receipt("a", ask["id"])
        self.check_receipt(receipt)
        self.assertEqual(receipt["answer"], "open")
        self.assertEqual(c.pending("a")["owed_to_me"][0]["waiting_on"], ["d"])
        for name in ("b", "c"):
            self.assertEqual(receipt["recipients"][name]["released_by"], [release["label"]])
            self.assertEqual(c.whoami(name)["owed_by_me"], 0)
            self.assertEqual(c.pending(name)["owed_by_me"], [])
            self.assertEqual(c.status()["participants"][name]["owed"], 0)
            self.assertNotIn("still_owed", self.ok(c.submit(name, "a", causes=causes)))
        self.assertEqual(c.whoami("d")["owed_by_me"], 1)
        self.assertEqual(self.ok(c.submit("d", "a", causes=causes))["still_owed"], causes)
        self.refuse_submit(c, "nothing_to_answer", "b", "a", "result", causes=[release["id"]])
        wait = ("await", ask["id"], "--until", "answered", "--seconds", "0")
        self.not_yet(c.sym("a", *wait))
        late = self.admit(c, "b", "a", "result", causes=causes)
        self.admit(c, "d", "a", "result", causes=causes)
        closed = self.ok(c.sym("a", *wait))["receipt"]
        self.check_receipt(closed)
        self.assertEqual(closed["answer"], "answered")
        self.assertEqual(closed["recipients"]["b"]["answered_by"], [late["label"]])
        self.assertEqual(closed["recipients"]["b"]["released_by"], [release["label"]])
        self.assertEqual(closed["recipients"]["c"]["answer"], "released")
        self.assertEqual(c.whoami("a")["owed_to_me"], 0)

    def test_all_released_duplicate_and_crash(self):
        c = self.commons("a", "b")
        ask = self.admit(c, "a", "b", "question")
        rid = new_id()
        args = ("a", "b", "release", "Resolved.")
        options = {"causes": [ask["id"]], "id": rid}
        self.killed(c.submit(*args, **options, fault="die_before_commit", raw=True))
        self.assertEqual(c.receipt("a", ask["id"])["answer"], "open")
        first = self.ok(c.sym("a", "resubmit", rid))["record"]
        self.assertTrue(self.ok(c.submit(*args, **options))["duplicate"])
        again = self.admit(c, *args, causes=[ask["label"]])
        reply = self.ok(c.sym("a", "await", ask["id"], "--until", "answered", "--seconds", "0"))
        self.assertTrue(reply["satisfied"])
        self.assertEqual(reply["receipt"]["answer"], "released")
        self.assertEqual(
            reply["receipt"]["recipients"]["b"]["released_by"], [first["label"], again["label"]]
        )
        self.assertEqual(c.pending("a")["owed_to_me"], [])
        self.assertEqual(c.receipt("a", rid)["state"], "admitted")

    def test_only_authors_own_asks_and_their_recipients(self):
        c = self.commons("a", "b", "c", "d")
        one = self.admit(c, "a", "b", "request")
        two = self.admit(c, "a", "c", "question", causes=[one["id"]])
        other = self.admit(c, "d", "b", "request", causes=[one["id"]])
        for sender, targets, causes in (
            ("a", "b", []),
            ("a", "b", [other["id"]]),
            ("c", "b", [one["id"]]),
            ("a", ["b", "d"], [one["id"], two["id"]]),
        ):
            self.refuse_submit(c, "nothing_to_release", sender, targets, "release", causes=causes)
        self.admit(c, "a", ["b", "c"], "release", causes=[one["id"], two["id"], other["id"]])
        self.assertEqual(c.pending("a")["owed_to_me"], [])
        self.assertEqual([r["id"] for r in c.pending("b")["owed_by_me"]], [other["id"]])
        self.assertEqual(c.receipt("d", other["id"])["recipients"]["b"]["released_by"], [])


class ResultRule(ScenarioCase):
    def test_result_citing_a_request_addressed_to_its_author_is_admitted(self):
        """G6, section 4.3: a result may cite a request that has its author among the recipients."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "request")
        result = self.admit(c, "b", "a", "result", causes=[request["id"]])
        self.assertEqual(c.read_record("a", result["id"])["record"]["kind"], "result")

    def test_result_citing_a_question_addressed_to_its_author_is_admitted(self):
        """G6, section 4.3: a result may cite a question that has its author as a recipient."""
        c = self.commons("a", "b", "c")
        question = self.admit(c, "a", ["b", "c"], "question")
        self.admit(c, "c", "a", "result", causes=[question["id"]])

    def test_result_without_causes_is_refused_nothing_to_answer(self):
        """G6: a result with no cause answers nothing."""
        c = self.commons("a", "b")
        self.refuse_submit(c, "nothing_to_answer", "b", "a", "result")

    def test_result_citing_only_records_that_ask_nothing_is_refused(self):
        """G6: a result citing a note, a finding or a result is refused nothing_to_answer."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "request")
        result = self.admit(c, "b", "a", "result", causes=[request["id"]])
        note = self.admit(c, "a", "b", "note")
        finding = self.admit(c, "a", "b", "finding")
        for cause in (note, finding):
            with self.subTest(kind=cause["label"]):
                self.refuse_submit(c, "nothing_to_answer", "b", "a", "result", causes=[cause["id"]])
        self.refuse_submit(c, "nothing_to_answer", "a", "b", "result", causes=[result["id"]])

    def test_result_citing_a_request_not_addressed_to_its_author_is_refused(self):
        """G6: a participant that was not asked cannot answer: nothing_to_answer."""
        c = self.commons("a", "b", "c")
        request = self.admit(c, "a", "b", "request")
        self.refuse_submit(c, "nothing_to_answer", "c", "a", "result", causes=[request["id"]])

    def test_requester_cannot_answer_its_own_request(self):
        """G6: a request's author is not its recipient, so its own result answers nothing."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "question")
        self.refuse_submit(c, "nothing_to_answer", "a", "b", "result", causes=[request["id"]])

    def test_result_needs_only_one_cause_that_asks_its_author(self):
        """Section 4.3: "at least one cause" is a request or question to the author."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "request")
        note = self.admit(c, "a", "b", "note", causes=[request["id"]])
        self.admit(c, "b", "a", "result", causes=[note["id"], request["id"]])

    def test_result_may_be_addressed_to_anyone(self):
        """Section 4.3: no direction rules beyond the two; a result may go to a third party."""
        c = self.commons("a", "b", "c")
        request = self.admit(c, "a", "b", "request")
        result = self.admit(c, "b", "c", "result", causes=[request["id"]])
        receipt = c.receipt("a", request["id"])
        self.assertEqual(receipt["recipients"]["b"]["answered_by"], [result["label"]])

    def test_kinds_without_a_rule_need_no_cause(self):
        """Section 4.3: request, question, finding and note have no rule at admission."""
        c = self.commons("a", "b")
        for kind in ("request", "question", "finding", "note"):
            with self.subTest(kind=kind):
                record = self.admit(c, "a", "b", kind)
                self.assertEqual(c.read_record("b", record["id"])["record"]["kind"], kind)
        self.assertEqual(
            set(KINDS),
            {"request", "question", "result", "finding", "correction", "release", "note"},
        )


class CorrectionRule(ScenarioCase):
    def test_correction_citing_its_authors_record_is_admitted(self):
        """G6, section 4.3: a correction may cite an earlier record by the same author."""
        c = self.commons("a", "b")
        note = self.admit(c, "a", "b", "note")
        self.admit(c, "a", "b", "correction", causes=[note["id"]])

    def test_correction_without_causes_is_refused_nothing_to_correct(self):
        """G6: a correction with no cause corrects nothing."""
        c = self.commons("a", "b")
        self.refuse_submit(c, "nothing_to_correct", "a", "b", "correction")

    def test_correction_citing_only_another_authors_record_is_refused(self):
        """G6: a correction must follow from a record by its own author."""
        c = self.commons("a", "b")
        note = self.admit(c, "a", "b", "note")
        self.refuse_submit(c, "nothing_to_correct", "b", "a", "correction", causes=[note["id"]])

    def test_correction_needs_only_one_cause_by_its_author(self):
        """Section 4.3: "at least one cause" is a record by the same author."""
        c = self.commons("a", "b")
        theirs = self.admit(c, "a", "b", "note")
        mine = self.admit(c, "b", "a", "note", causes=[theirs["id"]])
        self.admit(c, "b", "a", "correction", causes=[theirs["id"], mine["id"]])


class OpenAndAnswered(ScenarioCase):
    def test_request_to_three_answered_by_one_then_by_all(self):
        """Section 4.3: open per recipient until its result; receipt, pending, whoami, status."""
        c = self.commons("a", "b", "c", "d")
        request = self.admit(c, "a", ["b", "c", "d"], "request")
        rid = request["id"]

        receipt = c.receipt("a", rid)
        self.check_receipt(receipt)
        self.assertEqual(
            {n: e["answered_by"] for n, e in receipt["recipients"].items()},
            {"b": [], "c": [], "d": []},
        )
        self.assertEqual(receipt["answer"], "open")
        self.assertEqual(c.whoami("a")["owed_to_me"], 1)
        for name in ("b", "c", "d"):
            self.assertEqual(c.whoami(name)["owed_by_me"], 1, name)
        pending = self.check_pending(c.pending("a"))
        self.assertEqual(
            [(e["id"], sorted(e["waiting_on"])) for e in pending["owed_to_me"]],
            [(rid, ["b", "c", "d"])],
        )
        self.assertEqual(pending["owed_by_me"], [])
        owed_b = self.check_pending(c.pending("b"))["owed_by_me"]
        self.assertEqual(
            [(e["id"], e["label"], e["kind"], e["author"]) for e in owed_b],
            [(rid, request["label"], "request", "a")],
        )
        self.assertEqual(
            {n: s["owed"] for n, s in c.status()["participants"].items()},
            {"a": 0, "b": 1, "c": 1, "d": 1},
        )

        by_b = self.admit(c, "b", "a", "result", causes=[rid])
        receipt = c.receipt("a", rid)
        self.check_receipt(receipt)
        self.assertEqual(receipt["recipients"]["b"]["answered_by"], [by_b["label"]])
        self.assertEqual(receipt["recipients"]["c"]["answered_by"], [])
        self.assertEqual(receipt["answer"], "open")
        self.assertEqual(c.whoami("b")["owed_by_me"], 0)
        self.assertEqual(self.check_pending(c.pending("b"))["owed_by_me"], [])
        self.assertEqual(
            [sorted(e["waiting_on"]) for e in c.pending("a")["owed_to_me"]], [["c", "d"]]
        )
        self.assertEqual(c.whoami("a")["owed_to_me"], 1)

        by_c = self.admit(c, "c", "a", "result", causes=[rid])
        by_d = self.admit(c, "d", ["a", "b"], "result", causes=[rid])
        receipt = c.receipt("a", rid)
        self.check_receipt(receipt)
        self.assertEqual(
            {n: e["answered_by"] for n, e in receipt["recipients"].items()},
            {"b": [by_b["label"]], "c": [by_c["label"]], "d": [by_d["label"]]},
        )
        self.assertEqual(receipt["answer"], "answered")
        self.assertEqual(c.whoami("a")["owed_to_me"], 0)
        self.assertEqual(self.check_pending(c.pending("a"))["owed_to_me"], [])
        self.assertEqual(
            {n: s["owed"] for n, s in c.status()["participants"].items()},
            {"a": 0, "b": 0, "c": 0, "d": 0},
        )
        reply = self.ok(c.sym("a", "await", rid, "--until", "answered", "--seconds", 1))
        self.check_await(reply, True)

    def test_reception_does_not_answer(self):
        """Section 1: received is not answered; a received question stays owed."""
        c = self.commons("a", "b")
        question = self.admit(c, "a", "b", "question")
        self.take(c, "b", question["id"])
        receipt = c.receipt("a", question["id"])
        self.assertEqual(receipt["state"], "received")
        self.assertEqual(receipt["answer"], "open")
        self.assertEqual(c.whoami("b")["owed_by_me"], 1)
        self.assertEqual(c.whoami("a")["owed_to_me"], 1)

    def test_answer_does_not_need_presentation_or_reception(self):
        """Section 4.3: a request is answered by an admitted result, whatever its delivery state."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "request")
        self.admit(c, "b", "a", "result", causes=[request["id"]])
        receipt = c.receipt("a", request["id"])
        self.assertEqual(receipt["state"], "admitted")
        self.assertEqual(receipt["answer"], "answered")

    def test_second_result_by_the_same_recipient_is_listed_in_admission_order(self):
        """Section 4.3: further results by the same recipient are listed in answered_by."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "request")
        first = self.admit(c, "b", "a", "result", causes=[request["id"]])
        second = self.admit(c, "b", "a", "result", causes=[request["id"]])
        receipt = c.receipt("b", request["id"])
        self.assertEqual(
            receipt["recipients"]["b"]["answered_by"], [first["label"], second["label"]]
        )
        self.assertEqual(receipt["answer"], "answered")

    def test_one_result_may_answer_two_requests(self):
        """Section 4.3: one result answers each request or question it cites that asked it."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "request")
        question = self.admit(c, "a", "b", "question", causes=[request["id"]])
        result = self.admit(c, "b", "a", "result", causes=[request["id"], question["id"]])
        for asked in (request, question):
            receipt = c.receipt("a", asked["id"])
            self.assertEqual(receipt["recipients"]["b"]["answered_by"], [result["label"]])
            self.assertEqual(receipt["answer"], "answered")
        self.assertEqual(c.whoami("b")["owed_by_me"], 0)

    def test_records_that_ask_nothing_are_never_owed(self):
        """Section 6.1 whoami: only requests and questions are owed."""
        c = self.commons("a", "b")
        for kind in ("note", "finding"):
            self.admit(c, "a", "b", kind)
        self.assertEqual(c.whoami("b")["owed_by_me"], 0)
        self.assertEqual(c.whoami("a")["owed_to_me"], 0)
        pending = self.check_pending(c.pending("b"))
        self.assertEqual((pending["owed_by_me"], pending["owed_to_me"]), ([], []))

    def test_receipts_of_records_that_ask_nothing_have_no_answer_members(self):
        """Section 6.1 receipt: answered_by and answer are only for requests and questions."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "request")
        result = self.admit(c, "b", "a", "result", causes=[request["id"]])
        note = self.admit(c, "a", "b", "note")
        finding = self.admit(c, "a", "b", "finding")
        correction = self.admit(c, "a", "b", "correction", causes=[note["id"]])
        for record in (result, note, finding, correction):
            with self.subTest(label=record["label"]):
                receipt = c.receipt("a", record["id"])
                self.check_receipt(receipt)
                self.assertNotIn("answer", receipt)
                for entry in receipt["recipients"].values():
                    self.assertNotIn("answered_by", entry)
        self.assertIn("answer", c.receipt("a", request["id"]))


class CorrectedBy(ScenarioCase):
    def corrected_by_everywhere(self, c, reader, record):
        """corrected_by of one record in worklist, read, read --exchange and read --since."""
        found = {}
        for item in self.check_worklist(c.worklist(reader, 64), reader):
            if item["record"]["id"] == record["id"]:
                found["worklist"] = item["corrected_by"]
        found["read"] = self.check_read_record(c.read_record(reader, record["id"]))["corrected_by"]
        for item in self.check_read_page(c.read_exchange(reader, record["label"])):
            if item["record"]["id"] == record["id"]:
                found["exchange"] = item["corrected_by"]
        for item in self.check_read_page(c.read_since(reader, 0, every=True), 0):
            if item["record"]["id"] == record["id"]:
                found["since"] = item["corrected_by"]
        return found

    def test_corrections_by_the_author_are_listed_in_admission_order(self):
        """Section 6.1: corrected_by lists the author's corrections of the record, in order."""
        c = self.commons("a", "b", "c")
        note = self.admit(c, "a", "b", "note", body="the build is green")
        first = self.admit(c, "a", "b", "correction", body="it was red", causes=[note["id"]])
        found = self.corrected_by_everywhere(c, "b", note)
        self.assertEqual(
            found, {k: [first["label"]] for k in ("worklist", "read", "exchange", "since")}
        )
        # A later correction, sent to someone else, still marks the record for every reader.
        second = self.admit(c, "a", "c", "correction", body="green again", causes=[note["id"]])
        found = self.corrected_by_everywhere(c, "b", note)
        self.assertEqual(
            found,
            {
                k: [first["label"], second["label"]]
                for k in ("worklist", "read", "exchange", "since")
            },
        )
        self.assertEqual(c.read_record("c", first["id"])["corrected_by"], [])

    def test_corrected_by_is_empty_for_an_uncorrected_record(self):
        """Section 6.1: corrected_by is present and empty for most records."""
        c = self.commons("a", "b")
        note = self.admit(c, "a", "b")
        found = self.corrected_by_everywhere(c, "b", note)
        self.assertEqual(found, {k: [] for k in ("worklist", "read", "exchange", "since")})

    def test_other_authors_corrections_and_other_kinds_are_not_listed(self):
        """Section 6.1: only corrections by the record's own author count."""
        c = self.commons("a", "b")
        note = self.admit(c, "a", "b", "note")
        self.admit(c, "a", "b", "note", causes=[note["id"]])
        mine = self.admit(c, "b", "a", "note", causes=[note["id"]])
        by_b = self.admit(c, "b", "a", "correction", causes=[note["id"], mine["id"]])
        self.assertEqual(c.read_record("b", note["id"])["corrected_by"], [])
        self.assertEqual(c.read_record("a", mine["id"])["corrected_by"], [by_b["label"]])

    def test_correction_admitted_after_presentation_shows_on_the_next_worklist_read(self):
        """Section 6.1: a reader that sees a label in corrected_by reads that correction first."""
        c = self.commons("a", "b")
        note = self.admit(c, "a", "b", "request", body="deploy now")
        items = self.check_worklist(c.worklist("b"), "b")
        self.assertEqual(items[0]["corrected_by"], [])
        correction = self.admit(
            c, "a", "b", "correction", body="do not deploy", causes=[note["id"]]
        )
        items = self.check_worklist(c.worklist("b"), "b")
        self.assertEqual([i["record"]["id"] for i in items], [note["id"], correction["id"]])
        self.assertEqual(items[0]["corrected_by"], [correction["label"]])
        self.assertEqual(items[1]["corrected_by"], [])
