import unittest

from .support import Commons, run_axs


class SubmitAndRead(unittest.TestCase):
    """Submit records and read by label, exchange and journal position."""

    def setUp(self) -> None:
        self.c = Commons(self, "alice", "bob", "carol")

    def test_note_reports_only_its_authors_open_causes_in_admission_order(self) -> None:
        c = self.c
        first = c.submit("alice", "bob,carol", "request")
        second = c.submit("alice", "bob", "question", "Why?", "--cause", first["label"])
        other = c.submit("alice", "carol", "request", "Else?", "--cause", first["label"])
        args = (
            "submit",
            "--id",
            "61de0b98-513a-4911-af01-d0a4156f4171",
            "--kind",
            "note",
            "--to",
            "alice",
            "--body",
            "Working",
            "--cause",
            other["id"],
            "--cause",
            second["label"],
            "--cause",
            first["id"],
        )
        reply = c.ok_as("bob", *args)
        self.assertEqual(reply["still_owed"], [first["label"], second["label"]])
        retry = c.ok_as("bob", *args)
        self.assertTrue(retry["duplicate"])
        self.assertEqual(retry["still_owed"], reply["still_owed"])
        c.submit("bob", "alice", "result", "Done", "--cause", first["id"])
        self.assertEqual(c.ok_as("bob", *args)["still_owed"], [second["label"]])
        c.submit("bob", "alice", "result", "Done", "--cause", second["id"])
        self.assertNotIn("still_owed", c.ok_as("bob", *args))

    def test_corrected_by(self) -> None:
        c = self.c
        first = c.submit("alice", "bob", "finding", "The build is red.")
        c.submit("alice", "bob", "correction", "It was green.", "--cause", "alice-1")
        c.submit("bob", "alice", "note", "Noted.", "--cause", "alice-1")
        self.assertEqual(c.ok_as("bob", "read", first["id"])["corrected_by"], ["alice-2"])
        items = c.ok_as("bob", "read", "--exchange", "alice-2")["items"]
        self.assertEqual([item["label"] for item in items], ["alice-1", "alice-2", "bob-1"])
        self.assertEqual(items[0]["corrected_by"], ["alice-2"])

    def test_filter_search_crosses_a_batch_and_folds_only_ascii(self) -> None:
        c = self.c
        for _ in range(64):
            c.submit("alice", "bob", "note", "match without a subject")
        hit = c.submit("alice", "bob", "finding", "ÉCHO", "--subject", "Launch")
        read = ("read", "--since", "0", "--limit", "1")
        page = c.ok_as("bob", *read, "--text", "Éch", "--subject-contains", "UNcH")
        self.assertEqual([i["label"] for i in page["items"]], [hit["label"]])
        self.assertEqual((page["next"], page["more"]), (hit["position"], False))
        for option, value in (
            ("--text", "écho"),
            ("--author", "ali"),
            ("--subject-contains", "absent"),
        ):
            empty = c.ok_as("bob", *read, option, value)
            self.assertEqual(empty["items"], [])
            self.assertEqual(empty["next"], hit["position"])

    def test_read_filters_require_valid_arguments_and_since(self) -> None:
        c = self.c
        for option, value in (
            ("--author", "A"),
            ("--kind", "Note"),
            ("--text", ""),
            ("--subject-contains", ""),
        ):
            c.refused_as("alice", "invalid_argument", "read", "--since", "0", option, value)
            for form in (("alice-1",), ("--exchange", "alice-1", "--since", "0")):
                self.assertEqual(c.as_("alice", "read", *form, option, value).exit_status(), 64)
        self.assertEqual(
            c.as_("alice", "read", "--since", "0", "--text", "a", "--text", "b").exit_status(), 64
        )

    def test_overflow_record_starts_the_next_page(self) -> None:
        c = self.c
        opening = c.submit("alice", "bob", "note", "x" * 60000)
        for _ in range(4):
            c.submit("alice", "bob", "note", "x" * 60000, "--cause", opening["id"])
        for mode in ((), ("--all", "--text", "X"), ("--exchange", opening["label"])):
            first = c.ok_as("bob", "read", "--since", "0", *mode)
            self.assertEqual(len(first["items"]), 4)
            self.assertTrue(first["more"])
            self.assertEqual(first["next"], first["items"][-1]["position"])
            last = c.ok_as("bob", "read", "--since", str(first["next"]), *mode)
            self.assertEqual([item["label"] for item in last["items"]], ["alice-5"])
            self.assertFalse(last["more"])

    def test_read_since_and_paging(self) -> None:
        c = self.c
        for number in range(3):
            c.submit("alice", "bob", "note", f"to bob {number}")
        c.submit("bob", "carol", "note", "between them")
        mine = c.ok_as("alice", "read", "--since", "0")
        self.assertEqual(
            [item["label"] for item in mine["items"]], ["alice-1", "alice-2", "alice-3"]
        )
        self.assertFalse(mine["more"])
        page = c.ok_as("alice", "read", "--since", "0", "--all", "--limit", "2")
        self.assertEqual([item["label"] for item in page["items"]], ["alice-1", "alice-2"])
        self.assertTrue(page["more"])
        rest = c.ok_as("alice", "read", "--since", str(page["next"]), "--all")
        self.assertEqual([item["label"] for item in rest["items"]], ["alice-3", "bob-1"])
        self.assertFalse(rest["more"])
        empty = c.ok_as("alice", "read", "--since", "999")
        self.assertEqual(empty["items"], [])
        self.assertEqual(empty["next"], 999)

    def test_duplicate_and_conflict_by_id(self) -> None:
        c = self.c
        record_id = "6a6b6c6d-1111-4222-8333-444455556666"
        first = c.submit("alice", "bob", "note", "same", "--id", record_id)
        head = c.head()
        again = c.ok_as(
            "alice", "submit", "--to", "bob", "--kind", "note", "--body", "same", "--id", record_id
        )
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["record"], first)
        self.assertEqual(c.head(), head)
        c.refused_as(
            "alice",
            "id_conflict",
            "submit",
            "--to",
            "bob",
            "--kind",
            "note",
            "--body",
            "other",
            "--id",
            record_id,
        )
        c.refused_as(
            "bob",
            "id_conflict",
            "submit",
            "--to",
            "alice",
            "--kind",
            "note",
            "--body",
            "same",
            "--id",
            record_id,
        )


