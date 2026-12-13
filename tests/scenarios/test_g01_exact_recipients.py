"""G1, exact recipients: a record goes to each participant it names and to no other."""

from __future__ import annotations

from .harness import ScenarioCase, new_id


class ExactRecipients(ScenarioCase):
    def ids_in_worklist(self, commons, name):
        return [item["record"]["id"] for item in self.present(commons, name, 64)]

    def test_record_is_in_the_worklist_of_each_named_recipient_and_of_no_other(self):
        """G1: the record appears for b and c, which it names, and not for the author or d."""
        c = self.commons("a", "b", "c", "d")
        record = self.admit(c, "a", ["b", "c"])
        self.assertEqual(self.ids_in_worklist(c, "b"), [record["id"]])
        self.assertEqual(self.ids_in_worklist(c, "c"), [record["id"]])
        self.assertEqual(self.ids_in_worklist(c, "d"), [])
        self.assertEqual(self.ids_in_worklist(c, "a"), [])

    def test_single_recipient_gets_the_record_alone(self):
        """G1, section 4.1: one recipient is the smallest addressing; nobody else is served."""
        c = self.commons("a", "b", "c")
        record = self.admit(c, "a", "b")
        self.assertEqual(self.ids_in_worklist(c, "b"), [record["id"]])
        self.assertEqual(self.ids_in_worklist(c, "c"), [])

    def test_counts_in_whoami_follow_the_addressing(self):
        """G1, section 6.1 whoami: "worklist" counts only records addressed to the caller."""
        c = self.commons("a", "b", "c", "d")
        self.admit(c, "a", ["b", "c"])
        self.admit(c, "a", ["b"])
        self.assertEqual(c.whoami("b")["worklist"], 2)
        self.assertEqual(c.whoami("c")["worklist"], 1)
        self.assertEqual(c.whoami("d")["worklist"], 0)
        self.assertEqual(c.whoami("a")["worklist"], 0)

    def test_counts_in_status_follow_the_addressing(self):
        """G1, section 6.2 status: each participant's "worklist" counts only what names it."""
        c = self.commons("a", "b", "c", "d")
        self.admit(c, "a", ["b", "c"])
        self.admit(c, "d", ["b"])
        participants = c.status()["participants"]
        self.assertEqual(
            {n: s["worklist"] for n, s in participants.items()}, {"a": 0, "b": 2, "c": 1, "d": 0}
        )

    def test_sixteen_recipients_each_get_it_and_the_seventeenth_participant_does_not(self):
        """G1 with the largest addressing of section 4.1: 16 recipients, one bystander."""
        names = [f"r{n:02d}" for n in range(1, 17)]
        c = self.commons("a", "bystander", *names)
        record = self.admit(c, "a", names)
        for name in names:
            self.assertEqual(self.ids_in_worklist(c, name), [record["id"]], name)
        self.assertEqual(self.ids_in_worklist(c, "bystander"), [])
        self.assertEqual(self.ids_in_worklist(c, "a"), [])

    def test_admitted_record_names_exactly_the_recipients_given(self):
        """G1, section 4.1: the record and its receipt name exactly the recipients given."""
        c = self.commons("a", "b", "c", "d")
        record = self.admit(c, "a", ["b", "d"])
        read = c.read_record("c", record["id"])
        self.check_record(read["record"])
        self.assertEqual(read["record"]["author"], "a")
        self.assertEqual(read["record"]["recipients"], ["b", "d"])
        self.assertEqual(sorted(read["receipt"]["recipients"]), ["b", "d"])

    def test_participant_enrolled_after_the_record_is_not_a_recipient(self):
        """G1, section 6.2: a participant enrolled later is not a recipient of earlier records."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        c.enroll("late")
        self.assertEqual(self.ids_in_worklist(c, "late"), [])
        self.assertEqual(c.whoami("late")["worklist"], 0)

    def test_two_authors_to_overlapping_recipients_stay_apart(self):
        """G1: each record keeps its own addressing when recipients overlap."""
        c = self.commons("a", "b", "c", "d")
        first = self.admit(c, "a", ["b", "c"])
        second = self.admit(c, "d", ["c", "a"])
        self.assertEqual(self.ids_in_worklist(c, "b"), [first["id"]])
        self.assertEqual(self.ids_in_worklist(c, "c"), [first["id"], second["id"]])
        self.assertEqual(self.ids_in_worklist(c, "a"), [second["id"]])
        self.assertEqual(self.ids_in_worklist(c, "d"), [])

    def test_watch_sees_nothing_new_for_a_participant_that_was_not_named(self):
        """G1, section 6.1 watch: a record for b is not news for c."""
        c = self.commons("a", "b", "c")
        self.admit(c, "a", "b")
        reply = self.not_yet(c.sym("c", "watch", "--seconds", 1))
        self.assertEqual(reply["new"], 0)
        self.assertEqual(reply["worklist"], 0)
        reply = self.ok(c.sym("b", "watch", "--seconds", 1))
        self.assertEqual(reply["new"], 1)

    def test_all_names_the_other_participants_at_draft_time(self):
        c = self.commons("author", "z", "a")
        rid = new_id()
        self.killed(c.submit("author", "@all", id=rid, fault="die_before_commit", raw=True))
        c.enroll("later")
        result = self.ok(c.sym("author", "resubmit", rid))
        self.assertEqual(result["recipients"], ["a", "z"])
        for name in ("a", "z", "author", "later"):
            expected = [rid] if name in ("a", "z") else []
            self.assertEqual(self.ids_in_worklist(c, name), expected)
        current = self.ok(c.submit("author", "@all"))
        self.assertEqual(current["recipients"], ["a", "later", "z"])

    def test_all_stands_alone_and_obeys_the_recipient_limit(self):
        c = self.commons("author")
        self.refuse_submit(c, "invalid_record", "author", "@all")
        for mixed in ("@all,a", "a,@all"):
            self.usage(c.submit("author", mixed))
        for i in range(17):
            c.enroll(f"p{i}")
        self.refuse_submit(c, "invalid_record", "author", "@all")
