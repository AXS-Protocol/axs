"""Strict JSON parsing and the canonical form of AXS 1 section 4.2.

The canonical form is RFC 8785 restricted to objects, arrays, strings, integers and the two
literals ``true`` and ``false`` (journal payloads carry booleans; records never do). ``null``
appears only in command replies: it is neither parsed nor given canonical bytes. Pure.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from typing import NoReturn

JsonValue = dict[str, "JsonValue"] | list["JsonValue"] | str | int | bool | None
JsonObject = dict[str, JsonValue]

MAX_DEPTH = 8
SAFE_INTEGER = 2**53 - 1

# Strings (skipped whole) and the four brackets, for counting nesting outside strings.
_STRUCTURE = re.compile(r'"(?:[^"\\]|\\.)*"|[\[\]{}]', re.DOTALL)
_OPENERS = frozenset("[{")


class CanonicalError(ValueError):
    """A JSON text or value outside what AXS accepts; the message is one plain sentence."""


def parse(data: bytes) -> JsonValue:
    """Parse UTF-8 JSON strictly.

    Refuses invalid UTF-8, duplicate member names, non-integer numbers, null, lone surrogates,
    integers outside the exactly representable range and nesting deeper than eight.
    """
    return _decode(data, _record_integer)


def parse_enrollment(data: bytes) -> JsonValue:
    """Section 3.4 limits the file to 4096 bytes, without the record integer bound."""
    return _decode(data, _enrollment_integer)


def _record_integer(text: str) -> int:
    return _checked_integer(int(text))


def _enrollment_integer(text: str) -> int:
    """The interpreter's configurable decimal limit can be smaller than an enrollment."""
    value = 0
    for digit in text.removeprefix("-"):
        value = 10 * value + int(digit)
    return -value if text.startswith("-") else value


def _decode(data: bytes, integer: Callable[[str], int]) -> JsonValue:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise CanonicalError("The text is not valid UTF-8.") from error
    _check_depth(text)
    try:
        value: object = json.loads(
            text,
            object_pairs_hook=_unique_members,
            parse_int=integer,
            parse_float=_refuse_number,
            parse_constant=_refuse_number,
        )
    except CanonicalError:
        raise
    except json.JSONDecodeError as error:
        raise CanonicalError(f"The text is not JSON: {error.msg}.") from error
    except (ValueError, RecursionError) as error:
        raise CanonicalError("The text holds a number AXS does not accept.") from error
    return _checked(value)


def canonical(value: JsonValue) -> bytes:
    """Return the canonical bytes of ``value``; raises CanonicalError for anything unsupported."""
    parts: list[str] = []
    _encode(value, parts)
    try:
        return "".join(parts).encode("utf-8")
    except UnicodeEncodeError as error:
        raise CanonicalError("A string holds a lone surrogate.") from error


def sha256_hex(data: bytes) -> str:
    """Return the lower-case hex SHA-256 of ``data``."""
    return hashlib.sha256(data).hexdigest()


def fingerprint(value: JsonValue) -> str:
    """Return the SHA-256, in lower-case hex, of the canonical bytes of ``value``."""
    return sha256_hex(canonical(value))


def _check_depth(text: str) -> None:
    """Refuse a text whose arrays and objects nest deeper than MAX_DEPTH."""
    depth = 0
    for match in _STRUCTURE.finditer(text):
        token = match.group(0)
        if token in _OPENERS:
            depth += 1
            if depth > MAX_DEPTH:
                raise CanonicalError(f"The text nests deeper than {MAX_DEPTH} levels.")
        elif len(token) == 1:
            depth -= 1


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build an object, refusing a member name that appears twice."""
    built: dict[str, object] = {}
    for name, value in pairs:
        if name in built:
            raise CanonicalError(f"Member name {name!r} appears twice.")
        built[name] = value
    return built


def _refuse_number(text: str) -> NoReturn:
    """Refuse a number that is not an integer."""
    raise CanonicalError(f"The number {text} is not an integer.")


def _checked(value: object) -> JsonValue:
    """Return ``value`` typed as JSON after checking strings, integers and nulls throughout."""
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        return _checked_string(value)
    if isinstance(value, list):
        return [_checked(item) for item in value]
    if isinstance(value, dict):
        return {_checked_string(str(name)): _checked(item) for name, item in value.items()}
    raise CanonicalError("The text holds null, which AXS does not use.")


def _checked_integer(value: int) -> int:
    """Return ``value`` if it lies within the range RFC 8785 represents exactly."""
    if abs(value) > SAFE_INTEGER:
        raise CanonicalError("The integer is outside the range AXS accepts.")
    return value


def _checked_string(value: str) -> str:
    """Return ``value`` if it holds no lone surrogate."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise CanonicalError("A string holds a lone surrogate.") from error
    return value


def _encode(value: JsonValue, parts: list[str]) -> None:
    """Append the canonical text of ``value`` to ``parts``."""
    if isinstance(value, bool):
        parts.append("true" if value else "false")
    elif isinstance(value, int):
        parts.append(str(_checked_integer(value)))
    elif isinstance(value, str):
        parts.append(_string(value))
    elif isinstance(value, list):
        _encode_array(value, parts)
    elif isinstance(value, dict):
        _encode_object(value, parts)
    else:
        raise CanonicalError("The value holds a type the canonical form does not cover.")


def _encode_array(value: list[JsonValue], parts: list[str]) -> None:
    """Append a canonical array."""
    parts.append("[")
    for index, item in enumerate(value):
        if index:
            parts.append(",")
        _encode(item, parts)
    parts.append("]")


def _encode_object(value: dict[str, JsonValue], parts: list[str]) -> None:
    """Append a canonical object, its member names sorted by UTF-16 code units."""
    parts.append("{")
    for index, name in enumerate(sorted(value, key=_utf16_key)):
        if index:
            parts.append(",")
        parts.append(_string(name))
        parts.append(":")
        _encode(value[name], parts)
    parts.append("}")


def _utf16_key(name: str) -> bytes:
    """Return the sort key that orders names by their UTF-16 code units."""
    if not isinstance(name, str):
        raise CanonicalError("An object member name is not a string.")
    try:
        return name.encode("utf-16-be")
    except UnicodeEncodeError as error:
        raise CanonicalError("A member name holds a lone surrogate.") from error


def _string(value: str) -> str:
    """Return the RFC 8785 form of a string: only what JSON requires is escaped."""
    _checked_string(value)
    return json.dumps(value, ensure_ascii=False)
