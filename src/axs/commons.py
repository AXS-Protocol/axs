"""The operations of AXS 1 (section 6), one function per command.

Each operation gathers its facts, asks the rules, and applies the decision together with its
journal event in one transaction. A refusal changes nothing; it is then kept in the refusals
table in a separate small transaction whose failure never changes how the command ends.
"""

from __future__ import annotations

import contextlib
import functools
import os
import secrets
import sqlite3
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Concatenate, NoReturn, ParamSpec

from axs import __version__, enrollment, rules, store
from axs import vocabulary as v
from axs.canonical import CanonicalError, JsonObject, JsonValue, parse
from axs.outcome import (
    COMMITTED_NO,
    FailureError,
    Progress,
    Publication,
    Refusal,
    RefusalError,
    Success,
)
from axs.rules import Admission, Candidate, Claim, Duplicate
from axs.store import RecordRow, Store

P = ParamSpec("P")


def now_ms() -> int:
    """Return the current time in milliseconds since 1970-01-01T00:00:00Z."""
    return time.time_ns() // 1_000_000


def require_platform() -> None:
    """End with failure ``unsupported_platform`` if safe files or STRICT tables are missing."""
    if not enrollment.platform_supported():
        raise FailureError(
            v.UNSUPPORTED_PLATFORM,
            COMMITTED_NO,
            "The platform cannot open files relative to a folder without following links.",
        )
    if not store.sqlite_supported():
        raise FailureError(
            v.UNSUPPORTED_PLATFORM,
            COMMITTED_NO,
            "The linked SQLite is older than 3.37 and has no STRICT tables.",
        )


def _absolute_path(path: str, source: str, code: str) -> str:
    """Check both the supplied spelling and the absolute path used in replies."""
    try:
        path.encode("utf-8")
        absolute = os.path.abspath(path)
        absolute.encode("utf-8")
    except UnicodeEncodeError:
        raise RefusalError(code, f"The path from {source} must be well-formed UTF-8.") from None
    return absolute


@dataclass(frozen=True)
class Caller:
    """What a participant command's enrollment file states."""

    claim: Claim | None


@dataclass
class Context:
    """Where a command runs: the commons folder, the caller (if a participant), clock, progress."""

    folder: str
    progress: Progress
    caller: Caller | None = None
    clock: Callable[[], int] = field(default=now_ms)
    verified_name: str | None = field(default=None, init=False)

    @classmethod
    def for_enrollment(
        cls, path: str, progress: Progress, *, source: str = "--enrollment"
    ) -> Context:
        """Return the context of a participant command run with the enrollment file ``path``."""
        absolute = _absolute_path(path, source, v.NOT_ENROLLED)
        claim = enrollment.read_claim(path)
        if os.pardir in path.split(os.sep):
            absolute = _absolute_path(os.path.realpath(path, strict=True), source, v.NOT_ENROLLED)
        folder = enrollment.commons_of_enrollment(absolute)
        return cls(folder, progress, Caller(claim))

    @classmethod
    def for_commons(cls, folder: str, progress: Progress) -> Context:
        """Return the context of an operator command on the commons in ``folder``."""
        return cls(_absolute_path(folder, "--commons", v.INVALID_ARGUMENT), progress)


def _operation(
    command: str,
) -> Callable[
    [Callable[Concatenate[Context, P], Success]],
    Callable[Concatenate[Context, P], Success | Refusal],
]:
    """Turn a refusal raised by an operation into its ending, noting it beside the journal."""

    def decorate(
        function: Callable[Concatenate[Context, P], Success],
    ) -> Callable[Concatenate[Context, P], Success | Refusal]:
        @functools.wraps(function)
        def wrapper(ctx: Context, /, *args: P.args, **kwargs: P.kwargs) -> Success | Refusal:
            try:
                return function(ctx, *args, **kwargs)
            except RefusalError as error:
                _note(ctx, command, error.refusal)
                return error.refusal

        return wrapper

    return decorate


