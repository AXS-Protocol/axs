"""G11 bounded, and the record's form (section 4.1): body, recipients, causes, refs, id."""

from __future__ import annotations

from .harness import BODY_MAX, CAUSES_MAX, RECIPIENTS_MAX, REFS_MAX, ScenarioCase, new_id

EURO = "€"  # three bytes in UTF-8
FACE = "\U0001f600"  # four bytes in UTF-8


class Body(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.c = self.commons("a", "b")

    def admitted_body(self, body):
        record = self.admit(self.c, "a", "b", body=body)
        return self.c.read_record("b", record["id"])["record"]["body"]

    def test_body_of_exactly_65536_bytes_is_admitted(self):
        """G11, section 4.1: a body of 65,536 bytes is admitted whole."""
        body = "x" * BODY_MAX
        self.assertEqual(self.admitted_body(body), body)

    def test_body_of_65537_bytes_is_refused(self):
        """G11: one byte over the body limit is refused invalid_record, never queued."""
        self.refuse_submit(self.c, "invalid_record", "a", "b", body="x" * (BODY_MAX + 1))
        self.assertEqual(self.c.whoami("b")["worklist"], 0)

    def test_multibyte_characters_at_the_limit_count_in_bytes(self):
        """Section 4.1: the limit is 65,536 bytes of UTF-8, not characters."""
        fits = [
            "x" * (BODY_MAX - 3) + EURO,
            "x" * (BODY_MAX - 4) + FACE,
            EURO * (BODY_MAX // 3) + "x" * (BODY_MAX % 3),
        ]
        for body in fits:
            with self.subTest(characters=len(body)):
                self.assertEqual(len(body.encode("utf-8")), BODY_MAX)
                self.assertEqual(self.admitted_body(body), body)
        over = [
            "x" * (BODY_MAX - 2) + EURO,
            "x" * (BODY_MAX - 3) + FACE,
            EURO * (BODY_MAX // 3 + 1),
        ]
        for body in over:
            with self.subTest(characters=len(body)):
                self.assertGreater(len(body.encode("utf-8")), BODY_MAX)
                self.assertLessEqual(
                    len(body), BODY_MAX, "few enough characters to pass a character count"
                )
                self.refuse_submit(self.c, "invalid_record", "a", "b", body=body)

    def test_page_stops_before_presenting_the_next_body(self):
        c = self.c
        data = [("é" * 32768).encode(), b"x" * 65536, b"y" * 65536, b"z" * 65536, b"!"]
        rows = [self.admit(c, "a", "b", body_stdin=body) for body in data]
        page = c.worklist("b", 64)
        self.assertEqual([item["record"]["body"].encode() for item in page["items"]], data[:4])
        self.assertEqual(page["remaining"], 1)
        last = rows[-1]["label"]
        self.refuse(c, "not_presented", "b", "receive", last)
        listing = c.read_since("b", 0)
        self.assertEqual((listing["next"], listing["more"]), (rows[3]["position"], True))
        rest = c.read_since("b", listing["next"])
        self.assertEqual([item["label"] for item in rest["items"]], [last])
        self.assertFalse(rest["more"])
        c.receive("b", *(row["label"] for row in rows[:4]))
        self.assertEqual(c.worklist("b")["items"][0]["label"], last)

    def test_blank_and_empty_bodies_are_refused(self):
        """Section 4.1: the body is not blank and is at least one byte."""
        for body in ("", " ", "   \n\t  ", "\r\n"):
            with self.subTest(body=body):
                self.refuse_submit(self.c, "invalid_record", "a", "b", body=body)

    def test_body_with_nul_is_refused(self):
        """Section 4.1: no NUL in the body, whether it comes from standard input or from a file."""
        self.refuse_submit(self.c, "invalid_record", "a", "b", body_stdin=b"before\x00after")
        self.c.put_outgoing("a", "nul.txt", b"before\x00after")
        self.refuse_submit(self.c, "invalid_record", "a", "b", body_file="nul.txt")

    def test_body_that_is_not_utf8_is_refused(self):
        """Section 4.1: a body that is not well-formed UTF-8 is refused invalid_record."""
        self.refuse_submit(self.c, "invalid_record", "a", "b", body=b"caf\xe9 latin-1")
        self.refuse_submit(self.c, "invalid_record", "a", "b", body_stdin=b"\xff\xfe broken")
        self.c.put_outgoing("a", "bad.txt", b"half \xe2\x82 a euro")
        self.refuse_submit(self.c, "invalid_record", "a", "b", body_file="bad.txt")

    def test_body_keeps_its_white_space_and_control_characters(self):
        """Section 4.1: a body that is not blank is kept byte for byte."""
        for body in (
            "  padded  ",
            "\nline one\r\nline two\n",
            "tab\there",
            "bell \x07 escape \x1b",
        ):
            with self.subTest(body=body):
                self.assertEqual(self.admitted_body(body), body)

    def test_three_ways_to_give_a_body_make_the_same_record(self):
        """Section 6.1 submit: --body, --body-file and --body-stdin give identical bytes."""
        text = "line one\nline two " + EURO + "\n"
        rid = new_id()
        first = self.ok(self.c.submit("a", "b", body=text, id=rid))
        self.assertIs(first["duplicate"], False)
        self.c.put_outgoing("a", "body.txt", text.encode("utf-8"))
        by_file = self.ok(self.c.submit("a", "b", body_file="body.txt", id=rid))
        by_stdin = self.ok(self.c.submit("a", "b", body_stdin=text.encode("utf-8"), id=rid))
        self.assertIs(by_file["duplicate"], True)
        self.assertIs(by_stdin["duplicate"], True)
        self.assertEqual(by_file["record"], first["record"])
        self.assertEqual(by_stdin["record"], first["record"])
        self.assertEqual(self.c.read_record("b", rid)["record"]["body"], text)

    def test_body_from_standard_input_is_read_to_its_end(self):
        """Appendix A: --body-stdin reads standard input to its end, trailing newline included."""
        record = self.admit(self.c, "a", "b", body_stdin=b"from standard input\n")
        self.assertEqual(
            self.c.read_record("b", record["id"])["record"]["body"], "from standard input\n"
        )

    def test_body_file_is_read_from_the_outgoing_folder_only(self):
        """Appendix A: --body-file NAME reads work/<caller>/outgoing/NAME, nothing else."""
        (self.root / "here.txt").write_text("in the working folder", encoding="utf-8")
        self.refuse_submit(self.c, "unknown_file", "a", "b", body_file="here.txt")
        self.c.put_outgoing("b", "theirs.txt", b"in b's outgoing folder")
        self.refuse_submit(self.c, "unknown_file", "a", "b", body_file="theirs.txt")
        self.c.put_outgoing("a", "mine.txt", b"in a's outgoing folder")
        record = self.admit(self.c, "a", "b", body_file="mine.txt")
        self.assertEqual(
            self.c.read_record("b", record["id"])["record"]["body"], "in a's outgoing folder"
        )


class Recipients(ScenarioCase):
    def test_sixteen_recipients_are_admitted_and_seventeen_refused(self):
        """G11, section 4.1: 1 to 16 recipients."""
        names = [f"r{n:02d}" for n in range(1, RECIPIENTS_MAX + 2)]
        c = self.commons("a", *names)
        record = self.admit(c, "a", names[:RECIPIENTS_MAX])
        self.assertEqual(
            c.read_record("a", record["id"])["record"]["recipients"], names[:RECIPIENTS_MAX]
        )
        self.refuse_submit(c, "invalid_record", "a", names)
        self.assertEqual(c.whoami(names[-1])["worklist"], 0)

    def test_duplicate_recipients_are_refused(self):
        """Section 4.1: recipients are distinct names."""
        c = self.commons("a", "b", "c")
        self.refuse_submit(c, "invalid_record", "a", ["b", "b"])
        self.refuse_submit(c, "invalid_record", "a", ["b", "c", "b"])

    def test_recipients_given_out_of_order_are_admitted_in_ascending_order(self):
        """Section 4.1: the record's recipients are in ascending order whatever order --to gave."""
        c = self.commons("a", "b", "c", "d")
        record = self.admit(c, "a", ["d", "b", "c"])
        stored = c.read_record("a", record["id"])["record"]
        self.assertEqual(stored["recipients"], ["b", "c", "d"])
        rid = new_id()
        first = self.ok(c.submit("a", ["c", "b"], body="same", id=rid))
        again = self.ok(c.submit("a", ["b", "c"], body="same", id=rid))
        self.assertIs(again["duplicate"], True, "the order of --to does not change the bytes")
        self.assertEqual(again["record"], first["record"])


class CausesAndRefs(ScenarioCase):
    def test_seventeen_causes_are_refused(self):
        """G11, section 4.1: at most 16 causes."""
        c = self.commons("a", "b")
        opening = self.admit(c, "a", "b")
        others = [self.admit(c, "a", "b", causes=[opening["id"]]) for _ in range(CAUSES_MAX)]
        causes = [opening["id"]] + [r["id"] for r in others]
        self.assertEqual(len(causes), CAUSES_MAX + 1)
        self.refuse_submit(c, "invalid_record", "b", "a", causes=causes)
        self.admit(c, "b", "a", causes=causes[:CAUSES_MAX])

    def test_duplicate_causes_are_refused(self):
        """Section 4.1: causes are distinct record ids."""
        c = self.commons("a", "b")
        opening = self.admit(c, "a", "b")
        self.refuse_submit(c, "invalid_record", "b", "a", causes=[opening["id"], opening["id"]])

    def test_eight_refs_are_admitted_and_nine_refused(self):
        """G11, section 4.1: 0 to 8 refs."""
        c = self.commons("a", "b")
        digests = [
            c.put_artifact("a", f"part-{n}.txt", f"part {n}\n".encode())["sha256"]
            for n in range(REFS_MAX + 1)
        ]
        self.refuse_submit(c, "invalid_record", "a", "b", refs=digests)
        record = self.admit(c, "a", "b", refs=digests[:REFS_MAX])
        refs = c.read_record("b", record["id"])["record"]["refs"]
        self.assertEqual(sorted(r["sha256"] for r in refs), sorted(digests[:REFS_MAX]))
        self.assertEqual({r["size"] for r in refs}, {len(b"part 0\n")})

    def test_duplicate_refs_are_refused(self):
        """Section 4.1: refs have distinct digests."""
        c = self.commons("a", "b")
        digest = c.put_artifact("a", "once.txt", b"once\n")["sha256"]
        self.refuse_submit(c, "invalid_record", "a", "b", refs=[digest, digest])

    def test_empty_lists_are_written_as_empty_arrays(self):
        """Section 4.1: every member is always present; an empty list is written []."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        stored = c.read_record("b", record["id"])["record"]
        self.check_record(stored)
        self.assertEqual((stored["causes"], stored["refs"]), ([], []))


class Kind(ScenarioCase):
    def test_kind_outside_the_six_is_refused_invalid_record(self):
        """Section 4.1: the kind is one of the six kinds."""
        c = self.commons("a", "b")
        for kind in ("task", "Request", "notice"):
            with self.subTest(kind=kind):
                self.refuse_submit(c, "invalid_record", "a", "b", kind)


class Id(ScenarioCase):
    def test_submit_normalizes_hexadecimal_case_before_drafting(self):
        c = self.commons("a", "b")
        rid = "ABCDEFab-0123-4567-89AB-01234567CDEF"
        first = self.admit(c, "a", "b", body="one", id=rid)
        self.assertEqual(first["id"], rid.lower())
        repeated = self.ok(c.submit("a", "b", body="one", id=rid.lower()))
        self.assertTrue(repeated["duplicate"])
        self.assertEqual(repeated["record"], first)
        self.assertEqual(repeated["recipients"], ["b"])
        self.assertEqual(c.drafts("a"), [])

    def test_id_not_in_uuid_form_is_refused_invalid_record(self):
        c = self.commons("a", "b")
        for rid in (
            "G" + new_id()[1:],
            "not-a-uuid",
            new_id().replace("-", ""),
            "{" + new_id() + "}",
        ):
            with self.subTest(id=rid):
                self.refuse_submit(c, "invalid_record", "a", "b", id=rid)
        self.assertEqual(c.drafts("a"), [])


class Subject(ScenarioCase):
    def test_subject_is_optional_and_counted_in_characters(self):
        c = self.commons("a", "b")
        plain = self.admit(c, "a", "b")
        title = "é" * 120
        extra = ["--subject", title]
        row = self.admit(c, "a", "b", body="work", extra=extra)
        page = self.check_worklist(c.worklist("b"), "b")
        self.assertNotIn("subject", page[0]["record"])
        self.assertNotIn("subject", self.ok(c.sym("a", "receipt", plain["id"]))["record"])
        self.assertEqual(page[1]["record"]["subject"], title)
        self.assertEqual(c.read_record("b", row["label"])["record"]["subject"], title)
        self.assertEqual(self.ok(c.sym("a", "receipt", row["id"]))["record"]["subject"], title)
        self.refuse_submit(c, "id_conflict", "a", "b", body="work", id=row["id"])
        self.check_audit_pass(self.ok(c.op("audit")))

    def test_blank_multiline_and_long_subjects_are_refused(self):
        c = self.commons("a", "b")
        for value in ("", "  ", "a\nb", "a\tb", "a\x7fb", "é" * 121, b"bad\xff"):
            with self.subTest(value=value):
                self.refuse_submit(c, "invalid_record", "a", "b", extra=["--subject", value])
