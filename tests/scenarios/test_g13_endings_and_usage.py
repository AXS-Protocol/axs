from .harness import ScenarioCase, expect_usage, new_id


class Contract(ScenarioCase):
    def test_unsupported_or_ambiguous_syntax_stops_before_admission(self):
        args = ["submit", "--to", "bob", "--kind", "note", "--body", "hello"]
        before = self.snapshot()
        for form in [
            [*args, "--body-file", "two"],
            [*args, "--id", new_id(), "--id", new_id()],
            [*args, "--id", new_id(), "--body-stdin"],
            ["read", "--body", "--since", "0"],
            ["read", "--si", "0"],
            ["worklist", "--limit", "1", "--limit", "2"],
            ["pending", "extra"],
            ["receive"],
            ["status", "extra"],
            ["receipt"],
            ["await", "alice-1"],
            ["resubmit"],
        ]:
            expect_usage(self.call(self.a, *form))
        self.assertEqual(self.snapshot(), before)
