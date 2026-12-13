"""Every command's success shape (section 6, Appendix A): each member shown, with its type.

Nothing beyond those members is required, and no refusal wording is checked.
"""

from __future__ import annotations

from .harness import UUID_RE, ScenarioCase, Window, axs, new_id, recording_command, run


class Shapes(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.c = self.commons("a", "b", "c")

    def test_help(self):
        for args, expected in (
            ((), "audit"),
            (("audit",), "--artifacts"),
            (("artifact", "put"), "NAME"),
            (("submit",), "--body-stdin"),
        ):
            with self.subTest(args=args):
                direct = self.ok(run(axs(*args, "--help"), cwd=self.root))
                named = self.ok(run(axs("help", *args), cwd=self.root))
                self.assertEqual(direct, named)
                self.assertIn(expected, direct["help"])

    def test_version(self):
        """Appendix A version: {"axs": 1, "version": TEXT}."""
        obj = self.ok(run(axs("version"), cwd=self.root))
        self.assertEqual(obj["axs"], 1)
        self.assertIsInstance(obj["version"], str)

    def test_init(self):
        """Appendix A init: {"commons": {"id", "name"}, "folder"}."""
        other = self.bare("second")
        obj = self.ok(other.op("init", "--name", "second"))
        other.initialised = True
        other.id, other.name = obj["commons"]["id"], obj["commons"]["name"]
        self.assertRegex(obj["commons"]["id"], UUID_RE)
        self.assertEqual(obj["commons"]["name"], "second")
        self.check_path(obj["folder"], other.dir)

    def test_enroll(self):
        """Appendix A enroll: {"participant", "enrollment", "command"}."""
        obj = self.ok(self.c.op("enroll", "d", "--runtime", "human"))
        self.assertEqual(obj["participant"], "d")
        self.check_path(obj["enrollment"], self.c.enrollment("d"))
        self.check_path(obj["command"], self.c.wrapper("d"))

    def test_set_signal(self):
        """Appendix A set-signal: {"participant", "signals"}."""
        obj = self.c.set_signal("a", recording_command(self.root / "s"))
        self.assertEqual((obj["participant"], obj["signals"]), ("a", True))
        obj = self.c.set_signal("a")
        self.assertEqual((obj["participant"], obj["signals"]), ("a", False))

    def test_status(self):
        """Section 6.2 status: commons, journal, records, artifacts, participants, refusals."""
        self.check_status(self.ok(self.c.op("status")), self.c)
        self.check_status(self.ok(self.c.sym("a", "status")), self.c)

    def test_audit(self):
        """Section 6.2 audit: {"audit": "pass", "events", "records", "position", "hash"}."""
        self.assertNotIn("artifacts_rehashed", self.check_audit_pass(self.ok(self.c.op("audit"))))
        empty = self.check_audit_pass(self.ok(self.c.op("audit", "--artifacts")))
        self.assertEqual(empty.get("artifacts_rehashed"), 0)
        self.c.put_artifact("a", "one", b"first")
        self.c.put_artifact("a", "two", b"second")
        self.c.put_artifact("a", "copy", b"first")
        checked = self.check_audit_pass(self.ok(self.c.sym("b", "audit", "--artifacts")))
        self.assertEqual(checked["artifacts_rehashed"], 2)
        self.assertNotIn("artifacts_rehashed", self.ok(self.c.sym("b", "audit")))

    def test_whoami(self):
        """Section 6.1 whoami: participant, commons, others, four counts, folders, axs, version."""
        obj = self.check_whoami(self.ok(self.c.sym("a", "whoami")), self.c, "a", ["b", "c"])
        self.assertEqual(
            (obj["worklist"], obj["owed_by_me"], obj["owed_to_me"], obj["drafts"]), (0, 0, 0, 0)
        )

    def test_submit(self):
        """Section 6.1 submit: record (id, label, fingerprint, position, time), state, duplicate."""
        with Window() as w:
            obj = self.ok(self.c.submit("a", "b", "request", body="shape"))
        self.check_admission(obj, "a")
        self.assertEqual((obj["state"], obj["duplicate"]), ("admitted", False))
        self.assertTrue(w.holds(obj["record"]["admitted_at_ms"]))

    def test_resubmit(self):
        """Section 6.1 resubmit: the reply is that of submit."""
        rid = new_id()
        self.killed(self.c.submit("a", "b", id=rid, fault="die_before_commit", raw=True))
        obj = self.ok(self.c.sym("a", "resubmit", rid))
        self.check_admission(obj, "a")
        self.assertEqual(obj["record"]["id"], rid)

    def test_drafts(self):
        """Section 6.1 drafts: {"drafts": [{id, kind, recipients, bytes}]}."""
        rid = new_id()
        self.killed(
            self.c.submit("a", ["b", "c"], "finding", id=rid, fault="die_before_commit", raw=True)
        )
        drafts = self.check_drafts(self.ok(self.c.sym("a", "drafts")))
        self.assertEqual(
            [(d["id"], d["kind"], sorted(d["recipients"])) for d in drafts],
            [(rid, "finding", ["b", "c"])],
        )

    def test_worklist(self):
        """Section 6.1 worklist: items (record, label, position, times, corrected_by), remaining."""
        self.admit(self.c, "a", "b")
        obj = self.ok(self.c.sym("b", "worklist"))
        items = self.check_worklist(obj, "b")
        self.assertEqual(len(items), 1)
        self.assertEqual(obj["remaining"], 0)

    def test_receive(self):
        """Section 6.1 receive: {"received": [{id, label, duplicate}]}."""
        record = self.admit(self.c, "a", "b")
        self.present(self.c, "b")
        received = self.check_received(self.ok(self.c.sym("b", "receive", record["id"])))
        self.assertEqual(
            [(r["id"], r["label"], r["duplicate"]) for r in received],
            [(record["id"], record["label"], False)],
        )

    def test_receipt_of_a_request(self):
        """Section 6.1 receipt of a request: every member, answered_by and answer included."""
        request = self.admit(self.c, "a", ["b", "c"], "request")
        self.admit(self.c, "b", "a", "result", causes=[request["id"]])
        obj = self.ok(self.c.sym("a", "receipt", request["id"]))
        self.check_receipt(obj)
        self.assertEqual(obj["record"]["kind"], "request")
        self.assertEqual(sorted(obj["recipients"]), ["b", "c"])
        for entry in obj["recipients"].values():
            self.assertIsInstance(entry["answered_by"], list)
        self.assertIn(obj["answer"], ("open", "answered"))
        self.assertEqual(obj["observed_position"], self.c.head()[0])

    def test_receipt_of_a_note(self):
        """Section 6.1 receipt: answered_by and answer are absent for a note."""
        note = self.admit(self.c, "a", "b", "note")
        obj = self.ok(self.c.sym("b", "receipt", note["label"]))
        self.check_receipt(obj)
        self.assertEqual(
            (obj["record"]["id"], obj["record"]["label"], obj["record"]["author"]),
            (note["id"], note["label"], "a"),
        )
        self.assertEqual(
            obj["admitted"], {"position": note["position"], "at_ms": note["admitted_at_ms"]}
        )

    def test_await(self):
        """Section 6.1 await: {"satisfied", "receipt"}."""
        record = self.admit(self.c, "a", "b")
        self.check_await(
            self.not_yet(
                self.c.sym("a", "await", record["id"], "--until", "presented", "--seconds", 1)
            ),
            False,
        )
        self.present(self.c, "b")
        self.check_await(
            self.ok(self.c.sym("a", "await", record["id"], "--until", "presented", "--seconds", 1)),
            True,
        )

    def test_watch(self):
        """Section 6.1 watch: {"new", "worklist"}."""
        self.check_watch(self.not_yet(self.c.sym("b", "watch", "--seconds", 1)))
        self.admit(self.c, "a", "b")
        self.check_watch(self.ok(self.c.sym("b", "watch", "--seconds", 1)))

    def test_read_record(self):
        """Section 6.1 read RECORD: {"record", "label", "corrected_by", "receipt"}."""
        record = self.admit(self.c, "a", "b")
        self.check_read_record(self.ok(self.c.sym("c", "read", record["id"])))

    def test_read_exchange_and_since(self):
        """Section 6.1 read --exchange and --since: {"items", "next", "more"}."""
        record = self.admit(self.c, "a", "b")
        self.check_read_page(self.ok(self.c.sym("a", "read", "--exchange", record["label"])))
        self.check_read_page(self.ok(self.c.sym("a", "read", "--since", 0)), 0)
        self.check_read_page(
            self.ok(self.c.sym("c", "read", "--since", 0, "--all", "--limit", 64)), 0
        )

    def test_pending(self):
        """Section 6.1 pending: owed_by_me and owed_to_me items."""
        request = self.admit(self.c, "a", "b", "question")
        mine = self.check_pending(self.ok(self.c.sym("a", "pending")))
        self.assertEqual([e["id"] for e in mine["owed_to_me"]], [request["id"]])
        self.assertEqual(mine["owed_to_me"][0]["waiting_on"], ["b"])
        self.assertEqual(mine["owed_to_me"][0]["admitted_at_ms"], request["admitted_at_ms"])
        theirs = self.check_pending(self.ok(self.c.sym("b", "pending")))
        self.assertEqual(
            [(e["id"], e["author"], e["admitted_at_ms"]) for e in theirs["owed_by_me"]],
            [(request["id"], "a", request["admitted_at_ms"])],
        )

    def test_artifact_put_and_get(self):
        """Section 6.1 artifact put: artifact, duplicate; artifact get: artifact, file."""
        self.c.put_outgoing("a", "f.txt", b"file\n")
        put = self.ok(self.c.sym("a", "artifact", "put", "f.txt"))
        self.check_artifact(put["artifact"], b"file\n")
        self.assertEqual(put.get("name"), "f.txt")
        self.assertIsInstance(put["duplicate"], bool)
        got = self.ok(self.c.sym("b", "artifact", "get", put["artifact"]["sha256"]))
        self.check_artifact(got["artifact"], b"file\n")
        self.check_path(got["file"], self.c.work("b", "incoming") / put["artifact"]["sha256"])

    def test_signal(self):
        """Section 8 signal: {"signal": {to, nonce, outcome}}."""
        self.c.set_signal("b", recording_command(self.root / "s.jsonl"))
        self.check_signal(self.ok(self.c.sym("a", "signal", "b")), "b")
