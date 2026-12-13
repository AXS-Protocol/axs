import json

from .harness import (
    ScenarioCase,
    expect_ok,
    expect_refusal,
)


class Contract(ScenarioCase):
    def test_claim_must_match_on_every_participant_command(self):
        path = self.folder / "enrollments" / "alice.json"
        doc = json.loads(path.read_bytes())
        doc["key"] = ("0" if doc["key"][0] != "0" else "1") + doc["key"][1:]
        path.write_text(json.dumps(doc))
        before = self.snapshot()
        expect_refusal(self.call(self.a, "whoami"), "not_enrolled")
        expect_refusal(self.call(self.a, "read", "--since", "0"), "not_enrolled")
        expect_refusal(self.call(self.a, "worklist"), "not_enrolled")
        expect_refusal(self.call(self.a, "receive", "bob-1"), "not_enrolled")
        expect_refusal(self.call(self.a, "pending"), "not_enrolled")
        expect_refusal(self.send(self.a), "not_enrolled")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(expect_ok(self.call(self.b, "whoami"))["participant"], "bob")