def _note(ctx: Context, command: str, refusal: Refusal) -> None:
    """Keep a refusal in the refusals table; a failure to do so is only reported on stderr."""
    try:
        store.note_refusal(
            ctx.folder, ctx.clock(), ctx.verified_name, command, refusal.code, refusal.detail
        )
    except (FailureError, OSError, UnicodeEncodeError, sqlite3.Error) as error:
        _diagnose(ctx, f"the refusal could not be noted: {error}")


def _diagnose(ctx: Context, text: str) -> None:
    """Defer CLI warnings until the reply is complete. Exit 74 has just one line."""
    if ctx.progress.diagnostics is not None:
        ctx.progress.diagnostics.append(f"axs: {text}")
        return
    with contextlib.suppress(OSError, ValueError):
        print(f"axs: {text}", file=sys.stderr)


def _refuse(refusal: Refusal) -> NoReturn:
    """Raise a refusal decided by the rules."""
    raise RefusalError(refusal.code, refusal.detail)


def _check(refusal: Refusal | None) -> None:
    """Raise ``refusal`` if there is one."""
    if refusal is not None:
        _refuse(refusal)


def _value(decided: int | Refusal) -> int:
    """Return a parsed argument or raise its refusal."""
    if isinstance(decided, Refusal):
        _refuse(decided)
    return decided


@contextlib.contextmanager
def _store(ctx: Context, *, writable: bool) -> Iterator[Store]:
    """Open the commons store for the length of the block."""
    opened = Store.open(ctx.folder, ctx.progress, writable=writable)
    try:
        yield opened
    finally:
        opened.close()


def _verify(opened: Store, ctx: Context) -> str:
    """Check the caller's enrollment against the store and return its name."""
    caller = ctx.caller
    assert caller is not None, "a participant command has a caller"
    claim = caller.claim
    facts = opened.enrollment_facts(claim.name if claim is not None else "")
    ctx.verified_name = None
    _check(rules.check_enrollment(claim, facts))
    assert claim is not None
    ctx.verified_name = claim.name
    return claim.name


def _touch_last_read(ctx: Context, name: str) -> None:
    """Mark that ``name`` just read; a failure is only reported on stderr."""
    try:
        enrollment.touch_last_read(ctx.folder, name)
    except OSError as error:
        _diagnose(ctx, f"the last-read marker could not be set: {error}")


@_operation("whoami")
def whoami(ctx: Context) -> Success:
    """Who the caller is, and who else is enrolled."""
    with _store(ctx, writable=False) as opened, opened.reading():
        name = _verify(opened, ctx)
        commons_id, commons_name = opened.commons_identity()
        reply: JsonObject = {
            "participant": name,
            "commons": {"id": commons_id, "name": commons_name},
            "others": [row.name for row in opened.participants() if row.name != name],
        }
    reply["folders"] = {
        "outgoing": enrollment.own_folder(ctx.folder, name, enrollment.OUTGOING),
        "incoming": enrollment.own_folder(ctx.folder, name, enrollment.INCOMING),
    }
    reply["axs"] = v.PROTOCOL
    reply["version"] = __version__
    _touch_last_read(ctx, name)
    return Success(reply)


@dataclass(frozen=True)
class SubmitRequest:
    record_id: str
    to: str
    kind: str
    body: str
    causes: tuple[str, ...]
    subject: str | None = None


