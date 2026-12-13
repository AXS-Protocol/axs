from .harness import ScenarioCase, expect_ok, expect_refusal


class Contract(ScenarioCase):
    def test_resolve_cause_labels_and_preserve_order(self):
        root = expect_ok(self.send(self.a))["record"]
        child = expect_ok(self.send(self.b, "alice", causes=["alice-1"]))["record"]
        tail = expect_ok(self.send(self.a, causes=["bob-1", root["id"]]))["record"]
        record = self.read(self.b, tail["id"])["record"]
        self.assertEqual(record["causes"], [child["id"], root["id"]])
        self.assertEqual(record["exchange"], root["id"])
        other = expect_ok(self.send(self.a))["record"]
        expect_refusal(self.send(self.a, causes=["alice-1", other["label"]]), "exchange_mismatch")
        exchange = self.read(self.a, "--exchange", child["id"])
        self.assertEqual([r["label"] for r in exchange["items"]], ["alice-1", "bob-1", "alice-2"])
