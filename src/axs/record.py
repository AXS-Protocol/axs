"""The AXS record (section 4.1): an immutable value, its form and its bytes.

A record's canonical bytes and fingerprint follow section 4.2. Pure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from axs import vocabulary
from axs.canonical import (
    SAFE_INTEGER,
    CanonicalError,
    JsonObject,
    JsonValue,
    canonical,
    parse,
    sha256_hex,
)

UUID_PATTERN = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}")
# Section 4.1: white space is U+0009 to U+000D and U+0020; a body needs another character.
WHITE_SPACE = frozenset("\t\n\x0b\x0c\r ")
MEMBERS = ("axs", "id", "author", "recipients", "exchange", "kind", "body", "causes", "refs")
REF_MEMBERS = ("sha256", "size")


class FormError(ValueError):
    """A record that is not well formed; the message is one sentence naming the member."""


@dataclass(frozen=True)
class Ref:
    """An artifact a record cites: its digest and its size in bytes."""

    sha256: str
    size: int
    name: str | None = None

    def to_json(self) -> JsonObject:
        """Return the ref as the JSON object a record holds."""
        value: JsonObject = {"sha256": self.sha256, "size": self.size}
        if self.name is not None:
            value["name"] = self.name
        return value


@dataclass(frozen=True)
class Record:
    """An immutable, addressed statement; the ``axs`` member is always 1."""

    id: str
    author: str
    recipients: tuple[str, ...]
    exchange: str
    kind: str
    body: str
    causes: tuple[str, ...]
    refs: tuple[Ref, ...]
    subject: str | None = None

    def to_json(self) -> JsonObject:
        """Omit an absent subject to preserve the original bytes."""
        value: JsonObject = {
            "axs": vocabulary.PROTOCOL,
            "id": self.id,
            "author": self.author,
            "recipients": list(self.recipients),
            "exchange": self.exchange,
            "kind": self.kind,
            "body": self.body,
            "causes": list(self.causes),
            "refs": [ref.to_json() for ref in self.refs],
        }

        if self.subject is not None:
            value["subject"] = self.subject
        return value

    def canonical_bytes(self) -> bytes:
        """Return the canonical bytes; raises FormError if a string cannot be encoded."""
        try:
            return canonical(self.to_json())
        except CanonicalError as error:
            raise FormError(str(error)) from error

    def fingerprint(self) -> str:
        """Return the SHA-256 of the canonical bytes, in lower-case hex."""
        return sha256_hex(self.canonical_bytes())


def is_uuid(text: str) -> bool:
    """Return whether ``text`` is a lower-case UUID in its 8-4-4-4-12 form."""
    return UUID_PATTERN.fullmatch(text) is not None


def is_digest(text: str) -> bool:
    """Return whether ``text`` is a SHA-256 in lower-case hex."""
    return DIGEST_PATTERN.fullmatch(text) is not None


def id_problem(value: str) -> str | None:
    """Return why ``value`` cannot be a record id, or None."""
    if not is_uuid(value):
        return f"Member id {value!r} is not a lower-case UUID."
    return None


def author_problem(value: str) -> str | None:
    """Return why ``value`` cannot be an author, or None."""
    if not vocabulary.is_name(value):
        return f"Member author {value!r} is not a participant name."
    return None


def recipients_problem(values: tuple[str, ...]) -> str | None:
    """Return why ``values`` cannot be the recipients, or None."""
    if not 1 <= len(values) <= vocabulary.RECIPIENTS_MAX:
        return (
            f"Member recipients holds {len(values)} names; "
            f"it must hold 1 to {vocabulary.RECIPIENTS_MAX}."
        )
    for name in values:
        if not vocabulary.is_name(name):
            return f"Member recipients holds {name!r}, which is not a participant name."
    seen: set[str] = set()
    for name in values:
        if name in seen:
            return f"Member recipients names {name} twice."
        seen.add(name)
    if list(values) != sorted(values):
        return "Member recipients is not in ascending order."
    return None


def exchange_problem(value: str) -> str | None:
    """Return why ``value`` cannot be an exchange id, or None."""
    if not is_uuid(value):
        return f"Member exchange {value!r} is not a lower-case UUID."
    return None


def own_exchange_problem(record_id: str, exchange: str | None) -> str | None:
    """A record without causes opens an exchange: its exchange is its own id."""
    if exchange != record_id:
        return f"Member exchange must be the record's own id {record_id}, since it has no causes."
    return None


def kind_problem(value: str) -> str | None:
    """Return why ``value`` cannot be a kind, or None."""
    if value not in vocabulary.KINDS:
        return f"Member kind {value!r} is not one of {', '.join(vocabulary.KINDS)}."
    return None


def subject_problem(value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) > vocabulary.SUBJECT_CHARACTERS or not value.strip():
        return f"Subject must be nonblank and at most {vocabulary.SUBJECT_CHARACTERS} characters."
    if any(ord(c) < 32 or c in "\x7f\x85\u2028\u2029" for c in value):
        return "Member subject must be one line without control characters."
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return "Member subject is not valid UTF-8 text."
    return None


def body_problem(value: str) -> str | None:
    """Return why ``value`` cannot be a body: UTF-8, 1 to 65,536 bytes, not blank, no NUL.

    Undecodable input bytes carried as escape surrogates count as one byte each.
    """
    try:
        size = len(value.encode("utf-8", "surrogateescape"))
    except UnicodeEncodeError:
        return "Member body is not valid UTF-8 text."
    if size > vocabulary.BODY_BYTES:
        return f"Member body is longer than {vocabulary.BODY_BYTES} bytes."
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return "Member body is not valid UTF-8 text."
    if "\x00" in value:
        return "Member body contains a NUL character."
    if all(character in WHITE_SPACE for character in value):
        return "Member body is empty or only white space."
    return None


def causes_problem(values: tuple[str, ...]) -> str | None:
    """Return why ``values`` cannot be the causes, or None."""
    if len(values) > vocabulary.CAUSES_MAX:
        return f"Member causes holds {len(values)} ids, more than {vocabulary.CAUSES_MAX}."
    for value in values:
        if not is_uuid(value):
            return f"Member causes holds {value!r}, which is not a lower-case UUID."
    return duplicate_problem("causes", values)


def refs_problem(refs: tuple[Ref, ...]) -> str | None:
    """Return why ``refs`` cannot be the refs, or None."""
    if len(refs) > vocabulary.REFS_MAX:
        return f"Member refs holds {len(refs)} artifacts, more than {vocabulary.REFS_MAX}."
    for ref in refs:
        if not is_digest(ref.sha256):
            return f"Member refs holds {ref.sha256!r}, which is not a lower-case SHA-256."
        if ref.name is not None and not vocabulary.is_file_name(ref.name):
            return f"Member refs gives artifact {ref.sha256} an invalid file name."
        if (
            not isinstance(ref.size, int)
            or isinstance(ref.size, bool)
            or not 0 <= ref.size <= SAFE_INTEGER
        ):
            return f"Member refs requires a nonnegative safe integer size for {ref.sha256}."
    return duplicate_problem("refs", tuple(ref.sha256 for ref in refs))


def duplicate_problem(member: str, values: tuple[str, ...]) -> str | None:
    """Return a sentence naming the first value ``member`` holds twice, or None."""
    seen: set[str] = set()
    for value in values:
        if value in seen:
            return f"Member {member} names {value!r} twice."
        seen.add(value)
    return None


def form_problem(record: Record) -> str | None:
    """Return the first problem with the record's form, in member order, or None."""
    problems = (
        id_problem(record.id),
        author_problem(record.author),
        recipients_problem(record.recipients),
        exchange_problem(record.exchange),
        None if record.causes else own_exchange_problem(record.id, record.exchange),
        kind_problem(record.kind),
        subject_problem(record.subject),
        body_problem(record.body),
        causes_problem(record.causes),
        refs_problem(record.refs),
    )
    return next((problem for problem in problems if problem is not None), None)