@_operation("submit")
def submit(ctx: Context, request: SubmitRequest) -> Success:
    """Resolve labels and compare the ID under the same lock as the admission."""
    with _store(ctx, writable=True) as opened, opened.writing():
        name = _verify(opened, ctx)
        record_id = request.record_id.lower()
        candidate = Candidate(
            id=record_id,
            author=name,
            recipients=tuple(sorted(request.to.split(","))),
            kind=request.kind,
            body=request.body,
            subject=request.subject,
            causes=request.causes,
            refs=(),
            exchange=None if request.causes else record_id,
        )
        decision = rules.decide_admission(candidate, opened.admission_facts(candidate, name))
        if isinstance(decision, Refusal):
            _refuse(decision)
        if isinstance(decision, Duplicate):
            admission = decision.admission
        else:
            admission = opened.admit(decision, ctx.clock())
        owed = (
            opened.still_owed(admission.id, name)
            if candidate.kind == v.KIND_NOTE and candidate.causes
            else []
        )
    ctx.progress.admitted_id = admission.id
    return _admitted(admission, candidate, owed, duplicate=isinstance(decision, Duplicate))


def _admitted(
    admission: Admission, candidate: Candidate, owed: list[str], *, duplicate: bool
) -> Success:
    reply: JsonObject = {
        "record": {
            "id": admission.id,
            "label": admission.label,
            "fingerprint": admission.fingerprint,
            "position": admission.position,
            "admitted_at_ms": admission.at_ms,
        },
        "recipients": list(candidate.recipients),
        "state": v.STATE_ADMITTED,
        "duplicate": duplicate,
    }
    if owed:
        reply["still_owed"] = list(owed)
    return Success(reply)


def _body_size(record: JsonObject) -> int:
    body = record["body"]
    if not isinstance(body, str):
        raise FailureError(v.STORAGE_ERROR, COMMITTED_NO, "Stored record body is not text.")
    return len(body.encode("utf-8"))


def _limit(text: str | None, default: int, maximum: int) -> int:
    """Return a ``--limit`` value from 1 to ``maximum``, ``default`` when absent."""
    if text is None:
        return default
    return _value(rules.parse_count(text, "--limit", 1, maximum))


def _record_json(row: RecordRow) -> JsonObject:
    """Return the members of a stored record."""
    try:
        value = parse(row.data)
        if not isinstance(value, dict):
            raise CanonicalError("Expected a record object.")
        return value
    except CanonicalError as error:
        raise FailureError(
            v.STORAGE_ERROR,
            COMMITTED_NO,
            f"The stored bytes of record {row.label} do not parse: {error}",
        ) from error


def _corrected_by(opened: Store, row: RecordRow) -> list[JsonValue]:
    """Labels, in admission order, of corrections by the record's author that cite it."""
    return [*opened.citing_labels(row.id, v.KIND_CORRECTION, row.author)]


def _found(opened: Store, reference: str) -> RecordRow:
    """Return the record a RECORD argument names, or refuse ``unknown_record``."""
    row = opened.record(reference)
    if row is None:
        raise RefusalError(
            v.UNKNOWN_RECORD, f"No admitted record has the id or label {reference!r}."
        )
    return row


@dataclass(frozen=True)
class ReadRequest:
    """The arguments of ``read``: one record, one exchange, or records after a position."""

    record: str | None = None
    exchange: str | None = None
    since: str | None = None
    all: bool = False
    limit: str | None = None
    filters: rules.ReadFilters = field(default_factory=rules.ReadFilters)


@_operation("read")
def read(ctx: Context, request: ReadRequest) -> Success:
    """One record with its corrections, or records in admission order."""
    with _store(ctx, writable=False) as opened, opened.reading():
        name = _verify(opened, ctx)
        if request.record is not None:
            reply = _read_record(opened, request.record)
        else:
            reply = _read_records(opened, name, request)
    _touch_last_read(ctx, name)
    return Success(reply)


def _read_record(opened: Store, reference: str) -> JsonObject:
    """Return one record, its label, and its corrections."""
    row = _found(opened, reference)
    stored = _record_json(row)
    return {
        "record": stored,
        "label": row.label,
        "corrected_by": _corrected_by(opened, row),
    }


