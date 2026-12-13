from .harness import ScenarioCase, expect_ok


class Contract(ScenarioCase):
    def test_exact_body_with_and_without_final_newline(self):
        for body in [b"-option\r\nend", "résumé\n".encode()]:
            uid = expect_ok(self.send(self.a, body=body))["record"]["id"]
            out = self.call(self.b, "read", uid, "--body", raw=True)
            self.assertEqual((out.status, out.out, out.err), (0, body, b""))

    def test_scope_cursor_and_filters(self):
        c = self.enroll("cara")
        expect_ok(self.send(self.a, body="first"))
        expect_ok(self.send(c, "bob", body="second"))
        expect_ok(self.send(self.b, "alice", body="third"))

        def labels(page):
            return [r["label"] for r in page["items"]]

        first = self.read(self.a, "--since", "0", "--limit", "1")
        self.assertEqual(labels(first), ["alice-1"])
        self.assertTrue(first["more"])
        rest = self.read(self.a, "--since", str(first["next"]))
        self.assertEqual(labels(rest), ["bob-1"])
        self.assertFalse(rest["more"])
        self.assertEqual(
            labels(self.read(self.a, "--since", "0", "--all", "--text", "second")), ["cara-1"]
        )
