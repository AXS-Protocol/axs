from .harness import ScenarioCase, expect_ok


class Contract(ScenarioCase):
    def test_browsing_leaves_the_journal_and_projections_unchanged(self):
        expect_ok(self.send(self.a))
        before = self.snapshot()
        for args in [("alice-1",), ("--exchange", "alice-1"), ("--since", "0")]:
            self.read(self.b, *args)
            self.assertEqual(self.snapshot(), before)
