"""read (section 6.1): one record with its receipt, one exchange, and paging with --since."""

from __future__ import annotations

from .harness import READ_MAX, ScenarioCase, new_id


class ReadRecord(ScenarioCase):
    def test_read_body_is_the_exact_input_and_only_on_success(self):
        c = self.commons("a", "b")
        data = ("Résumé\r\n" * 6000).encode()
        self.assertEqual(len(data), 60000)
        record = self.admit(c, "a", "b", body_stdin=data)
        head = c.head()
        reply = c.sym("b", "read", record["label"], "--body", raw=True)
        self.assertEqual(reply.status, 0, reply.describe())
        self.assertEqual(reply.out, data)
        self.assertEqual(c.head(), head)
        self.refuse(c, "not_presented", "b", "receive", record["id"])
        self.refuse(c, "unknown_record", "b", "read", "a-99", "--body")
        self.usage(c.sym("b", "read", "--since", 0, "--body"))
        self.usage(c.sym("b", "read", "--exchange", record["label"], "--body"))

    def test_one_record_with_its_receipt(self):
        """Section 6.1 read RECORD: the record, its label, corrected_by and its receipt."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b", "question", body="where is the log?")
        self.present(c, "b")
        obj = self.check_read_record(c.read_record("a", record["id"]))
        self.assertEqual(obj["label"], record["label"])
        self.assertEqual(obj["record"]["body"], "where is the log?")
        self.assertEqual(obj["record"]["author"], "a")
        self.assertEqual(obj["receipt"]["record"]["fingerprint"], record["fingerprint"])
        self.assertEqual(obj["receipt"]["recipients"]["b"]["state"], "presented")
        receipt = dict(c.receipt("a", record["id"]))
        receipt.pop("ok")
        self.assertEqual(obj["receipt"], receipt)

    def test_any_participant_may_read_any_record(self):
        """Section 2: every enrolled participant may read everything; addressing is not access."""
        c = self.commons("a", "b", "outsider")
        record = self.admit(c, "a", "b", body="not for the outsider's attention")
        obj = self.check_read_record(c.read_record("outsider", record["id"]))
        self.assertEqual(obj["record"]["body"], "not for the outsider's attention")
        self.check_receipt(c.receipt("outsider", record["label"]))
        self.assertEqual(c.whoami("outsider")["worklist"], 0)

    def test_unknown_record_is_refused_unknown_record(self):
        """Section 6.1: read of no admitted record is refused unknown_record."""
        c = self.commons("a", "b")
        self.refuse(c, "unknown_record", "a", "read", new_id())
        self.refuse(c, "unknown_record", "a", "read", "a-1")


class ReadExchange(ScenarioCase):
    def ids(self, items):
        return [item["record"]["id"] for item in items]

    def test_exchange_of_any_member_record_by_id_or_label(self):
        """Section 6.1 read --exchange RECORD: RECORD's exchange, in admission order."""
        c = self.commons("a", "b", "c")
        opening = self.admit(c, "a", "b", "request")
        self.admit(c, "c", "a", "note")
        answer = self.admit(c, "b", "a", "result", causes=[opening["id"]])
        follow = self.admit(c, "c", "b", "note", causes=[answer["id"]])
        expected = [opening["id"], answer["id"], follow["id"]]
        for selector in (opening["id"], opening["label"], answer["id"], follow["label"]):
            with self.subTest(selector=selector):
                obj = c.read_exchange("c", selector)
                items = self.check_read_page(obj)
                self.assertEqual(self.ids(items), expected)
                self.assertIs(obj["more"], False)
                self.assertEqual(obj["next"], follow["position"])
                for item in items:
                    self.assertEqual(item["record"]["exchange"], opening["id"])

    def test_paging_one_exchange_past_64_records(self):
        """Section 6.1 read --exchange --since: next and more page through one exchange."""
        c = self.commons("a", "b", "c")
        opening = self.admit(c, "a", "b")
        inside = c.admit_many("b", "a", READ_MAX + 2, causes=[opening["id"]])
        outside = [self.admit(c, "c", "a") for _ in range(2)]
        expected = [opening["id"]] + [r["id"] for r in inside]
        self.assertEqual(len(expected), READ_MAX + 3)

        first = self.ok(c.sym("c", "read", "--exchange", opening["label"]))
        page = self.check_read_page(first)
        self.assertEqual(self.ids(page), expected[:READ_MAX])
        self.assertIs(first["more"], True)
        self.assertEqual(first["next"], page[-1]["position"])
        args = ("read", "--exchange", opening["id"], "--since", first["next"])
        second = self.ok(c.sym("c", *args))
        self.assertEqual(self.ids(self.check_read_page(second, first["next"])), expected[READ_MAX:])
        self.assertIs(second["more"], False)
        for item in second["items"]:
            self.assertNotIn(item["record"]["id"], [r["id"] for r in outside])
        last = self.ok(c.sym("c", "read", "--exchange", opening["id"], "--since", second["next"]))
        self.assertEqual(self.check_read_page(last, second["next"]), [])
        self.assertIs(last["more"], False)

    def test_exchange_with_limit(self):
        """Section 6.1 read --exchange RECORD --limit N: at most N records, then more."""
        c = self.commons("a", "b")
        opening = self.admit(c, "a", "b")
        replies = [self.admit(c, "b", "a", causes=[opening["id"]]) for _ in range(4)]
        obj = self.ok(c.sym("a", "read", "--exchange", opening["id"], "--limit", 2))
        self.assertEqual(self.ids(self.check_read_page(obj)), [opening["id"], replies[0]["id"]])
        self.assertIs(obj["more"], True)
        rest = self.ok(
            c.sym("a", "read", "--exchange", opening["id"], "--since", obj["next"], "--limit", 2)
        )
        self.assertEqual(
            self.ids(self.check_read_page(rest, obj["next"])), [r["id"] for r in replies[1:3]]
        )
        self.assertIs(rest["more"], True)

    def test_unknown_record_is_refused_unknown_record(self):
        """Section 6.1: an exchange is named by one of its records; none here is unknown_record."""
        c = self.commons("a", "b")
        opening = self.admit(c, "a", "b")
        for selector in ("a-7", new_id(), opening["id"].upper()):
            with self.subTest(selector=selector):
                self.refuse(c, "unknown_record", "a", "read", "--exchange", selector)