def record_from_bytes(data: bytes) -> Record:
    """Return the record whose canonical bytes are exactly ``data``; raises FormError."""
    try:
        value = parse(data)
    except CanonicalError as error:
        raise FormError(str(error)) from error
    record = record_from_json(value)
    if record.canonical_bytes() != data:
        raise FormError("The record is not written in its canonical form.")
    return record


def record_from_json(value: JsonValue) -> Record:
    """Return the record held by a parsed JSON value after checking its form; raises FormError."""
    if not isinstance(value, dict):
        raise FormError("The record is not a JSON object.")
    members = (*MEMBERS, "subject") if "subject" in value else MEMBERS
    _check_members(value, members, "The record")
    axs = value["axs"]
    if isinstance(axs, bool) or axs != vocabulary.PROTOCOL:
        raise FormError(f"Member axs must be {vocabulary.PROTOCOL}.")
    record = Record(
        id=_text(value, "id"),
        author=_text(value, "author"),
        recipients=_texts(value, "recipients"),
        exchange=_text(value, "exchange"),
        kind=_text(value, "kind"),
        subject=_text(value, "subject") if "subject" in value else None,
        body=_text(value, "body"),
        causes=_texts(value, "causes"),
        refs=_refs(value["refs"]),
    )
    problem = form_problem(record)
    if problem is not None:
        raise FormError(problem)
    return record


def _check_members(value: JsonObject, expected: tuple[str, ...], what: str) -> None:
    """Require exactly the ``expected`` member names."""
    for name in expected:
        if name not in value:
            raise FormError(f"{what} lacks member {name}.")
    for name in value:
        if name not in expected:
            raise FormError(f"{what} has member {name!r}, which it must not have.")


def _text(value: JsonObject, member: str) -> str:
    """Return a string member."""
    item = value[member]
    if not isinstance(item, str):
        raise FormError(f"Member {member} is not a string.")
    return item


def _texts(value: JsonObject, member: str) -> tuple[str, ...]:
    """Return a member that is a list of strings."""
    items = value[member]
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        raise FormError(f"Member {member} is not a list of strings.")
    return tuple(str(item) for item in items)


def _refs(items: JsonValue) -> tuple[Ref, ...]:
    """Return the refs member as Ref values."""
    if not isinstance(items, list):
        raise FormError("Member refs is not a list.")
    refs: list[Ref] = []
    for item in items:
        if not isinstance(item, dict):
            raise FormError("Member refs holds an item that is not an object.")
        members = (*REF_MEMBERS, "name") if "name" in item else REF_MEMBERS
        _check_members(item, members, "An item of member refs")
        digest = item["sha256"]
        size = item["size"]
        if not isinstance(digest, str):
            raise FormError("Member refs holds a sha256 that is not a string.")
        if not isinstance(size, int) or isinstance(size, bool):
            raise FormError("Member refs holds a size that is not an integer.")
        refs.append(Ref(digest, size, _text(item, "name") if "name" in item else None))
    return tuple(refs)