class ArgumentBytes(unittest.TestCase):
    def test_undecodable_record_references(self) -> None:
        c = Commons(self, "alice", "bob")
        for args in (("read", b"\xff"), ("read", "--exchange", b"\xff")):
            self.check_bytes(c, "unknown_record", *args)
        self.check_submit(c, "unknown_cause", ["--cause", b"\xff"])

    def test_repeated_undecodable_cause_is_a_logged_form_refusal(self) -> None:
        c = Commons(self, "alice", "bob")
        self.check_submit(c, "invalid_record", ["--cause", b"\xff", "--cause", b"\xff"])
        self.assertEqual(c.query("SELECT code FROM refusals"), [("invalid_record",)])

    def test_undecodable_id(self) -> None:
        self.check_submit(Commons(self, "alice", "bob"), "invalid_record", [], uid=b"\xff")

    def test_undecodable_recipient(self) -> None:
        self.check_submit(Commons(self, "alice", "bob"), "invalid_record", [], recipient=b"\xff")

    def check_submit(
        self, c, code, extra, *, uid="42424242-1111-4222-8333-444455556666", recipient="bob"
    ):
        self.check_bytes(
            c,
            code,
            "submit",
            "--id",
            uid,
            "--kind",
            "note",
            "--to",
            recipient,
            "--body",
            "x",
            *extra,
        )

    def check_bytes(self, c, code, *args):
        before = c.head()
        status, doc, _ = run_axs([*args, "--enrollment", c.enrollment("alice")])
        self.assertEqual(status, 2, doc)
        self.assertEqual(doc["refusal"]["code"], code)
        self.assertEqual(c.head(), before)
