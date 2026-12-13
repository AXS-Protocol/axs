"""G7 presentation needs admission, reception needs presentation, per recipient."""

from __future__ import annotations

from .harness import WORKLIST_DEFAULT, WORKLIST_MAX, ScenarioCase, Window, new_id


class OneRecipient(ScenarioCase):
    def test_record_goes_admitted_presented_received(self):
        """Section 5: admitted, presented by a worklist reply, received; one event per step."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        receipt = c.receipt("a", record["id"])
        self.check_receipt(receipt)
        entry = receipt["recipients"]["b"]
        self.assertEqual(
            (entry["state"], entry["presented"], entry["received"]), ("admitted", None, None)
        )
        self.assertNotIn("answered_by", entry, "section 6.1: only for a request or a question")
        self.assertEqual(set(receipt["recipients"]), {"b"})
        self.assertEqual(receipt["state"], "admitted")

        with Window() as w:
            items = self.advanced(c, 1, lambda: self.check_worklist(c.worklist("b"), "b"))
        self.assertTrue(w.holds(items[0]["presented_at_ms"]))
        receipt = c.receipt("a", record["id"])
        self.check_receipt(receipt)
        self.assertEqual(receipt["recipients"]["b"]["state"], "presented")
        self.assertEqual(
            receipt["recipients"]["b"]["presented"],
            {"position": c.head()[0], "at_ms": items[0]["presented_at_ms"]},
        )
        self.assertEqual(receipt["state"], "presented")

        received = self.advanced(
            c, 1, lambda: self.check_received(self.ok(c.sym("b", "receive", record["id"])))
        )
        self.assertEqual(
            received, [{"id": record["id"], "label": record["label"], "duplicate": False}]
        )
        receipt = c.receipt("a", record["id"])
        self.check_receipt(receipt)
        self.assertEqual(receipt["recipients"]["b"]["state"], "received")
        self.assertEqual(receipt["recipients"]["b"]["received"]["position"], c.head()[0])
        self.assertEqual(receipt["state"], "received")
        self.assertEqual(receipt["observed_position"], c.head()[0])

    def test_receive_before_any_worklist_read_is_refused_not_presented(self):
        """G7: reception needs presentation."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        self.refuse(c, "not_presented", "b", "receive", record["id"])
        self.assertEqual(c.receipt("a", record["id"])["state"], "admitted")

    def test_receive_by_label(self):
        """Section 6.1: RECORD may be a label."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        received = self.take(c, "b", record["label"])
        self.assertEqual(
            [(r["id"], r["label"]) for r in received], [(record["id"], record["label"])]
        )

    def test_receiving_again_succeeds_with_duplicate(self):
        """Section 6.1 receive: receiving again succeeds, marked duplicate, appending nothing."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        self.take(c, "b", record["id"])
        before = c.receipt("a", record["id"])
        received = self.unchanged(
            c, lambda: self.check_received(self.ok(c.sym("b", "receive", record["id"])))
        )
        self.assertEqual(
            received, [{"id": record["id"], "label": record["label"], "duplicate": True}]
        )
        self.assertEqual(c.receipt("a", record["id"]), before)

    def test_receiving_new_and_old_together_writes_one_event(self):
        """Section 9: one receive is one change of state, one record.received event."""
        c = self.commons("a", "b")
        first, second, third = (self.admit(c, "a", "b") for _ in range(3))
        self.present(c, "b", 64)
        c.receive("b", first["id"])
        received = self.advanced(
            c, 1, lambda: c.receive("b", first["id"], second["id"], third["id"])
        )
        self.assertEqual(
            {r["id"]: r["duplicate"] for r in received},
            {first["id"]: True, second["id"]: False, third["id"]: False},
        )
        self.assertEqual(c.worklist("b")["items"], [])


