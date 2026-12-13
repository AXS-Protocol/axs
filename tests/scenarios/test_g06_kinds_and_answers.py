from .harness import ScenarioCase, expect_ok, expect_refusal


class Contract(ScenarioCase):
    def test_answer_requires_addressed_question_or_request(self):
        c = self.enroll("cara")
        for kind in ["question", "request"]:
            label = expect_ok(self.send(self.a, kind=kind))["record"]["label"]
            expect_refusal(self.send(c, "alice", "result", causes=[label]), "nothing_to_answer")
            expect_ok(self.send(self.b, "alice", "result", causes=[label]))
        note = expect_ok(self.send(self.a))["record"]["label"]
        expect_refusal(self.send(self.b, "alice", "result", causes=[note]), "nothing_to_answer")

    def test_correction_points_back_without_rewriting(self):
        expect_ok(self.send(self.a, kind="finding", body="first"))
        expect_refusal(
            self.send(self.b, "alice", "correction", causes=["alice-1"]), "nothing_to_correct"
        )
        expect_ok(self.send(self.a, kind="correction", body="second", causes=["alice-1"]))
        r = self.read(self.b, "alice-1")
        self.assertEqual((r["record"]["body"], r["corrected_by"]), ("first", ["alice-2"]))
