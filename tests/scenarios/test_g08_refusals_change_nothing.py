from .harness import ScenarioCase, expect_ok, expect_refusal, new_id


class Contract(ScenarioCase):
    def test_no_partial_recipient_or_cause_on_refusal(self):
        uid = expect_ok(self.send(self.a))["record"]["id"]
        before = self.snapshot()
        for options, code in [
            ({"to": "bob,eve"}, "unknown_recipient"),
            ({"uid": uid, "body": "changed"}, "id_conflict"),
            ({"causes": [uid, new_id()]}, "unknown_cause"),
            ({"kind": "release", "causes": [uid]}, "nothing_to_release"),
        ]:
            expect_refusal(self.send(self.a, **options), code)
            self.assertEqual(self.snapshot(), before)
