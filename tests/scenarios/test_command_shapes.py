from .harness import ScenarioCase, expect_ok, fingerprint


class Contract(ScenarioCase):
    def test_version_and_help(self):
        self.assertEqual(
            expect_ok(self.command("version")), {"axs": 1, "ok": True, "version": "0.2.0"}
        )
        for name in (
            "init",
            "enroll",
            "whoami",
            "submit",
            "drafts",
            "discard",
            "resubmit",
            "worklist",
            "receive",
            "read",
            "await",
            "watch",
            "signal",
            "set-signal",
            "receipt",
            "status",
            "pending",
            "version",
        ):
            help_text = expect_ok(self.command("help", name))["help"]
            self.assertIn("axs " + name, help_text)
            self.assertEqual(help_text, expect_ok(self.command(name, "--help"))["help"])

    def test_public_record_shape_and_fingerprint(self):
        item = expect_ok(self.send(self.a, subject="weather", body="été"))["record"]
        observed = self.read(self.b, item["label"])
        expected = {
            "axs": 1,
            "author": "alice",
            "recipients": ["bob"],
            "body": "été",
            "kind": "note",
            "id": item["id"],
            "exchange": item["id"],
            "causes": [],
            "refs": [],
            "subject": "weather",
        }
        receipt = expect_ok(self.call(self.a, "receipt", item["id"]))
        receipt.pop("ok")
        self.assertEqual(observed.pop("receipt"), receipt)
        self.assertEqual(
            observed, {"ok": True, "record": expected, "label": "alice-1", "corrected_by": []}
        )
        self.assertEqual(item["fingerprint"], fingerprint(expected))