class ReceiveIsAllOrNothing(ScenarioCase):
    def setUp(self):
        super().setUp()
        c = self.c = self.commons("a", "b", "c")
        self.shown = self.admit(c, "a", "b")
        self.present(c, "b")
        self.hidden = self.admit(c, "a", "b")
        self.elsewhere = self.admit(c, "a", "c")

    def assert_nothing_received(self):
        self.assertEqual(
            self.c.receipt("a", self.shown["id"])["recipients"]["b"]["state"], "presented"
        )
        self.assertEqual(self.c.whoami("b")["worklist"], 2)

    def test_one_unpresented_record_refuses_the_whole_command(self):
        """Section 6.1 receive: not_presented for one record refuses all."""
        self.refuse(self.c, "not_presented", "b", "receive", self.shown["id"], self.hidden["id"])
        self.assert_nothing_received()

    def test_one_record_not_addressed_to_the_caller_refuses_the_whole_command(self):
        """Section 6.1 receive: not_a_recipient for one record refuses all."""
        self.refuse(
            self.c, "not_a_recipient", "b", "receive", self.shown["id"], self.elsewhere["id"]
        )
        self.assert_nothing_received()

    def test_one_unknown_record_refuses_the_whole_command(self):
        """Section 6.1 receive: unknown_record for one record refuses all."""
        self.refuse(self.c, "unknown_record", "b", "receive", self.shown["id"], new_id())
        self.refuse(self.c, "unknown_record", "b", "receive", self.shown["label"], "a-99")
        self.assert_nothing_received()

    def test_author_is_not_a_recipient_of_its_own_record(self):
        """Section 4.1: the author is never a recipient, so it cannot receive its record."""
        self.refuse(self.c, "not_a_recipient", "a", "receive", self.shown["id"])

    def test_the_first_defect_in_the_order_given_decides(self):
        """Section 6.1 receive: records are checked in the order given; the first defect refuses."""
        cases = (
            ((self.hidden["id"], "a-99"), "not_presented"),
            (("a-99", self.hidden["id"]), "unknown_record"),
            ((self.elsewhere["id"], self.hidden["id"]), "not_a_recipient"),
            ((self.hidden["id"], self.elsewhere["id"]), "not_presented"),
            ((self.shown["id"], self.elsewhere["id"], new_id()), "not_a_recipient"),
        )
        for records, code in cases:
            with self.subTest(records=records):
                self.refuse(self.c, code, "b", "receive", *records)
        self.assert_nothing_received()

    def test_each_record_is_checked_for_unknown_then_recipient_then_presented(self):
        """Section 6.1 receive: unknown_record, then not_a_recipient, then not_presented."""
        self.refuse(self.c, "unknown_record", "b", "receive", new_id().upper())
        self.refuse(self.c, "not_a_recipient", "b", "receive", self.elsewhere["label"])
        self.refuse(self.c, "not_presented", "b", "receive", self.hidden["label"])


class SeveralRecipients(ScenarioCase):
    def states(self, c, record_id):
        receipt = c.receipt("a", record_id)
        self.check_receipt(receipt)
        return {n: e["state"] for n, e in receipt["recipients"].items()}, receipt["state"]

    def test_two_recipients_overall_state_is_the_least_advanced(self):
        """Section 5: per recipient; the overall state is the least advanced."""
        c = self.commons("a", "b", "c")
        record = self.admit(c, "a", ["b", "c"])
        self.present(c, "b")
        self.assertEqual(
            self.states(c, record["id"]), ({"b": "presented", "c": "admitted"}, "admitted")
        )
        c.receive("b", record["id"])
        self.assertEqual(
            self.states(c, record["id"]), ({"b": "received", "c": "admitted"}, "admitted")
        )
        self.present(c, "c")
        self.assertEqual(
            self.states(c, record["id"]), ({"b": "received", "c": "presented"}, "presented")
        )
        c.receive("c", record["id"])
        self.assertEqual(
            self.states(c, record["id"]), ({"b": "received", "c": "received"}, "received")
        )

    def test_sixteen_recipients_overall_state_waits_for_the_last(self):
        """Section 5 with 16 recipients: the overall state moves only with the last one."""
        names = [f"r{n:02d}" for n in range(1, 17)]
        c = self.commons("a", *names)
        record = self.admit(c, "a", names)
        for name in names[:-1]:
            self.present(c, name)
        per, overall = self.states(c, record["id"])
        self.assertEqual(overall, "admitted")
        self.assertEqual(per[names[-1]], "admitted")
        self.assertEqual(sum(1 for s in per.values() if s == "presented"), 15)
        self.present(c, names[-1])
        self.assertEqual(self.states(c, record["id"])[1], "presented")
        for name in names[:-1]:
            c.receive(name, record["id"])
        self.assertEqual(self.states(c, record["id"])[1], "presented")
        c.receive(names[-1], record["id"])
        per, overall = self.states(c, record["id"])
        self.assertEqual(overall, "received")
        self.assertEqual(set(per.values()), {"received"})

    def test_presentation_to_one_recipient_presents_nothing_to_another(self):
        """G7: per recipient; b's worklist read does not let c receive."""
        c = self.commons("a", "b", "c")
        record = self.admit(c, "a", ["b", "c"])
        self.present(c, "b")
        self.refuse(c, "not_presented", "c", "receive", record["id"])


