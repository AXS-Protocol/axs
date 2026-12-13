from .harness import ScenarioCase, expect_ok, new_id


class Contract(ScenarioCase):
    def test_author_sequences_and_aliases(self):
        uid = new_id()
        expect_ok(self.send(self.a, uid=uid.upper()))
        self.assertTrue(expect_ok(self.send(self.a, uid=uid))["duplicate"])
        self.assertEqual(self.read(self.b, uid), self.read(self.b, "alice-1"))
        self.assertEqual(expect_ok(self.send(self.b, "alice"))["record"]["label"], "bob-1")
        self.assertEqual(expect_ok(self.send(self.a))["record"]["label"], "alice-2")
