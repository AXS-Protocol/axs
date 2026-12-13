"""Sections 4.2, 6.1 resubmit: a draft file is read strictly as one record's canonical bytes.

Each scenario writes a draft by hand into the caller's drafts folder and
resubmits it.  A defect is refused (exit status 2), the draft is removed and the
journal head does not move (G8); a canonical, well-formed draft is admitted
with the SHA-256 of the file's bytes as its fingerprint.
"""

from __future__ import annotations

import json

from .harness import ScenarioCase, canonical, new_id, sha256_hex


class HandWrittenDrafts(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.c = self.commons("a", "b")

    def record(self, **changes):
        rid = changes.pop("id", None) or new_id()
        record = {
            "axs": 1,
            "id": rid,
            "author": "a",
            "recipients": ["b"],
            "exchange": rid,
            "kind": "note",
            "body": "written by hand",
            "causes": [],
            "refs": [],
        }
        record.update(changes)
        return record

    def resubmit_refused(self, file_id, data: bytes, code="invalid_record"):
        path = self.c.write_draft("a", file_id, data)
        records = self.c.status()["records"]
        self.refuse(self.c, code, "a", "resubmit", file_id)
        self.assertFalse(path.exists(), "section 6.1: after a refusal the draft is removed")
        self.assertEqual(self.c.drafts("a"), [])
        self.assertEqual(self.c.status()["records"], records)

    def canonical_with(self, record, old: bytes, new: bytes) -> bytes:
        data = canonical(record)
        self.assertEqual(data.count(old), 1, "the plant has one anchor")
        return data.replace(old, new)

    def test_canonical_draft_is_admitted_with_the_files_hash_as_fingerprint(self):
        """Section 4.2: a canonical draft is admitted; its file's SHA-256 is the fingerprint."""
        artifact = self.c.put_artifact("a", "plan.txt", b"the plan\n")
        record = self.record(
            kind="request",
            body="café € by hand",
            refs=[{"sha256": artifact["sha256"], "size": 9}],
        )
        data = canonical(record)
        path = self.c.write_draft("a", record["id"], data)
        drafts = self.check_drafts(self.ok(self.c.sym("a", "drafts")))
        self.assertEqual(
            [(d["id"], d["kind"], d["recipients"], d["bytes"]) for d in drafts],
            [(record["id"], "request", ["b"], len(data))],
        )
        obj = self.ok(self.c.sym("a", "resubmit", record["id"]))
        self.check_admission(obj, "a")
        self.assertIs(obj["duplicate"], False)
        self.assertEqual(obj["record"]["id"], record["id"])
        self.assertEqual(obj["record"]["fingerprint"], sha256_hex(data))
        self.assertEqual(self.c.read_record("b", record["id"])["record"], record)
        self.assertFalse(path.exists(), "Appendix A: removed once its admission is known")

    def test_hand_written_draft_with_a_cause_is_admitted_in_the_causes_exchange(self):
        """Section 4.1: a record with causes carries its causes' exchange, the opening id."""
        opening = self.admit(self.c, "b", "a", "question")
        record = self.record(kind="result", causes=[opening["id"]], exchange=opening["id"])
        self.c.write_draft("a", record["id"], canonical(record))
        obj = self.ok(self.c.sym("a", "resubmit", record["id"]))
        self.assertEqual(obj["record"]["fingerprint"], sha256_hex(canonical(record)))

    def test_extra_white_space_is_refused(self):
        """Section 4.2: bytes that are not canonical (white space) are refused invalid_record."""
        record = self.record()
        self.resubmit_refused(record["id"], canonical(record) + b"\n")
        record = self.record()
        indented = json.dumps(record, sort_keys=True, indent=2, ensure_ascii=False).encode("utf-8")
        self.resubmit_refused(record["id"], indented)

    def test_unsorted_members_are_refused(self):
        """Section 4.2: members not sorted by name are not canonical."""
        record = self.record()
        data = json.dumps(record, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        self.assertNotEqual(data, canonical(record))
        self.resubmit_refused(record["id"], data)

    def test_escape_that_is_not_the_shortest_is_refused(self):
        """Section 4.2: canonical bytes use the shortest string escapes."""
        record = self.record(body="ABC")
        self.resubmit_refused(record["id"], self.canonical_with(record, b'"ABC"', b'"\\u0041BC"'))

    def test_duplicate_member_is_refused(self):
        """Section 4.2: a duplicate member name is refused invalid_record."""
        record = self.record()
        data = self.canonical_with(record, b'"kind":"note"', b'"kind":"note","kind":"note"')
        self.resubmit_refused(record["id"], data)

    def test_non_integer_number_is_refused(self):
        """Section 4.2: a non-integer number is refused invalid_record."""
        record = self.record()
        self.resubmit_refused(record["id"], self.canonical_with(record, b'"axs":1', b'"axs":1.0'))

    def test_nesting_deeper_than_8_is_refused(self):
        """Section 4.2: nesting deeper than 8 is refused invalid_record."""
        record = self.record()
        deep = b'"refs":' + b"[" * 10 + b"]" * 10
        self.resubmit_refused(record["id"], self.canonical_with(record, b'"refs":[]', deep))

    def test_lone_surrogate_and_bytes_that_are_not_utf8_are_refused(self):
        """Sections 4.1, 4.2: a lone surrogate or bytes that are not UTF-8 are invalid_record."""
        record = self.record(body="before after")
        lone = self.canonical_with(record, b'"before after"', b'"before \\ud800 after"')
        self.resubmit_refused(record["id"], lone)
        record = self.record(body="before after")
        raw = self.canonical_with(record, b'"before after"', b'"before \xff after"')
        self.resubmit_refused(record["id"], raw)

    def test_id_other_than_the_file_name_is_refused(self):
        """Section 6.1 resubmit: the draft must be a record with that id."""
        record = self.record()
        self.resubmit_refused(new_id(), canonical(record))

    def test_author_other_than_the_caller_is_refused(self):
        """Section 6.1 resubmit: the draft must be a record by the caller."""
        record = self.record(author="b", recipients=["a"])
        self.resubmit_refused(record["id"], canonical(record))

    def test_causeless_record_with_another_exchange_is_refused(self):
        """Section 4.1: a record without causes carries its own id as exchange."""
        record = self.record(exchange=new_id())
        self.resubmit_refused(record["id"], canonical(record))

    def test_ref_stating_another_size_is_refused_unknown_artifact(self):
        """Section 4.1: a ref stating another size than the stored one is unknown_artifact."""
        artifact = self.c.put_artifact("a", "sized.txt", b"twelve bytes")
        record = self.record(refs=[{"sha256": artifact["sha256"], "size": 13}])
        self.resubmit_refused(record["id"], canonical(record), code="unknown_artifact")