class Worklist(ScenarioCase):
    def ids(self, items):
        return [item["record"]["id"] for item in items]

    def test_worklist_returns_the_oldest_first_and_counts_the_remaining(self):
        """Section 6.1 worklist: at most N, oldest first, remaining beyond the ones returned."""
        c = self.commons("a", "b")
        records = [self.admit(c, "a", "b") for _ in range(5)]
        obj = c.worklist("b", 2)
        items = self.check_worklist(obj, "b")
        self.assertEqual(self.ids(items), [r["id"] for r in records[:2]])
        self.assertEqual(obj["remaining"], 3)
        obj = c.worklist("b", 64)
        self.assertEqual(self.ids(self.check_worklist(obj, "b")), [r["id"] for r in records])
        self.assertEqual(obj["remaining"], 0)

    def test_worklist_items_carry_the_record_and_its_admission(self):
        """Section 6.1 worklist: the nine members, the label, the position, the admission."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b", "question", body="what is the plan?")
        item = self.check_worklist(c.worklist("b"), "b")[0]
        self.assertEqual(item["record"], c.read_record("b", record["id"])["record"])
        self.assertEqual(
            (item["label"], item["position"], item["admitted_at_ms"]),
            (record["label"], record["position"], record["admitted_at_ms"]),
        )
        self.assertEqual(item["record"]["body"], "what is the plan?")

    def test_rereading_returns_the_same_records_until_received(self):
        """Section 6.1: re-reading returns the same records, unchanged, and writes nothing."""
        c = self.commons("a", "b")
        records = [self.admit(c, "a", "b") for _ in range(3)]
        first = self.advanced(c, 1, lambda: self.check_worklist(c.worklist("b"), "b"))
        again = self.unchanged(c, lambda: self.check_worklist(c.worklist("b"), "b"))
        self.assertEqual(again, first)
        c.receive("b", records[0]["id"])
        rest = self.unchanged(c, lambda: self.check_worklist(c.worklist("b"), "b"))
        self.assertEqual(rest, first[1:])

    def test_only_returned_records_are_presented(self):
        """Section 6.1: the worklist records presentation for the records it returns, no others."""
        c = self.commons("a", "b")
        records = [self.admit(c, "a", "b") for _ in range(3)]
        self.present(c, "b", 1)
        self.assertEqual(c.receipt("a", records[0]["id"])["state"], "presented")
        self.assertEqual(c.receipt("a", records[1]["id"])["state"], "admitted")
        self.refuse(c, "not_presented", "b", "receive", records[1]["id"])
        self.advanced(c, 1, lambda: self.present(c, "b", 2))
        self.assertEqual(c.receipt("a", records[1]["id"])["state"], "presented")
        self.assertEqual(c.receipt("a", records[2]["id"])["state"], "admitted")

    def test_received_records_leave_and_the_next_oldest_follow(self):
        """Section 6.1: the worklist holds the oldest records the caller has not received."""
        c = self.commons("a", "b")
        records = [self.admit(c, "a", "b") for _ in range(4)]
        self.present(c, "b", 2)
        c.receive("b", records[0]["id"], records[1]["id"])
        obj = c.worklist("b", 2)
        self.assertEqual(
            self.ids(self.check_worklist(obj, "b")), [records[2]["id"], records[3]["id"]]
        )
        self.assertEqual(obj["remaining"], 0)
        self.assertEqual(c.whoami("b")["worklist"], 2)

    def test_presented_records_still_count_as_unreceived(self):
        """Section 2 Worklist: the records addressed to me that I have not received."""
        c = self.commons("a", "b")
        for _ in range(3):
            self.admit(c, "a", "b")
        self.assertEqual(c.whoami("b")["worklist"], 3)
        self.present(c, "b")
        self.assertEqual(c.whoami("b")["worklist"], 3)
        self.assertEqual(c.status()["participants"]["b"]["worklist"], 3)

    def test_default_limit_is_eight(self):
        """Section 6.1, section 12: a worklist reply holds 8 records by default."""
        c = self.commons("a", "b")
        records = c.admit_many("a", "b", WORKLIST_DEFAULT + 2)
        obj = c.worklist("b")
        self.assertEqual(
            self.ids(self.check_worklist(obj, "b")), [r["id"] for r in records[:WORKLIST_DEFAULT]]
        )
        self.assertEqual(obj["remaining"], 2)

    def test_limit_of_64_returns_64(self):
        """Section 12: a worklist reply holds at most 64 records."""
        c = self.commons("a", "b")
        records = c.admit_many("a", "b", WORKLIST_MAX + 2)
        obj = c.worklist("b", WORKLIST_MAX)
        self.assertEqual(
            self.ids(self.check_worklist(obj, "b")), [r["id"] for r in records[:WORKLIST_MAX]]
        )
        self.assertEqual(obj["remaining"], 2)

    def test_limit_outside_1_to_64_is_refused_invalid_argument(self):
        """Section 6.1 worklist: N is at most 64."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        for limit in (WORKLIST_MAX + 1, 0):
            with self.subTest(limit=limit):
                self.refuse(c, "invalid_argument", "b", "worklist", "--limit", limit)
        self.assertEqual(c.status()["records"], 1)
