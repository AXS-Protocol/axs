import json
import sys
from concurrent.futures import ThreadPoolExecutor

from .harness import ScenarioCase, expect_ok, expect_refusal, expect_usage, new_id

RECORDER = """
import json, os, sqlite3, sys
from pathlib import Path

log, db, *args = sys.argv[1:]
with sqlite3.connect(Path(db).as_uri() + "?mode=ro", uri=True) as conn:
    events = conn.execute("SELECT type, payload FROM events ORDER BY position DESC LIMIT 2")
    seen = [[kind, json.loads(payload)] for kind, payload in events]
keys = [key for key in ("AXS_ENROLLMENT", "AXS_SESSION", "AXS_FAULT") if key in os.environ]
with open(log, "a") as stream:
    print(json.dumps([args, keys, seen]), file=stream)
"""


class Signals(ScenarioCase):
    def test_cue_after_commit_no_replay_or_delivery(self):
        log = self.home / "calls"
        literal = "$(echo expanded) *"
        argv = [
            sys.executable,
            "-I",
            "-c",
            RECORDER,
            str(log),
            str(self.folder / "commons.sqlite"),
            literal,
        ]
        expect_ok(
            self.command(
                "set-signal", "--commons", self.folder, "bob", "--signal-command", json.dumps(argv)
            )
        )
        uid = new_id()
        sent = expect_ok(
            self.call(
                self.a,
                "submit",
                "--to",
                "bob",
                "--id",
                uid,
                "--kind",
                "note",
                "--body",
                "private",
                env={"AXS_SESSION": "origin", "AXS_FAULT": "unused"},
            )
        )
        self.assertEqual(sent["signals"], {"bob": "queued"})
        (line,) = log.read_text().splitlines()
        args, keys, events = json.loads(line)
        self.assertEqual(keys, [])
        (kind, intent), (prior, _) = events
        self.assertEqual((kind, prior), ("signal.intended", "record.admitted"))
        nonce = intent["nonce"]
        self.assertRegex(nonce, r"^[a-f0-9]{16}$")
        self.assertEqual(args, [literal, "AXS: worklist " + nonce])
        self.assertEqual(intent, {"record": uid, "by": "alice", "to": "bob", "nonce": nonce})
        duplicate = expect_ok(self.send(self.a, uid=uid, body="private"))
        self.assertTrue(duplicate["duplicate"])
        self.assertNotIn("signals", duplicate)
        self.assertEqual(expect_ok(self.send(self.a))["signals"], {"bob": "skipped"})
        self.assertEqual(log.read_text().splitlines(), [line])
        expect_refusal(self.call(self.b, "receive", uid), "not_presented")
        self.assertEqual(len(expect_ok(self.call(self.b, "worklist"))["items"]), 2)
        self.assertEqual(expect_ok(self.send(self.a))["signals"], {"bob": "queued"})
        self.assertEqual(len(log.read_text().splitlines()), 2)

    def test_failed_cue_and_manual_interval(self):
        missing = json.dumps([str(self.home / "absent")])
        args = ("--commons", self.folder, "cara")
        expect_ok(self.command("enroll", *args, "--signal-command", missing))
        sent = expect_ok(self.send(self.a, "bob,cara"))
        self.assertEqual(sent["signals"], {"cara": "failed"})
        expect_refusal(self.call(self.a, "signal", "cara"), "signal_too_soon")
        expect_usage(self.command("set-signal", *args, "--none", "--signal-command", missing))
        expect_ok(self.command("set-signal", *args, "--none"))
        expect_refusal(self.call(self.a, "signal", "cara"), "signal_unsupported")
        self.assertNotIn("signals", expect_ok(self.send(self.a, "cara")))

    def test_markers_report_writes_and_never_grant_identity(self):
        marker = {"AXS_SESSION": "local:1"}
        expect_refusal(
            self.call(self.b, "whoami", env={"AXS_SESSION": "bad marker"}), "invalid_argument"
        )
        for author, target in ((self.a, "bob"), (self.b, "alice")):
            expect_ok(
                self.call(
                    author, "submit", "--kind", "note", "--to", target, "--body", "x", env=marker
                )
            )
        expect_ok(self.call(self.a, "whoami", env=marker))
        status = expect_ok(self.command("status", "--commons", self.folder))
        self.assertEqual(status["shared_markers"], ["local:1"])
        for name, position in (("alice", 4), ("bob", 5)):
            self.assertEqual(
                status["participants"][name]["markers"],
                [{"marker": "local:1", "first": position, "last": position, "events": 1}],
            )

    def test_watch_observes_without_presenting(self):
        def observe(seconds, new, waiting):
            reply = self.call(self.b, "watch", "--seconds", str(seconds))
            self.assertEqual(reply.status, int(new == 0))
            self.assertEqual(reply.obj, {"ok": True, "new": new, "worklist": waiting})

        observe(0, 0, 0)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(observe, 5, 1, 1)
            record = expect_ok(self.send(self.a))["record"]
            future.result()
        observe(0, 1, 1)
        expect_refusal(self.call(self.b, "receive", record["id"]), "not_presented")
        expect_ok(self.call(self.b, "worklist"))
        observe(0, 0, 1)
        expect_ok(self.call(self.b, "receive", record["id"]))
        observe(0, 0, 0)
