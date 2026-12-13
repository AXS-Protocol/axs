"""The record's form (section 4.1) at every limit, and its canonical bytes."""

from __future__ import annotations

import dataclasses
import json
import unittest

from axs.record import FormError, Record, Ref, form_problem, record_from_bytes, record_from_json

ID = "0b1e2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
EXCHANGE = "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f"
CAUSE = "2d3e4f5a-6b7c-4d8e-9f0a-1b2c3d4e5f6a"
DIGEST = "a" * 64


def record(**changes: object) -> Record:
    """Return a valid record with some members changed."""
    base = Record(
        id=ID,
        author="alice",
        recipients=("bob",),
        exchange=ID,
        kind="note",
        body="hello",
        causes=(),
        refs=(),
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


def uuid_number(number: int) -> str:
    """Return a distinct lower-case UUID for each number."""
    return f"00000000-0000-4000-8000-{number:012d}"


def names(count: int) -> tuple[str, ...]:
    """Return ``count`` distinct names in ascending order."""
    return tuple(f"s{number:02d}" for number in range(count))


class Form(unittest.TestCase):
    """form_problem names the first member at fault, at every limit."""

    def test_ref_size_must_be_a_canonical_nonnegative_integer(self) -> None:
        self.assert_valid(record(refs=(Ref(DIGEST, 2**53 - 1),)))
        for size in (True, False, 2**53):
            with self.subTest(size=size):
                self.assertIsNotNone(form_problem(record(refs=(Ref(DIGEST, size),))))

    def assert_valid(self, value: Record) -> None:
        self.assertIsNone(form_problem(value))
        self.assertEqual(record_from_bytes(value.canonical_bytes()), value)

    def assert_invalid(self, value: Record, member: str) -> None:
        problem = form_problem(value)
        self.assertIsNotNone(problem)
        self.assertIn(f"Member {member}", str(problem))

    def test_valid_record_round_trips(self) -> None:
        self.assert_valid(
            record(causes=(CAUSE,), refs=(Ref(DIGEST, 3),), kind="result", exchange=EXCHANGE)
        )

    def test_id_and_exchange(self) -> None:
        self.assert_invalid(record(id=ID.upper(), exchange=ID.upper()), "id")
        self.assert_invalid(record(id="builder-1"), "id")
        self.assert_invalid(record(exchange=EXCHANGE[:-1], causes=(CAUSE,)), "exchange")

    def test_a_record_without_causes_opens_its_own_exchange(self) -> None:
        self.assert_invalid(record(exchange=EXCHANGE), "exchange")
        self.assert_valid(record(exchange=ID))
        self.assert_valid(record(exchange=EXCHANGE, causes=(CAUSE,)))
        self.assert_valid(record(exchange=CAUSE, causes=(CAUSE,)))

    def test_author(self) -> None:
        for author in ("Alice", "operator", "commons", "1abc", "a" * 33, ""):
            with self.subTest(author=author):
                self.assert_invalid(record(author=author), "author")
        self.assert_valid(record(author="a" * 32, recipients=("bob",)))

    def test_recipients_at_their_limits(self) -> None:
        self.assert_valid(record(author="zz", recipients=names(1)))
        self.assert_valid(record(author="zz", recipients=names(16)))
        self.assert_invalid(record(author="zz", recipients=()), "recipients")
        self.assert_invalid(record(author="zz", recipients=names(17)), "recipients")
        self.assert_invalid(record(recipients=("bob", "bob")), "recipients")
        self.assert_invalid(record(recipients=("carol", "bob")), "recipients")
        self.assert_invalid(record(recipients=("Bob",)), "recipients")
        self.assert_invalid(record(recipients=("operator",)), "recipients")

    def test_body_at_its_limits(self) -> None:
        self.assert_valid(record(body="x"))
        self.assert_valid(record(body="x" * 65536))
        self.assert_valid(record(body="é" * 32768))
        self.assert_invalid(record(body="x" * 65537), "body")
        self.assert_invalid(record(body="é" * 32768 + "x"), "body")
        for body in ("", " ", "\n\t \x0b\x0c\r", "a\x00b", "\ud800", "x\udcff"):
            with self.subTest(body=body):
                self.assert_invalid(record(body=body), "body")

    def test_other_control_characters_are_allowed(self) -> None:
        for body in (
            "\x01",
            "\x1f",
            "\x1c\n",
            "\x7f",
            "\u200b",
            "\u3000",
            "\xa0",
            "\x85",
            " \u2028 ",
        ):
            with self.subTest(body=body):
                self.assert_valid(record(body=body))

    def test_body_with_escapes_keeps_its_text(self) -> None:
        value = record(body='line "one"\n\ttab \\ \x01 é \U0001f600')
        self.assert_valid(value)
        self.assertEqual(json.loads(value.canonical_bytes())["body"], value.body)

    def test_causes_at_their_limits(self) -> None:
        self.assert_valid(
            record(causes=tuple(uuid_number(n) for n in range(16)), exchange=EXCHANGE)
        )
        self.assert_invalid(record(causes=tuple(uuid_number(n) for n in range(17))), "causes")
        self.assert_invalid(record(causes=(CAUSE, CAUSE), exchange=EXCHANGE), "causes")
        self.assert_invalid(record(causes=("alice-1",), exchange=EXCHANGE), "causes")

    def test_refs_at_their_limits(self) -> None:
        eight = tuple(Ref(f"{n:064x}", n) for n in range(8))
        self.assert_valid(record(refs=eight))
        self.assert_invalid(record(refs=(*eight, Ref("f" * 64, 1))), "refs")
        self.assert_invalid(record(refs=(Ref(DIGEST, 1), Ref(DIGEST, 1))), "refs")
        self.assert_invalid(record(refs=(Ref(DIGEST.upper(), 1),)), "refs")
        self.assert_invalid(record(refs=(Ref(DIGEST, -1),)), "refs")
        self.assert_valid(record(refs=(Ref(DIGEST, 0),)))

    def test_kind(self) -> None:
        for kind in ("request", "question", "result", "finding", "correction", "release", "note"):
            self.assertIsNone(form_problem(record(kind=kind)))
        self.assert_invalid(record(kind="Note"), "kind")

    def test_first_problem_in_member_order(self) -> None:
        value = record(id="bad", body="", recipients=())
        self.assertIn("Member id", str(form_problem(value)))


class FromBytes(unittest.TestCase):
    """A draft's bytes must be the canonical bytes of a well-formed record."""

    def document(self, **changes: object) -> dict[str, object]:
        value: dict[str, object] = dict(record().to_json())
        value.update(changes)
        return value

    def encode(self, value: object) -> bytes:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()

    def test_canonical_bytes_parse(self) -> None:
        self.assertEqual(record_from_bytes(self.encode(self.document())), record())

    def test_non_canonical_bytes_are_refused(self) -> None:
        with self.assertRaises(FormError):
            record_from_bytes(json.dumps(self.document(), indent=1).encode())

    def test_members(self) -> None:
        missing = self.document()
        del missing["refs"]
        cases = [
            missing,
            self.document(extra=1),
            self.document(axs=2),
            self.document(axs=True),
            self.document(id=7),
            self.document(recipients="bob"),
            self.document(recipients=[1]),
            self.document(refs=[{"sha256": DIGEST}]),
            self.document(refs=[{"sha256": DIGEST, "size": True}]),
            self.document(refs=[{"sha256": DIGEST, "size": 1, "x": 1}]),
            self.document(refs=["x"]),
            self.document(refs={}),
            [],
        ]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(FormError):
                record_from_bytes(self.encode(value))

    def test_strict_parse_refusals_become_form_errors(self) -> None:
        for data in (b'{"a":1,"a":1}', b"1.5", b'"\\ud800"', b"[" * 9 + b"]" * 9, b"\xff"):
            with self.subTest(data=data), self.assertRaises(FormError):
                record_from_bytes(data)

    def test_from_json_checks_form(self) -> None:
        with self.assertRaises(FormError):
            record_from_json(self.document(body=""))  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
