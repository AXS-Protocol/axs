"""G9 reading writes nothing: each command listed in section 9 leaves the head in place."""

from __future__ import annotations

from .harness import ScenarioCase, new_id


class ReadingWritesNothing(ScenarioCase):
    def setUp(self):
        super().setUp()
        c = self.c = self.commons("a", "b", "c")
        self.request = self.admit(c, "a", "b", "request")
        self.take(c, "b", self.request["id"])
        self.result = self.admit(c, "b", "a", "result", causes=[self.request["id"]])
        self.note = self.admit(c, "a", ["b", "c"], "note")
        self.present(c, "b")
        self.question = self.admit(c, "c", "a", "question")
        self.artifact = c.put_artifact("a", "notes.txt", b"some notes\n")
        self.draft = new_id()
        self.killed(c.submit("a", "c", id=self.draft, fault="die_before_commit", raw=True))

    def test_whoami(self):
        """G9: whoami appends no event."""
        obj = self.unchanged(self.c, lambda: self.ok(self.c.sym("a", "whoami")))
        self.check_whoami(obj, self.c, "a", ["b", "c"])
        self.assertEqual((obj["drafts"], obj["owed_to_me"], obj["owed_by_me"]), (1, 0, 1))

    def test_drafts(self):
        """G9: drafts appends no event."""
        obj = self.unchanged(self.c, lambda: self.ok(self.c.sym("a", "drafts")))
        self.assertEqual([d["id"] for d in self.check_drafts(obj)], [self.draft])

    def test_receipt_by_id_and_by_label(self):
        """G9: receipt appends no event."""
        for record in (self.request["id"], self.note["label"]):
            reply = self.unchanged(
                self.c, lambda record=record: self.ok(self.c.sym("c", "receipt", record))
            )
            self.check_receipt(reply)

    def test_await_satisfied_and_at_its_deadline(self):
        """G9, section 6.1: await writes nothing, whether satisfied or not."""
        obj = self.unchanged(
            self.c,
            lambda: self.ok(
                self.c.sym("a", "await", self.request["id"], "--until", "received", "--seconds", 1)
            ),
        )
        self.check_await(obj, True)
        obj = self.unchanged(
            self.c,
            lambda: self.not_yet(
                self.c.sym("a", "await", self.note["id"], "--until", "presented", "--seconds", 1)
            ),
        )
        self.check_await(obj, False)

    def test_watch_at_once_and_at_its_deadline(self):
        """G9, section 6.1: watch writes nothing and presents nothing."""
        obj = self.unchanged(self.c, lambda: self.ok(self.c.sym("c", "watch", "--seconds", 1)))
        self.check_watch(obj)
        self.assertEqual(
            self.c.receipt("a", self.note["id"])["recipients"]["c"]["state"], "admitted"
        )
        obj = self.unchanged(self.c, lambda: self.not_yet(self.c.sym("b", "watch", "--seconds", 1)))
        self.assertEqual((obj["new"], obj["worklist"]), (0, 1))

    def test_read_record(self):
        """G9: read RECORD appends no event."""
        obj = self.unchanged(
            self.c, lambda: self.ok(self.c.sym("c", "read", self.request["label"]))
        )
        self.check_read_record(obj)

    def test_read_exchange(self):
        """G9: read --exchange appends no event."""
        exchange = self.c.read_record("a", self.request["id"])["record"]["exchange"]
        obj = self.unchanged(
            self.c, lambda: self.ok(self.c.sym("c", "read", "--exchange", exchange))
        )
        self.assertEqual(len(self.check_read_page(obj)), 2)

    def test_read_since(self):
        """G9: read --since, with and without --all and --limit, appends no event."""
        for args in (
            ("--since", 0),
            ("--since", 0, "--all"),
            ("--since", 0, "--all", "--limit", 2),
        ):
            obj = self.unchanged(self.c, lambda args=args: self.ok(self.c.sym("c", "read", *args)))
            self.check_read_page(obj, 0)

    def test_pending(self):
        """G9: pending appends no event."""
        obj = self.unchanged(self.c, lambda: self.ok(self.c.sym("a", "pending")))
        self.check_pending(obj)

    def test_status_as_operator_and_as_participant(self):
        """G9: status appends no event, with --commons or with an enrollment."""
        self.check_status(self.unchanged(self.c, lambda: self.ok(self.c.op("status"))), self.c)
        self.check_status(
            self.unchanged(self.c, lambda: self.ok(self.c.sym("b", "status"))), self.c
        )

    def test_audit_as_operator_and_as_participant(self):
        """G9: audit appends no event, with or without --artifacts."""
        for reply in (
            lambda: self.c.op("audit"),
            lambda: self.c.op("audit", "--artifacts"),
            lambda: self.c.sym("c", "audit"),
            lambda: self.c.sym("c", "audit", "--artifacts"),
        ):
            self.check_audit_pass(self.unchanged(self.c, lambda reply=reply: self.ok(reply())))

    def test_worklist_that_presents_nothing_new(self):
        """G9, section 6.1: a worklist reply with no first presentation writes nothing."""
        items = self.unchanged(self.c, lambda: self.check_worklist(self.c.worklist("b"), "b"))
        self.assertEqual([i["record"]["id"] for i in items], [self.note["id"]])
        again = self.unchanged(self.c, lambda: self.c.worklist("b", 64))
        self.assertEqual([i["record"]["id"] for i in again["items"]], [self.note["id"]])
        self.assertEqual(again["remaining"], 0)

    def test_worklist_of_a_participant_with_nothing_addressed(self):
        """G9: an empty worklist reply writes nothing."""
        c = self.commons("x", "y", folder="quiet")
        obj = self.unchanged(c, lambda: c.worklist("x"))
        self.assertEqual((obj["items"], obj["remaining"]), ([], 0))

    def test_artifact_get(self):
        """G9, section 9: artifact get is a read and appends no event."""
        obj = self.unchanged(
            self.c, lambda: self.ok(self.c.sym("c", "artifact", "get", self.artifact["sha256"]))
        )
        self.check_artifact(obj["artifact"], b"some notes\n")
