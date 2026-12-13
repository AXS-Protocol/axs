from .harness import ScenarioCase, expect_ok, expect_refusal


class Contract(ScenarioCase):
    def test_identity_schema_and_duplicate_enrollment(self):
        self.assertEqual(self.query("PRAGMA user_version"), [(1,)])
        before = self.snapshot()
        expect_refusal(self.command("enroll", "--commons", self.folder, "alice"), "name_taken")
        identity = expect_ok(self.call(self.a, "whoami"))
        self.assertEqual(identity["commons"], self.created["commons"])
        self.assertEqual(identity["others"], ["bob"])
        self.assertEqual(self.snapshot(), before)
