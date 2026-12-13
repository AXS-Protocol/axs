import json

from .harness import (
    ScenarioCase,
    expect_ok,
    expect_refusal,
)


class Contract(ScenarioCase):
    def test_claim_must_match_on_every_participant_command(self):
        crash = self.call(
            self.a,
            "submit",
            "--to",
            "bob",
            "--kind",
            "note",
            "--body",
            "kept",
            env={"AXS_FAULT": "die_before_commit"},
            raw=True,
        )
        self.assertEqual(crash.status, 137)
        (draft,) = expect_ok(self.call(self.a, "drafts"))["drafts"]
        kept = self.folder / "work" / "alice" / "drafts" / (draft["id"] + ".json")
        original = kept.read_bytes()
        path = self.folder / "enrollments" / "alice.json"
        doc = json.loads(path.read_bytes())
        doc["key"] = ("0" if doc["key"][0] != "0" else "1") + doc["key"][1:]
        path.write_text(json.dumps(doc))
        before = self.snapshot()
        expect_refusal(self.call(self.a, "whoami"), "not_enrolled")
        expect_refusal(self.call(self.a, "watch", "--seconds", "0"), "not_enrolled")
        expect_refusal(self.call(self.a, "signal", "bob"), "not_enrolled")
        expect_refusal(self.call(self.a, "read", "--since", "0"), "not_enrolled")
        expect_refusal(self.call(self.a, "worklist"), "not_enrolled")
        expect_refusal(self.call(self.a, "receive", "bob-1"), "not_enrolled")
        expect_refusal(self.call(self.a, "status"), "not_enrolled")
        expect_refusal(self.call(self.a, "await", "bob-1", "--until", "received"), "not_enrolled")
        expect_refusal(self.call(self.a, "receipt", "bob-1"), "not_enrolled")
        expect_refusal(self.call(self.a, "pending"), "not_enrolled")
        expect_refusal(self.send(self.a), "not_enrolled")
        expect_refusal(self.call(self.a, "drafts"), "not_enrolled")
        for action in ("resubmit", "discard"):
            expect_refusal(self.call(self.a, action, draft["id"]), "not_enrolled")
        self.assertEqual(kept.read_bytes(), original)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(expect_ok(self.call(self.b, "whoami"))["participant"], "bob")
