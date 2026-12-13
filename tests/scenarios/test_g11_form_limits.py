from .harness import BODY_MAX, ScenarioCase, expect_ok, expect_refusal


class Contract(ScenarioCase):
    def test_body_limit_is_in_bytes(self):
        data = "é".encode() * (BODY_MAX // 2)
        expect_ok(self.send(self.a, body=data))
        for body in [data + b"!", b"bad\xff", b"\x00", b"\t ", b""]:
            expect_refusal(self.send(self.a, body=body), "invalid_record")
        self.assertEqual(len(self.query("SELECT id FROM records")), 1)