class ReadSince(ScenarioCase):
    def ids(self, items):
        return [item["record"]["id"] for item in items]

    def test_find_a_ruling_by_all_four_filters(self):
        c = self.commons("a", "b", "c")
        self.admit(c, "a", "b", "finding", body="First decision")
        hit = self.admit(c, "a", "b", "finding", "Final decision", extra=["--subject", "Résumé"])
        tail = self.admit(c, "a", "b", "note", "Final decision", extra=["--subject", "Résumé"])
        query = [
            "--author",
            "a",
            "--kind",
            "finding",
            "--subject-contains",
            "RéS",
            "--text",
            "DECISION",
        ]
        head = c.head()
        mine = self.ok(c.sym("c", "read", "--since", 0, *query))
        self.assertEqual((mine["items"], mine["next"], mine["more"]), ([], 0, False))
        page = self.ok(c.sym("c", "read", "--since", 0, "--all", *query, "--limit", 1))
        self.assertEqual(self.ids(page["items"]), [hit["id"]])
        self.assertEqual((page["next"], page["more"]), (hit["position"], True))
        rest = self.ok(c.sym("c", "read", "--since", page["next"], "--all", *query))
        self.assertEqual((rest["items"], rest["next"], rest["more"]), ([], tail["position"], False))
        self.assertEqual(c.head(), head)

    def test_default_limit_is_64_and_differs_from_63(self):
        """Section 6.1: omitted --limit equals 64, distinct from explicit 63."""
        c = self.commons("a", "b")
        records = [self.admit(c, "a", "b", body=f"record-{n}") for n in range(65)]

        def page(count, limit=None):
            obj = self.unchanged(c, lambda: c.read_since("a", 0, limit=limit))
            items = self.check_read_page(obj, 0)
            self.assertEqual(len(items), count, f"read limit {limit!r}")
            self.assertEqual(self.ids(items), [record["id"] for record in records[:count]])
            self.assertIs(obj["more"], True)
            return obj

        default = page(64)
        page(63, limit=63)
        self.assertEqual(default, page(64, limit=64))

    def test_paging_across_more_than_64_records(self):
        """Section 6.1, 12, Appendix A: at most 64 a reply; next and more page through the rest."""
        c = self.commons("a", "b", "c", "d")
        to_b = c.admit_many("a", "b", READ_MAX + 2)
        to_d = [self.admit(c, "c", "d") for _ in range(3)]
        every = sorted(to_b + to_d, key=lambda r: r["position"])

        first = c.read_since("d", 0, every=True)
        page = self.check_read_page(first, 0)
        self.assertEqual(self.ids(page), [r["id"] for r in every[:READ_MAX]])
        self.assertIs(first["more"], True)
        second = c.read_since("d", first["next"], every=True)
        page = self.check_read_page(second, first["next"])
        self.assertEqual(self.ids(page), [r["id"] for r in every[READ_MAX:]])
        self.assertIs(second["more"], False)
        last = c.read_since("d", second["next"], every=True)
        self.assertEqual(self.check_read_page(last, second["next"]), [])
        self.assertIs(last["more"], False)

    def test_without_all_only_records_the_caller_wrote_or_was_sent(self):
        """Section 6.1: without --all, --since returns the caller's own and addressed records."""
        c = self.commons("a", "b", "c", "d")
        to_b = c.admit_many("a", "b", READ_MAX + 2)
        to_d = [self.admit(c, "c", "d") for _ in range(2)]
        by_d = self.admit(c, "d", "a")

        first = c.read_since("b", 0)
        page = self.check_read_page(first, 0)
        self.assertEqual(self.ids(page), [r["id"] for r in to_b[:READ_MAX]])
        self.assertIs(first["more"], True)
        second = c.read_since("b", first["next"])
        self.assertEqual(
            self.ids(self.check_read_page(second, first["next"])),
            [r["id"] for r in to_b[READ_MAX:]],
        )
        self.assertIs(second["more"], False)

        mine = c.read_since("d", 0)
        self.assertEqual(
            self.ids(self.check_read_page(mine, 0)), [r["id"] for r in to_d] + [by_d["id"]]
        )
        self.assertIs(mine["more"], False)
        everything = c.read_since("d", 0, every=True)
        self.assertEqual(len(everything["items"]), READ_MAX)
        self.assertIs(everything["more"], True)

    def test_since_excludes_the_given_position_and_limit_cuts_the_page(self):
        """Section 6.1: records admitted after POSITION; --limit N caps the reply."""
        c = self.commons("a", "b")
        records = [self.admit(c, "a", "b") for _ in range(6)]
        obj = c.read_since("b", records[1]["position"])
        self.assertEqual(
            self.ids(self.check_read_page(obj, records[1]["position"])),
            [r["id"] for r in records[2:]],
        )
        limited = c.read_since("b", 0, limit=4)
        self.assertEqual(self.ids(self.check_read_page(limited, 0)), [r["id"] for r in records[:4]])
        self.assertIs(limited["more"], True)
        self.assertEqual(limited["next"], records[3]["position"])
        rest = c.read_since("b", limited["next"], limit=4)
        self.assertEqual(
            self.ids(self.check_read_page(rest, limited["next"])), [r["id"] for r in records[4:]]
        )
        self.assertIs(rest["more"], False)

    def test_since_the_head_returns_nothing_and_next_is_the_position_given(self):
        """Appendix A: next is POSITION when no record is returned."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        head = c.head()[0]
        obj = c.read_since("a", head, every=True)
        self.assertEqual(self.check_read_page(obj, head), [])
        self.assertEqual((obj["next"], obj["more"]), (head, False))

    def test_items_carry_the_admission(self):
        """Section 6.1 read: items carry record, label, position, admitted_at_ms, corrected_by."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b", "finding", body="disk is full")
        item = self.check_read_page(c.read_since("b", 0), 0)[0]
        self.assertEqual(
            (item["label"], item["position"], item["admitted_at_ms"], item["corrected_by"]),
            (record["label"], record["position"], record["admitted_at_ms"], []),
        )
        self.assertEqual(item["record"]["body"], "disk is full")
