from .harness import ScenarioCase, expect_ok, expect_refusal


class Contract(ScenarioCase):
    def test_receive_is_atomic_and_repeated_names_refer_to_one_record(self):
        first = expect_ok(self.send(self.a))["record"]
        second = expect_ok(self.send(self.a, kind="correction", causes=[first["id"]]))["record"]
        self.read(self.b, first["id"])
        expect_refusal(self.call(self.b, "receive", first["id"]), "not_presented")
        page = expect_ok(self.call(self.b, "worklist", "--limit", "1"))
        self.assertEqual(page["remaining"], 1)
        (item,) = page["items"]
        self.assertEqual(item["label"], first["label"])
        self.assertEqual(item["corrected_by"], [second["label"]])
        before = self.snapshot()
        self.assertEqual(expect_ok(self.call(self.b, "worklist", "--limit", "1")), page)
        expect_refusal(self.call(self.b, "receive", first["label"], second["id"]), "not_presented")
        expect_refusal(self.call(self.b, "receive", first["id"], "alice-99"), "unknown_record")
        expect_refusal(self.call(self.a, "receive", first["id"]), "not_a_recipient")
        self.assertEqual(self.snapshot(), before)
        expect_ok(self.call(self.b, "worklist"))
        result = expect_ok(self.call(self.b, "receive", second["id"], first["id"], second["label"]))
        self.assertEqual(
            result["received"],
            [{"label": r["label"], "id": r["id"], "duplicate": False} for r in (second, first)],
        )
        after = self.snapshot()
        self.assertEqual(len(after[0]), len(before[0]) + 2)
        duplicate = expect_ok(self.call(self.b, "receive", first["label"]))
        self.assertTrue(duplicate["received"][0]["duplicate"])
        self.assertEqual(expect_ok(self.call(self.b, "worklist"))["items"], [])
        self.assertEqual(self.snapshot(), after)

    def test_receiving_and_answering_are_independent_for_each_recipient(self):
        cara = self.enroll("cara")
        ask = expect_ok(self.send(self.a, "cara,bob", "question"))["record"]
        label = ask["label"]
        before = self.snapshot()
        (waiting,) = expect_ok(self.call(self.a, "pending"))["owed_to_me"]
        self.assertEqual(waiting["waiting_on"], ["bob", "cara"])
        (owed,) = expect_ok(self.call(self.b, "pending"))["owed_by_me"]
        self.assertEqual((owed["label"], owed["author"]), (label, "alice"))
        self.assertEqual(self.snapshot(), before)
        expect_ok(self.call(self.b, "worklist"))
        expect_ok(self.call(self.b, "receive", label))
        expect_refusal(self.call(cara, "receive", label), "not_presented")
        note = expect_ok(self.send(self.b, "alice", "note", causes=[label]))
        self.assertEqual(note["still_owed"], [label])
        self.assertEqual(expect_ok(self.call(self.b, "pending"))["owed_by_me"], [owed])
        expect_ok(self.send(self.b, "alice", "result", causes=[label]))
        self.assertEqual(expect_ok(self.call(self.b, "pending"))["owed_by_me"], [])
        (waiting,) = expect_ok(self.call(self.a, "pending"))["owed_to_me"]
        self.assertEqual(waiting["waiting_on"], ["cara"])
        expect_ok(self.send(cara, "alice", "result", causes=[label]))
        self.assertEqual(expect_ok(self.call(self.a, "pending"))["owed_to_me"], [])
        status = expect_ok(self.call(cara, "whoami"))
        self.assertEqual((status["worklist"], status["owed_by_me"]), (1, 0))
        self.assertEqual(expect_ok(self.call(self.a, "whoami"))["owed_to_me"], 0)

    def test_body_budget_stops_presentation_at_the_utf8_page_boundary(self):
        for _ in range(5):
            expect_ok(self.send(self.a, body=("é" * 32768).encode()))
        before = self.snapshot()
        for limit in ("0", "65"):
            expect_refusal(self.call(self.b, "worklist", "--limit", limit), "invalid_argument")
        self.assertEqual(self.snapshot(), before)
        page = expect_ok(self.call(self.b, "worklist"))
        labels = [item["label"] for item in page["items"]]
        self.assertEqual(labels, ["alice-1", "alice-2", "alice-3", "alice-4"])
        self.assertEqual(page["remaining"], 1)
        self.assertEqual(len(self.snapshot()[0]), len(before[0]) + 1)
        expect_refusal(self.call(self.b, "receive", "alice-5"), "not_presented")
        expect_ok(self.call(self.b, "receive", *labels))
        tail = expect_ok(self.call(self.b, "worklist", "--limit", "64"))
        self.assertEqual([it["label"] for it in tail["items"]], ["alice-5"])
        self.assertEqual(tail["remaining"], 0)

    def test_pending_orders_open_asks_and_only_the_recipients_still_waited_on(self):
        cara = self.enroll("cara")
        first = expect_ok(self.send(self.a, "cara,bob", "question"))["record"]["label"]
        second = expect_ok(self.send(self.a, "bob", "request"))["record"]["label"]
        third = expect_ok(self.send(self.a, "cara,bob", "request"))["record"]["label"]
        expect_ok(self.send(cara, "alice", "result", causes=[first]))
        before = self.snapshot()
        owed = expect_ok(self.call(self.b, "pending"))["owed_by_me"]
        self.assertEqual([item["label"] for item in owed], [first, second, third])
        asks = expect_ok(self.call(self.a, "pending"))["owed_to_me"]
        self.assertEqual(
            [(item["label"], item["waiting_on"]) for item in asks],
            [(first, ["bob"]), (second, ["bob"]), (third, ["bob", "cara"])],
        )
        self.assertEqual(self.snapshot(), before)
