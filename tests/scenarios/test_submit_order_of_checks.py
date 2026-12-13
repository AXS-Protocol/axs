from .harness import ScenarioCase, expect_ok, expect_refusal, new_id


class Contract(ScenarioCase):
    def test_form_then_identity_then_recipients_then_causes_then_kind(self):
        uid = expect_ok(self.send(self.a))["record"]["id"]
        for given, to, code in [
            ("bad", "eve", "invalid_record"),
            (uid, "eve", "id_conflict"),
            (new_id(), "eve", "unknown_recipient"),
            (new_id(), "bob", "unknown_cause"),
        ]:
            expect_refusal(self.send(self.a, to, "result", uid=given, causes=[new_id()]), code)
