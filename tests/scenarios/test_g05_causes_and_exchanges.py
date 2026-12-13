"""G5 causes come first: causes are admitted earlier and lie in the record's exchange."""

from __future__ import annotations

from .harness import ScenarioCase, new_id


class Exchanges(ScenarioCase):
    def stored(self, c, record_id):
        return c.read_record("a", record_id)["record"]

    def test_record_without_causes_opens_an_exchange_named_by_its_own_id(self):
        """Sections 2 and 4.1: a record without causes carries its own id as its exchange."""
        c = self.commons("a", "b")
        first = self.admit(c, "a", "b")
        second = self.admit(c, "a", "b", id=new_id())
        for record in (first, second):
            self.assertEqual(self.stored(c, record["id"])["exchange"], record["id"])

    def test_record_with_causes_takes_the_exchange_of_its_first_cause(self):
        """Section 6.1: a record with causes takes its first cause's exchange, the opening id."""
        c = self.commons("a", "b", "c")
        opening = self.admit(c, "a", "b", "request")
        answer = self.admit(c, "b", "a", "result", causes=[opening["id"]])
        follow = self.admit(c, "c", ["a", "b"], "note", causes=[answer["id"], opening["id"]])
        for record in (opening, answer, follow):
            self.assertEqual(self.stored(c, record["id"])["exchange"], opening["id"])

    def test_causes_from_two_exchanges_are_refused_exchange_mismatch(self):
        """G5: causes that do not all share one exchange are refused exchange_mismatch."""
        c = self.commons("a", "b")
        first = self.admit(c, "a", "b")
        second = self.admit(c, "a", "b")
        inside = self.admit(c, "b", "a", causes=[first["id"]])
        self.refuse_submit(c, "exchange_mismatch", "b", "a", causes=[first["id"], second["id"]])
        self.refuse_submit(c, "exchange_mismatch", "b", "a", causes=[second["id"], first["id"]])
        self.refuse_submit(
            c, "exchange_mismatch", "a", "b", causes=[inside["id"], first["id"], second["id"]]
        )
        self.assertEqual(c.status()["records"], 3)

    def test_submit_has_no_exchange_option(self):
        """Section 6.1 submit: the exchange is never given; --exchange is an unknown option (64)."""
        c = self.commons("a", "b")
        opening = self.admit(c, "a", "b")
        before = c.head()
        self.usage(c.submit("a", "b", extra=["--exchange", opening["id"]]))
        self.assertEqual(c.head(), before)


class CausesComeFirst(ScenarioCase):
    def test_unknown_cause_id_is_refused_unknown_cause(self):
        """G5: a cause id that names no admitted record is refused unknown_cause."""
        c = self.commons("a", "b")
        self.refuse_submit(c, "unknown_cause", "a", "b", causes=[new_id()])

    def test_unknown_cause_label_is_refused_unknown_cause(self):
        """G5, section 2 Label: a label that names no admitted record is refused unknown_cause."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        upper = new_id().upper()
        for label in ("a-2", "a-99", "nobody-1", "b-1", "not-a-label", upper):
            with self.subTest(label=label):
                self.refuse_submit(c, "unknown_cause", "a", "b", causes=[label])

    def test_record_cannot_cite_itself(self):
        """G5: a record's own id is not yet admitted, so citing it is refused unknown_cause."""
        c = self.commons("a", "b")
        rid = new_id()
        self.refuse_submit(c, "unknown_cause", "a", "b", causes=[rid], id=rid)

    def test_drafted_record_is_not_a_cause(self):
        """G5: a record killed before its commit was never admitted and cannot be cited."""
        c = self.commons("a", "b")
        rid = new_id()
        self.killed(c.submit("a", "b", id=rid, fault="die_before_commit", raw=True))
        self.refuse_submit(c, "unknown_cause", "b", "a", causes=[rid])

    def test_cause_given_by_label_is_stored_as_its_id(self):
        """Section 2 Label, 4.1: --cause accepts a label; the record holds the cause's id."""
        c = self.commons("a", "b")
        opening = self.admit(c, "a", "b", "question")
        record = self.admit(c, "b", "a", "result", causes=[opening["label"]])
        self.assertEqual(c.read_record("a", record["id"])["record"]["causes"], [opening["id"]])

    def test_causes_were_admitted_earlier(self):
        """G5: every cause of an admitted record has a lower position than the record."""
        c = self.commons("a", "b", "c")
        opening = self.admit(c, "a", ["b", "c"], "request")
        middle = self.admit(c, "b", "c", causes=[opening["id"]])
        last = self.admit(c, "c", ["a", "b"], causes=[middle["id"], opening["id"]])
        positions = {r["id"]: r["position"] for r in (opening, middle, last)}
        stored = c.read_record("a", last["id"])["record"]
        self.assertEqual(sorted(stored["causes"]), sorted([middle["id"], opening["id"]]))
        for cause in stored["causes"]:
            self.assertLess(positions[cause], last["position"])

    def test_any_record_of_the_exchange_may_be_cited_by_anyone(self):
        """Section 4.3: no direction rules; any record of the exchange may be cited by anyone."""
        c = self.commons("a", "b", "c", "d")
        opening = self.admit(c, "a", "b", "request")
        aside = self.admit(c, "b", "c", "note", causes=[opening["id"]])
        # d was sent neither record, and cites both.
        record = self.admit(c, "d", "a", "finding", causes=[aside["id"], opening["id"]])
        self.assertEqual(
            c.read_record("d", record["id"])["record"]["exchange"],
            c.read_record("d", opening["id"])["record"]["exchange"],
        )

    def test_sixteen_causes_are_admitted(self):
        """Section 4.1: a record may have up to 16 causes, in its exchange."""
        c = self.commons("a", "b")
        opening = self.admit(c, "a", "b")
        others = [self.admit(c, "a", "b", causes=[opening["id"]]) for _ in range(15)]
        causes = [opening["id"]] + [r["id"] for r in others]
        record = self.admit(c, "b", "a", causes=causes)
        self.assertEqual(
            sorted(c.read_record("a", record["id"])["record"]["causes"]), sorted(causes)
        )
