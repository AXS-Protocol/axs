from concurrent.futures import ThreadPoolExecutor

from .harness import ScenarioCase, expect_ok, expect_refusal, expect_usage, new_id


class Receipts(ScenarioCase):
    def observe(self, ref):
        reply = expect_ok(self.call(self.a, "receipt", ref)).copy()
        reply.pop("ok")
        self.assertEqual(reply, self.read(self.b, ref)["receipt"])
        self.assertEqual(
            reply["observed_position"], self.query("SELECT max(position) FROM events")[0][0]
        )
        return reply

    def wait(self, ref, until, satisfied):
        before = self.snapshot()
        reply = self.call(self.a, "await", ref, "--until", until, "--seconds", "0")
        self.assertEqual(reply.status, 0 if satisfied else 1, reply.describe())
        self.assertLess(reply.seconds, 25)
        self.assertIs(reply["satisfied"], satisfied)
        self.assertEqual(reply["receipt"], self.observe(ref))
        self.assertEqual(self.snapshot(), before)
        return reply["receipt"]

    def test_least_progress_is_independent_of_the_answer(self):
        c = self.enroll("cara")
        item = expect_ok(self.send(self.a, "bob,cara", "request", subject="review"))["record"]
        rid = item["id"]
        expect_ok(self.call(self.b, "worklist"))
        expect_ok(self.call(self.b, "receive", rid))
        r = self.wait(item["label"], "presented", False)
        self.assertEqual((r["state"], r["answer"]), ("admitted", "open"))
        self.assertEqual(r["record"]["subject"], "review")
        self.assertEqual(r["record"]["fingerprint"], item["fingerprint"])
        self.assertIsNone(r["recipients"]["cara"]["presented"])
        self.assertIsNone(r["recipients"]["cara"]["received"])
        times = dict(self.query("SELECT position,at_ms FROM events"))
        for moment in (
            r["admitted"],
            r["recipients"]["bob"]["presented"],
            r["recipients"]["bob"]["received"],
        ):
            self.assertEqual(times[moment["position"]], moment["at_ms"])
        expect_ok(self.call(c, "worklist"))
        self.assertEqual(self.wait(rid, "presented", True)["state"], "presented")
        self.wait(rid, "received", False)
        expect_ok(self.call(c, "receive", rid))
        self.assertEqual(self.wait(rid, "received", True)["state"], "received")
        expect_ok(self.send(self.b, "alice", "result", causes=[rid]))
        self.assertEqual(self.wait(rid, "answered", False)["answer"], "open")
        release = expect_ok(self.send(self.a, "cara", "release", causes=[rid]))["record"]
        closed = self.wait(rid, "answered", True)
        self.assertEqual(closed["answer"], "answered")
        self.assertEqual(closed["recipients"]["cara"]["released_by"], [release["label"]])
        self.assertEqual(closed["recipients"]["bob"]["answered_by"], ["bob-1"])

    def test_release_after_crash_then_a_late_answer(self):
        question = expect_ok(self.send(self.a, kind="question"))["record"]["id"]
        uid = new_id()
        args = (
            "submit",
            "--kind",
            "release",
            "--to",
            "bob",
            "--cause",
            question,
            "--body",
            "resolved",
            "--id",
            uid,
        )
        crash = self.call(self.a, *args, env={"AXS_FAULT": "die_before_commit"}, raw=True)
        self.assertEqual(crash.status, 137)
        self.wait(question, "answered", False)
        expect_ok(self.call(self.a, "resubmit", uid))
        self.assertTrue(expect_ok(self.call(self.a, *args))["duplicate"])
        expect_ok(self.send(self.a, kind="release", causes=[question]))
        r = self.wait(question, "answered", True)
        self.assertEqual((r["state"], r["answer"]), ("admitted", "released"))
        self.assertEqual(expect_ok(self.call(self.b, "pending"))["owed_by_me"], [])
        expect_ok(self.send(self.b, "alice", "result", causes=[question]))
        r = self.observe(question)
        self.assertEqual(r["answer"], "answered")
        self.assertEqual(r["recipients"]["bob"]["released_by"], ["alice-2", "alice-3"])
        self.assertEqual(r["recipients"]["bob"]["answered_by"], ["bob-1"])

    def test_release_authority_and_observed_status(self):
        c = self.enroll("cara")
        ask = expect_ok(self.send(self.a, kind="request"))["record"]["id"]
        other = expect_ok(self.send(c, kind="question", causes=[ask]))["record"]["id"]
        before = self.snapshot()
        for sender, to, causes in [
            (self.a, "bob", []),
            (self.a, "bob,cara", [ask]),
            (c, "bob", [ask]),
        ]:
            expect_refusal(self.send(sender, to, "release", causes=causes), "nothing_to_release")
            self.assertEqual(before, self.snapshot())
        expect_ok(self.send(self.a, kind="release", causes=[ask, other]))
        self.assertEqual(self.observe(other)["answer"], "open")
        before = self.snapshot()
        status = expect_ok(self.command("status", "--commons", self.folder))
        self.assertEqual(status, expect_ok(self.call(self.a, "status")))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(status["records"], 3)
        self.assertEqual(status["journal"]["position"], before[0][-1][0])
        self.assertEqual(status["refusals"]["last_24h"], {"nothing_to_release": 3})
        people = status["participants"]
        self.assertEqual(
            people["alice"]["refusals"]["by_command"], {"submit": {"nothing_to_release": 2}}
        )
        self.assertEqual((people["bob"]["owed"], people["bob"]["worklist"]), (1, 3))
        self.assertIsNotNone(people["bob"]["last_read_ms"])
        self.assertEqual(
            people["bob"]["oldest_unreceived_ms"], self.observe(ask)["admitted"]["at_ms"]
        )
        expect_usage(self.command("status", "--commons", self.folder, "--enrollment", ""))

    def test_await_and_receive_in_separate_processes(self):
        rid = expect_ok(self.send(self.a))["record"]["id"]
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                self.call, self.a, "await", rid, "--until", "received", "--seconds", "120"
            )
            expect_ok(self.call(self.b, "worklist"))
            expect_ok(self.call(self.b, "receive", rid))
            reply = future.result(timeout=60)
        self.assertLess(reply.seconds, 60)
        self.assertIs(expect_ok(reply)["satisfied"], True)
        self.assertEqual(reply["receipt"], self.observe(rid))

    def test_deadlines_and_non_asking_records(self):
        rid = expect_ok(self.send(self.a))["record"]["id"]
        before = self.snapshot()
        r = self.wait(rid, "received", False)
        self.assertNotIn("answer", r)
        self.assertNotIn("answer", r["recipients"]["bob"])
        for state, seconds in [
            ("answered", "0"),
            ("admitted", "0"),
            ("received", "601"),
            ("received", "-1"),
        ]:
            expect_refusal(
                self.call(self.a, "await", rid, "--until", state, "--seconds", seconds),
                "invalid_argument",
            )
        expect_refusal(
            self.call(self.a, "await", new_id(), "--until", "received", "--seconds", 0),
            "unknown_record",
        )
        expect_refusal(self.call(self.a, "receipt", new_id()), "unknown_record")
        self.assertEqual(before, self.snapshot())
        expect_ok(self.call(self.b, "worklist"))
        reply = self.call(self.a, "await", rid, "--until", "presented", "--seconds", "600")
        self.assertIs(expect_ok(reply)["satisfied"], True)
        self.assertLess(reply.seconds, 60)

    def test_status_counts_only_regular_read_markers(self):
        marker = self.folder / "work" / "bob" / "last-read"
        target = self.home / "unrelated"
        target.touch()
        before = target.stat().st_mtime_ns
        for kind in ("directory", "link", "file"):
            with self.subTest(kind=kind):
                if kind == "directory":
                    marker.mkdir()
                elif kind == "link":
                    marker.symlink_to(target)
                else:
                    marker.touch()
                try:
                    expect_ok(self.call(self.b, "whoami"))
                    seen = expect_ok(self.call(self.a, "status"))["participants"]["bob"][
                        "last_read_ms"
                    ]
                    wanted = marker.stat().st_mtime_ns // 1_000_000 if kind == "file" else None
                    self.assertEqual(seen, wanted)
                    self.assertEqual(target.stat().st_mtime_ns, before)
                finally:
                    if kind == "directory":
                        marker.rmdir()
                    else:
                        marker.unlink()