def _read_records(opened: Store, name: str, request: ReadRequest) -> JsonObject:
    """Return the records of an exchange, or those admitted after a position."""
    since = 0
    if request.since is not None:
        since = _value(rules.parse_count(request.since, "--since", 0, 2**53 - 1))
    limit = _limit(request.limit, v.READ_MAX, v.READ_MAX)
    _check(request.filters.check())
    listed: list[JsonValue] = []
    following = since
    remaining = v.REPLY_BODY_BYTES
    for row in _listing(opened, name, request, since, limit):
        if len(listed) == limit or remaining <= 0:
            return {"items": listed, "next": following, "more": True}
        record = _record_json(row)
        if request.filters.matches(record):
            remaining -= _body_size(record)
            if remaining < 0 and listed:
                return {"items": listed, "next": following, "more": True}
            listed.append(
                {
                    "record": record,
                    "label": row.label,
                    "position": row.position,
                    "admitted_at_ms": row.at_ms,
                    "corrected_by": _corrected_by(opened, row),
                }
            )
        following = row.position
    return {"items": listed, "next": following, "more": False}


def _listing(
    opened: Store, name: str, request: ReadRequest, since: int, limit: int
) -> Iterator[RecordRow]:
    """Scan the caller's scope in bounded batches within the read transaction."""
    if request.exchange is not None:
        yield from opened.records_of_exchange(_exchange(opened, request.exchange), since, limit + 1)
        return
    count = limit + 1 if request.filters == rules.ReadFilters() else v.READ_MAX
    while True:
        rows = (
            opened.records_after(since, count)
            if request.all
            else opened.records_of(name, since, count)
        )
        scanned = 0
        for row in rows:
            yield row
            since = row.position
            scanned += 1
        if scanned < count:
            return


def _exchange(opened: Store, reference: str) -> str:
    """Return the exchange of the record an ``--exchange`` argument names."""
    return _found(opened, reference).exchange


def init(
    folder: str,
    name: str,
    clock: Callable[[], int] = now_ms,
    *,
    progress: Progress | None = None,
) -> Success | Refusal:
    """Create a commons in an empty or absent folder."""
    target = _absolute_path(folder, "--commons", v.INVALID_ARGUMENT)
    refusal = rules.check_name_argument(name)
    if refusal is not None:
        return refusal
    try:
        enrollment.check_new_commons(target)
    except RefusalError as error:
        return error.refusal
    commons_id = str(uuid.uuid4())
    created_at_ms = clock()
    identity: JsonObject = {
        "axs": v.PROTOCOL,
        "id": commons_id,
        "name": name,
        "created_at_ms": created_at_ms,
    }
    staging = enrollment.stage_commons(target, identity)
    try:
        store.create(staging, commons_id, name, created_at_ms)
        enrollment.publish_commons(staging, Publication(target, commons_id), progress or Progress())
    except RefusalError as error:
        return error.refusal
    except BaseException:
        enrollment.discard_staging(staging)
        raise
    return Success({"commons": {"id": commons_id, "name": name}, "folder": target})


@_operation("enroll")
def enroll(ctx: Context, name: str, runtime: str) -> Success:
    """Enroll one more participant: enrollment file, folders, wrapper and journal event."""
    _check(rules.check_name_argument(name))
    _check(rules.check_text_argument(runtime, "--runtime"))
    with _store(ctx, writable=True) as opened, opened.writing():
        _check(rules.decide_enroll(name, opened.is_enrolled(name)))
        commons_id, commons_name = opened.commons_identity()
        key = secrets.token_hex(32)
        enrollment.make_work_folders(ctx.folder, name)
        document: JsonObject = {
            "axs": v.PROTOCOL,
            "commons_id": commons_id,
            "name": name,
            "key": key,
        }
        path = enrollment.write_enrollment(ctx.folder, name, document)
        wrapper = enrollment.write_wrapper(ctx.folder, name, commons_name, path)
        opened.enroll(name, runtime, rules.key_digest(key), ctx.clock())
    return Success({"participant": name, "enrollment": path, "command": wrapper})
