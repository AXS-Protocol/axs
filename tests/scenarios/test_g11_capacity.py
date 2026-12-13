"""G11 bounded: at most 256 unreceived records per recipient; the excess is refused."""

from __future__ import annotations

from .harness import UNRECEIVED_MAX, ScenarioCase, new_id, slow

UNKNOWN_DIGEST = "0" * 63 + "2"


class Capacity(ScenarioCase):
    def fill(self, c, author, to, count):
        """Admit ``count`` records to ``to``, eight processes at a time."""
        return c.admit_many(author, to, count, workers=8)

    @slow("admits 256 records")
    def test_256_unreceived_are_admitted_the_257th_refused_and_receiving_one_frees_one(self):
        """G11: the 257th unreceived record is refused until one is received."""
        c = self.commons("a", "b", "c")
        records = self.fill(c, "a", "b", UNRECEIVED_MAX)
        self.assertEqual(len({r["id"] for r in records}), UNRECEIVED_MAX)
        self.assertEqual(c.whoami("b")["worklist"], UNRECEIVED_MAX)
        self.assertEqual(c.status()["participants"]["b"]["worklist"], UNRECEIVED_MAX)

        self.refuse_submit(c, "capacity_exhausted", "a", "b")
        self.refuse_submit(c, "capacity_exhausted", "c", "b", "request")

        # Presented but not received still counts.
        items = self.present(c, "b", 64)
        self.assertEqual(len(items), 64)
        self.refuse_submit(c, "capacity_exhausted", "a", "b")

        c.receive("b", records[0]["id"])
        self.assertEqual(c.whoami("b")["worklist"], UNRECEIVED_MAX - 1)
        self.admit(c, "c", "b")
        self.refuse_submit(c, "capacity_exhausted", "a", "b")
        self.assertEqual(c.status()["records"], UNRECEIVED_MAX + 1)

    @slow("admits 256 records")
    def test_a_full_recipient_refuses_a_record_to_two_but_not_one_to_the_other(self):
        """G11: one full recipient refuses the whole record; the other alone is still served."""
        c = self.commons("a", "b", "c")
        records = self.fill(c, "a", "b", UNRECEIVED_MAX)

        self.refuse_submit(c, "capacity_exhausted", "a", ["b", "c"])
        self.assertEqual(
            c.whoami("c")["worklist"], 0, "nothing was queued for the recipient with room"
        )
        alone = self.admit(c, "a", "c")
        self.assertEqual([i["record"]["id"] for i in self.present(c, "c")], [alone["id"]])

        with self.subTest("an identical resubmission is a duplicate, not a capacity refusal"):
            original = c.read_record("a", records[0]["id"])["record"]
            again = self.ok(c.submit("a", "b", body=original["body"], id=original["id"]))
            self.assertIs(again["duplicate"], True)
            self.assertEqual(again["record"]["id"], original["id"])

        with self.subTest("refs are checked before capacity"):
            self.refuse_submit(c, "unknown_artifact", "a", "b", refs=[UNKNOWN_DIGEST])

        with self.subTest("the kind's rule is checked before capacity"):
            self.refuse_submit(c, "nothing_to_answer", "a", "b", "result")

        with self.subTest("a fresh id to the full recipient is refused"):
            self.refuse_submit(c, "capacity_exhausted", "a", "b", id=new_id())
        self.assertEqual(c.whoami("b")["worklist"], UNRECEIVED_MAX)

        sent = self.ok(c.submit("a", "@all"))
        expected = {"records": 1, "since": sent["record"]["position"] - 1}
        self.assertEqual(c.status()["participants"]["b"]["skipped"], expected)
        first = c.whoami("b")
        self.assertEqual(first.get("skipped"), expected)
        self.assertNotIn("skipped", c.whoami("b"))
        page = c.read_since("b", first["skipped"]["since"], every=True)
        self.assertEqual([row["record"]["id"] for row in page["items"]], [sent["record"]["id"]])
        self.assertEqual(c.whoami("b")["worklist"], UNRECEIVED_MAX)

    @slow("admits 256 records")
    def test_broadcast_leaves_full_participants_a_position_to_read_from(self):
        c = self.commons("a", "c", "b")
        self.fill(c, "a", ["c", "b"], UNRECEIVED_MAX)
        self.refuse_submit(c, "invalid_record", "a", "@all")
        c.enroll("d")
        self.refuse_submit(c, "capacity_exhausted", "a", ["b", "d"])
        rid = new_id()
        self.killed(c.submit("a", "@all", id=rid, fault="die_before_commit", raw=True))
        recovered = self.ok(c.sym("a", "resubmit", rid))
        self.assertEqual(recovered["recipients"], ["d"])
        self.assertNotIn("skipped", recovered)
        self.assertEqual(c.status()["participants"]["b"]["skipped"], {"records": 0, "since": None})
        retry = {"body": "kept broadcast", "id": new_id()}
        self.killed(c.submit("a", "@all", fault="die_before_commit", raw=True, **retry))
        resumed = self.ok(c.submit("a", "@all", **retry))
        self.assertEqual(resumed["recipients"], ["d"])
        self.assertNotIn("skipped", resumed)
        self.assertEqual(c.status()["participants"]["b"]["skipped"], {"records": 0, "since": None})
        sent = self.ok(c.submit("a", "@all", body="notice"))
        self.assertEqual(sent["skipped"], ["b", "c"])
        self.assertEqual(sent["recipients"], ["d"])
        position = sent["record"]["position"]
        repeated = self.ok(c.submit("a", "@all", body="notice", id=sent["record"]["id"]))
        self.assertTrue(repeated["duplicate"])
        self.assertNotIn("skipped", repeated)
        second = self.ok(c.submit("a", "@all"))
        self.assertEqual(second["skipped"], ["b", "c"])
        status = c.status()["participants"]
        skipped = {"records": 2, "since": position - 1}
        self.assertEqual(status["b"]["skipped"], skipped)
        self.assertEqual(status["c"]["skipped"], skipped)
        self.assertEqual(status["b"]["worklist"], UNRECEIVED_MAX)
        self.assertEqual(status["d"]["worklist"], 4)
        page = c.read_since("b", skipped["since"], every=True)
        self.assertEqual(
            [item["record"]["id"] for item in page["items"]],
            [sent["record"]["id"], second["record"]["id"]],
        )
        after = c.status()["participants"]
        self.assertEqual(after["b"]["skipped"], {"records": 0, "since": None})
        self.assertEqual(after["c"]["skipped"], skipped)
