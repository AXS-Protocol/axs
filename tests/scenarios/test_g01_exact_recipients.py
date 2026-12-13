from .harness import ScenarioCase, expect_ok, expect_refusal


class Contract(ScenarioCase):
    def test_only_named_recipients_in_sorted_order(self):
        self.enroll("cara")
        self.enroll("dan")
        result = expect_ok(self.send(self.a, "cara,bob"))
        self.assertEqual(result["recipients"], ["bob", "cara"])
        self.assertEqual(
            self.query("SELECT recipient FROM recipients ORDER BY recipient"), [("bob",), ("cara",)]
        )
        for to, code in [
            ("bob,bob", "invalid_record"),
            ("bob,", "invalid_record"),
            ("alice", "self_addressed"),
            ("eve", "unknown_recipient"),
        ]:
            expect_refusal(self.send(self.a, to), code)
