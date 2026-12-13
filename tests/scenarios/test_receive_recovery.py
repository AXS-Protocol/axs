"""Sections 3.2, 5, 6.1 and 9: a batch receive survives writer loss as one transaction."""

from .harness import ScenarioCase, event_hash


class ReceiveRecovery(ScenarioCase):
    def test_interrupted_batch_rolls_back_then_retry_receives_both(self):
        c = self.commons("author", "reader", "peer")
        ids = [self.admit(c, "author", ["reader", "peer"])["id"] for _ in range(2)]
        self.present(c, "reader")
        before = [c.receipt("author", rid) for rid in ids]
        head = c.head()

        self.killed(
            c.sym(
                "reader",
                "receive",
                *ids,
                env={"AXS_FAULT": "die_after_first_receive_row"},
                raw=True,
            )
        )
        self.assertEqual([c.receipt("author", rid) for rid in ids], before)
        self.assertEqual(c.head(), head)
        self.ok(c.audit())

        received = c.receive("reader", *ids)
        self.assertEqual(
            [(r["id"], r["duplicate"]) for r in received], [(rid, False) for rid in ids]
        )
        position = head[0] + 1
        after = [c.receipt("author", rid) for rid in ids]
        transition = after[0]["recipients"]["reader"]["received"]
        self.assertEqual(transition["position"], position)
        for original, current in zip(before, after, strict=True):
            reader = current["recipients"]["reader"]
            self.assertEqual(reader["state"], "received")
            self.assertEqual(reader["received"], transition)
            self.assertEqual(current["recipients"]["peer"], original["recipients"]["peer"])
        digest = event_hash(
            position,
            transition["at_ms"],
            "record.received",
            {"by": "reader", "records": ids},
            head[1],
        )
        self.assertEqual(c.head(), (position, digest))
        self.ok(c.audit())
