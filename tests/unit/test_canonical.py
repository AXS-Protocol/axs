"""The canonical form (section 4.2, RFC 8785 restricted) and strict parsing."""

from __future__ import annotations

import hashlib
import unittest

from axs.canonical import MAX_DEPTH, SAFE_INTEGER, CanonicalError, canonical, fingerprint, parse


class CanonicalForm(unittest.TestCase):
    """Canonical bytes: sorted members, no white space, shortest escapes."""

    def test_members_sorted_without_white_space(self) -> None:
        value = {"b": [1, "x", {"d": 2, "c": []}], "a": "y"}
        self.assertEqual(canonical(value), b'{"a":"y","b":[1,"x",{"c":[],"d":2}]}')

    def test_names_sorted_by_utf16_code_units(self) -> None:
        # U+1F600 is the pair D83D DE00: before U+FFFD in UTF-16, after it by code point.
        value = {"�": 1, "\U0001f600": 2, "a": 3}
        self.assertEqual(canonical(value), '{"a":3,"\U0001f600":2,"�":1}'.encode())

    def test_string_escapes(self) -> None:
        cases = {
            "\b\t\n\f\r": '"\\b\\t\\n\\f\\r"',
            "\x00\x01\x1f": '"\\u0000\\u0001\\u001f"',
            '"\\': '"\\"\\\\"',
            "\x7f/\u2028\u00e9": '"\x7f/\u2028\u00e9"',
        }
        for given, expected in cases.items():
            with self.subTest(given=given):
                self.assertEqual(canonical(given), expected.encode("utf-8"))

    def test_rfc8785_string_example(self) -> None:
        text = b'"\\u20ac$\\u000F\\u000aA\'\\u0042\\u0022\\u005c\\\\\\"\\/"'
        self.assertEqual(canonical(parse(text)), '"€$\\u000f\\nA\'B\\"\\\\\\\\\\"/"'.encode())

    def test_integers_and_literals(self) -> None:
        self.assertEqual(
            canonical([0, -1, SAFE_INTEGER, -SAFE_INTEGER, True, False]),
            f"[0,-1,{SAFE_INTEGER},-{SAFE_INTEGER},true,false]".encode(),
        )

    def test_unsupported_values_are_refused(self) -> None:
        for value in (2**53, -(2**53), 1.5, None, {"a": None}, "\ud800", {"\udc00": 1}):
            with self.subTest(value=value), self.assertRaises(CanonicalError):
                canonical(value)  # type: ignore[arg-type]

    def test_fingerprint_is_sha256_of_canonical_bytes(self) -> None:
        value = {"z": "1", "a": [2]}
        self.assertEqual(fingerprint(value), hashlib.sha256(b'{"a":[2],"z":"1"}').hexdigest())

    def test_oversized_integer_raises_the_domain_error(self) -> None:
        for value in (10**5000, -(10**5000)):
            with self.assertRaises(CanonicalError):
                canonical(value)


class StrictParsing(unittest.TestCase):
    """The four refusals of section 4.2 and the other limits of the parser."""

    def test_accepts_plain_json(self) -> None:
        self.assertEqual(
            parse(b' {"a": [1, "b", true, {"c": -2}]} '), {"a": [1, "b", True, {"c": -2}]}
        )

    def test_duplicate_member_name(self) -> None:
        with self.assertRaises(CanonicalError) as caught:
            parse(b'{"a": 1, "a": 2}')
        self.assertIn("twice", str(caught.exception))

    def test_non_integer_numbers(self) -> None:
        for text in (b"1.0", b"1e3", b"-0.5", b"NaN", b"Infinity", b"-Infinity", b"[1E2]"):
            with self.subTest(text=text), self.assertRaises(CanonicalError):
                parse(text)

    def test_lone_surrogates(self) -> None:
        for text in (b'"\\ud800"', b'"\\udfff x"', b'{"\\ud83d": 1}'):
            with self.subTest(text=text), self.assertRaises(CanonicalError):
                parse(text)
        self.assertEqual(parse(b'"\\ud83d\\ude00"'), "\U0001f600")

    def test_nesting_depth(self) -> None:
        self.assertEqual(parse(b"[" * MAX_DEPTH + b"]" * MAX_DEPTH), [[[[[[[[]]]]]]]])
        with self.assertRaises(CanonicalError):
            parse(b"[" * (MAX_DEPTH + 1) + b"]" * (MAX_DEPTH + 1))
        with self.assertRaises(CanonicalError):
            parse(b'{"a":' * 9 + b"1" + b"}" * 9)
        with self.assertRaises(CanonicalError):
            parse(b"[" * 100_000)

    def test_brackets_inside_strings_do_not_nest(self) -> None:
        text = b'["[[[[[[[[[[", "{{{{{{{{{{", "\\"[[[[[[[[["]'
        self.assertEqual(len(parse(text)), 3)  # type: ignore[arg-type]

    def test_other_refusals(self) -> None:
        for text in (
            b"\xff",
            b"null",
            b'{"a": null}',
            b"",
            b"[1,]",
            b"9" * 5000,
            b"9007199254740992",
            b'"a\nb"',
            b"\xef\xbb\xbf[]",
        ):
            with self.subTest(text=text[:20]), self.assertRaises(CanonicalError):
                parse(text)


if __name__ == "__main__":
    unittest.main()
