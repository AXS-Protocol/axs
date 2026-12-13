import uuid
from concurrent.futures import ThreadPoolExecutor

from .harness import BODY_MAX, LIMITS, ScenarioCase, expect_ok, expect_refusal, expect_usage, new_id


class Recovery(ScenarioCase):
    def crash(self, point, *args):
        reply = self.call(self.a, "submit", *args, env={"AXS_FAULT": point}, raw=True)
        self.assertEqual((reply.status, reply.out), (137, b""))
        (draft,) = expect_ok(self.call(self.a, "drafts"))["drafts"]
        return draft

    def test_generated_id_survives_crash_before_and_after_commit(self):
        for stage, admitted in [("die_before_commit", False), ("die_after_commit", True)]:
            with self.subTest(stage=stage):
                before = self.snapshot()
                draft = self.crash(stage, "--to", "bob", "--kind", "note", "--body", stage)
                uid = draft["id"]
                self.assertEqual(str(uuid.UUID(uid)), uid)
                self.assertEqual(len(self.snapshot()[0]), len(before[0]) + int(admitted))
                self.assertEqual(expect_ok(self.call(self.a, "whoami"))["drafts"], 1)
                replay = expect_ok(self.call(self.a, "resubmit", uid))
                self.assertIs(replay["duplicate"], admitted)
                self.assertEqual(len(self.snapshot()[0]), len(before[0]) + 1)
                self.assertEqual(self.read(self.b, uid)["record"]["body"], stage)
                expect_refusal(self.call(self.a, "resubmit", uid), "unknown_draft")

    def test_two_concurrent_retries_admit_one_copy(self):
        uid = self.crash("die_before_commit", "--to", "bob", "--kind", "note", "--body", "hello")[
            "id"
        ]
        before = self.snapshot()
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: expect_ok(self.send(self.a, uid=uid)), range(2)))
        self.assertEqual(sorted(r["duplicate"] for r in replies), [False, True])
        self.assertEqual(replies[0]["record"], replies[1]["record"])
        self.assertEqual(len(self.snapshot()[0]), len(before[0]) + 1)
        self.assertEqual(expect_ok(self.call(self.a, "drafts"))["drafts"], [])

    def test_store_outage_does_not_replace_the_kept_draft(self):
        uid = self.crash("die_before_commit", "--to", "bob", "--kind", "note", "--body", "hello")[
            "id"
        ]
        path = self.folder / "work" / "alice" / "drafts" / f"{uid}.json"
        before = self.snapshot(), path.read_bytes()
        store = self.folder / "commons.sqlite"
        away = store.rename(self.home / "away")
        try:
            reply = self.send(self.a, uid=uid)
            self.assertEqual(reply.status, 3)
            self.assertEqual(reply["failure"]["code"], "commons_unavailable")
            self.assertEqual(reply["failure"]["next"], f"axs resubmit {uid}")
        finally:
            away.rename(store)
        self.assertEqual((self.snapshot(), path.read_bytes()), before)
        self.assertFalse(expect_ok(self.call(self.a, "resubmit", uid))["duplicate"])

    def test_changed_cause_cannot_replace_a_kept_answer(self):
        ask = expect_ok(self.send(self.b, "alice", "question"))["record"]
        uid = self.crash(
            "die_after_commit",
            "--to",
            "bob",
            "--kind",
            "result",
            "--body",
            "done",
            "--cause",
            ask["label"],
        )["id"]
        before = self.snapshot()
        expect_refusal(
            self.send(self.a, kind="result", body="done", uid=uid, causes=[new_id()]), "id_conflict"
        )
        repeat = expect_ok(
            self.send(self.a, kind="result", body="done", uid=uid, causes=[ask["id"]])
        )
        self.assertTrue(repeat["duplicate"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(expect_ok(self.call(self.a, "drafts"))["drafts"], [])

    def test_file_and_broadcast_are_frozen_at_drafting(self):
        outgoing = self.folder / "work" / "alice" / "outgoing"
        path = outgoing / "ask.txt"
        path.write_bytes("café\n".encode())
        draft = self.crash(
            "die_before_commit", "--to", "@all", "--kind", "question", "--body-file", "ask.txt"
        )
        self.assertEqual(draft["recipients"], ["bob"])
        path.write_text("changed")
        late = self.enroll("cara")
        expect_refusal(self.send(self.a, uid=draft["id"]), "id_conflict")
        reply = expect_ok(self.call(self.a, "resubmit", draft["id"]))
        self.assertEqual(reply["recipients"], ["bob"])
        self.assertEqual(self.read(self.b, draft["id"])["record"]["body"], "café\n")
        self.assertEqual(expect_ok(self.call(late, "worklist"))["items"], [])

    def test_file_name_and_size_are_checked_before_publication(self):
        folder = self.folder / "work" / "alice" / "outgoing"
        (folder / "large").write_bytes(b"x" * (BODY_MAX + 1))
        (folder / "bad").write_bytes(b"\xff")
        (folder / "link").symlink_to(folder / "large")
        before = self.snapshot()
        for name, code in [
            ("../file", "invalid_argument"),
            ("missing", "unknown_file"),
            ("link", "unknown_file"),
            ("large", "invalid_record"),
            ("bad", "invalid_record"),
        ]:
            with self.subTest(name=name):
                expect_refusal(
                    self.call(
                        self.a, "submit", "--to", "bob", "--kind", "note", "--body-file", name
                    ),
                    code,
                )
        self.assertEqual(expect_ok(self.call(self.a, "drafts"))["drafts"], [])
        self.assertEqual(self.snapshot(), before)

    def test_discard_reports_admission_without_replaying(self):
        for stage, admitted in [("die_before_commit", False), ("die_after_commit", True)]:
            uid = self.crash(stage, "--to", "bob", "--kind", "note", "--body", "hello")["id"]
            before = self.snapshot()
            expect_refusal(self.call(self.b, "discard", uid), "unknown_draft")
            result = expect_ok(self.call(self.a, "discard", uid))
            self.assertEqual(result, {"ok": True, "discarded": uid, "admitted": admitted})
            expect_refusal(self.call(self.a, "discard", uid), "unknown_draft")
            self.assertEqual(before, self.snapshot())

    def test_resubmit_validates_the_draft_before_admission(self):
        folder = self.folder / "work" / "alice" / "drafts"
        before = self.snapshot()
        for data in [b"{", b"{}", b"\xff"]:
            uid = new_id()
            path = folder / f"{uid}.json"
            path.write_bytes(data)
            (draft,) = expect_ok(self.call(self.a, "drafts"))["drafts"]
            self.assertIsNone(draft["kind"])
            expect_refusal(self.call(self.a, "resubmit", uid), "invalid_record")
            self.assertFalse(path.exists())
        self.assertEqual(before, self.snapshot())

    def test_receive_crash_rolls_back_the_whole_batch(self):
        labels = [expect_ok(self.send(self.a))["record"]["label"] for _ in range(2)]
        expect_ok(self.call(self.b, "worklist"))
        before = self.snapshot()
        crashed = self.call(
            self.b, "receive", *labels, raw=True, env={"AXS_FAULT": "die_after_first_receive_row"}
        )
        self.assertEqual(crashed.status, 137)
        self.assertEqual(before, self.snapshot())
        entries = expect_ok(self.call(self.b, "receive", *labels))["received"]
        self.assertEqual([e["duplicate"] for e in entries], [False, False])


class Capacity(ScenarioCase):
    def test_full_recipient_directed_and_broadcast(self):
        limit = LIMITS["unreceived_per_recipient"]

        def submit(i):
            return expect_ok(self.send(self.a, body=str(i)))["record"]

        with ThreadPoolExecutor(max_workers=3) as pool:
            records = list(pool.map(submit, range(limit)))
        last = max(records, key=lambda r: r["position"])
        self.assertEqual(expect_ok(self.call(self.b, "whoami"))["worklist"], limit)
        self.assertTrue(expect_ok(self.send(self.a, body="0", uid=records[0]["id"]))["duplicate"])
        expect_refusal(self.send(self.a, "@all"), "invalid_record")
        cara = self.enroll("cara")
        before = self.snapshot()
        expect_refusal(self.send(self.a, "bob,cara"), "capacity_exhausted")
        expect_usage(self.send(self.a, "@all,bob"))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(expect_ok(self.call(self.a, "drafts"))["drafts"], [])
        result = expect_ok(self.send(self.a, "@all"))
        self.assertEqual((result["recipients"], result["skipped"]), (["cara"], ["bob"]))
        missed = {"records": 1, "since": result["record"]["position"] - 1}
        status = expect_ok(self.command("status", "--commons", self.folder))
        self.assertEqual(status["participants"]["bob"]["skipped"], missed)
        self.assertEqual(expect_ok(self.call(self.b, "whoami"))["skipped"], missed)
        self.assertNotIn("skipped", expect_ok(self.call(self.b, "whoami")))
        self.assertEqual(
            expect_ok(self.call(cara, "worklist"))["items"][0]["label"], result["record"]["label"]
        )
        self.assertEqual(self.read(self.b, "--since", str(last["position"]))["items"], [])
        history = self.read(self.b, "--since", str(last["position"]), "--all")
        self.assertEqual([item["label"] for item in history["items"]], [result["record"]["label"]])
        (item,) = expect_ok(self.call(self.b, "worklist", "--limit", "1"))["items"]
        expect_refusal(self.send(self.a), "capacity_exhausted")
        expect_ok(self.call(self.b, "receive", item["label"]))
        self.assertEqual(expect_ok(self.send(self.a, "@all"))["recipients"], ["bob", "cara"])
