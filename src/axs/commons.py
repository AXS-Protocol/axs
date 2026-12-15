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
from dataclasses import dataclass, field, replace
from typing import Concatenate, NoReturn, ParamSpec

from axs import __version__, artifacts, audit, enrollment, rules, signal, store
from axs import vocabulary as v
from axs.canonical import CanonicalError, JsonObject, JsonValue, parse
from axs.fault import fault_point as _fault_point
from axs.outcome import (
    COMMITTED_NO,
    COMMITTED_UNKNOWN,
    FailureError,
    Progress,
    Publication,
    Refusal,
    RefusalError,
    Success,
)
from axs.record import FormError, Record, Ref, is_uuid, record_from_bytes
from axs.rules import Admission, Candidate, Claim, Duplicate
from axs.store import RecordRow, Store, Transaction

P = ParamSpec("P")


POLL_SECONDS = 0.25
DAY_MS = 24 * 60 * 60 * 1000


FAULT_BEFORE_COMMIT = "die_before_commit"
FAULT_AFTER_COMMIT = "die_after_commit"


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
    marker: str | None = None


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
        return cls(folder, progress, Caller(claim, os.environ.get("AXS_SESSION")))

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
    if caller.marker is not None:
        if not rules.valid_marker(caller.marker):
            raise RefusalError(
                v.INVALID_ARGUMENT, "AXS_SESSION needs 1 to 128 characters of A-Z a-z 0-9 . _ : -."
            )
        opened.session = (claim.name, caller.marker)
    return claim.name


def _touch_last_read(ctx: Context, name: str) -> None:
    """Mark that ``name`` just read; a failure is only reported on stderr."""
    try:
        enrollment.touch_last_read(ctx.folder, name)
    except OSError as error:
        _diagnose(ctx, f"the last-read marker could not be set: {error}")


def verify_enrollment(ctx: Context) -> str:
    """Check the caller's enrollment in a read transaction and return its name."""
    with _store(ctx, writable=False) as opened, opened.reading():
        return _verify(opened, ctx)


def _skipped(opened: Store, latest: dict[str, int | None]) -> dict[str, JsonObject]:
    positions: dict[str, list[int]] = {}
    for name, position, instant in opened.skip_history():
        if name in latest:
            read_at = latest[name]
            if read_at is None or instant > read_at:
                positions.setdefault(name, []).append(position)
    return {name: {"records": len(rows), "since": rows[0] - 1} for name, rows in positions.items()}


@_operation("whoami")
def whoami(ctx: Context) -> Success:
    """Who the caller is, who else is enrolled, and what waits for it."""
    with _store(ctx, writable=False) as opened, opened.reading():
        name = _verify(opened, ctx)
        commons_id, commons_name = opened.commons_identity()
        missed = _skipped(opened, {name: enrollment.last_read_ms(ctx.folder, name)})
        reply: JsonObject = {
            "participant": name,
            "commons": {"id": commons_id, "name": commons_name},
            "others": [row.name for row in opened.participants() if row.name != name],
            "worklist": opened.unreceived_count(name),
            "owed_by_me": opened.owed_by_count(name),
            "owed_to_me": opened.owed_to_count(name),
        }
    if name in missed:
        reply["skipped"] = missed[name]
    reply["drafts"] = len(enrollment.draft_ids(ctx.folder, name))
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
    """The arguments of ``submit``; exactly one of the three body sources is set."""

    to: str
    kind: str
    body: str | None = None
    body_file: str | None = None
    body_bytes: bytes | None = None
    causes: tuple[str, ...] = ()
    refs: tuple[str, ...] = ()
    record_id: str | None = None
    subject: str | None = None


@_operation("submit")
def submit(ctx: Context, request: SubmitRequest) -> Success:
    """Submit the exact record requested by the caller."""
    return _submit(ctx, request)


@_operation("submit")
def answer(
    ctx: Context, reference: str, body: str | None, data: bytes | None, record_id: str | None
) -> Success:
    """Resolve the immutable cause before using the ordinary result admission path."""
    with _store(ctx, writable=False) as opened, opened.reading():
        _verify(opened, ctx)
        cause = _found(opened, reference)
    request = SubmitRequest(
        to=cause.author,
        kind=v.KIND_RESULT,
        causes=(cause.id,),
        body=body,
        body_bytes=data,
        record_id=record_id,
    )
    return _submit(ctx, request)


def _submit(ctx: Context, request: SubmitRequest) -> Success:
    """Make a draft, keep it durably, and ask the commons to admit it.

    Causes and @all need one snapshot before drafting. Explicit recipients without
    causes can be drafted before the store is opened.
    """
    name = _claimed_name(ctx)
    try:
        candidate = _candidate(ctx, name, request)
        needs_store = candidate.causes or request.to == "@all"
        formed = None if needs_store else rules.form_record(candidate, name)
    except (RefusalError, FailureError):
        verify_enrollment(ctx)
        raise
    if isinstance(formed, Refusal):
        verify_enrollment(ctx)
        _refuse(formed)
    skipped: tuple[str, ...] = ()
    if formed is None:
        decided = _decide_before_drafting(ctx, name, candidate)
        if isinstance(decided, Success):
            return decided
        formed, skipped = decided
    published = False
    try:
        if not needs_store:
            _compare_kept(ctx, name, formed.id, formed)
        if ctx.progress.draft_bytes is None:
            try:
                published = enrollment.write_draft(
                    ctx.folder, name, formed.id, formed.canonical_bytes(), ctx.progress
                )
            except FailureError as error:
                if request.record_id is not None and ctx.progress.draft_id is None:
                    error.failure = replace(error.failure, next=f"axs receipt {formed.id}")
                raise
            if not published and not _compare_kept(ctx, name, formed.id, formed):
                raise FailureError(
                    v.DRAFT_ERROR,
                    COMMITTED_NO,
                    f"Draft {formed.id} changed during publication.",
                    next="axs drafts",
                )
    except (FailureError, RefusalError):
        verify_enrollment(ctx)
        raise
    verify_kept = not needs_store and ctx.progress.draft_id is None
    ctx.progress.draft_id = formed.id
    if verify_kept:
        verify_enrollment(ctx)
    return _admit_draft(
        ctx, name, formed.id, Candidate.from_record(formed), skipped if published else ()
    )


def _compare_kept(ctx: Context, name: str, record_id: str, record: Record | None) -> bool:
    """Compare resolved bytes before admission and remember the exact file for cleanup."""
    kept = enrollment.read_draft(ctx.folder, name, record_id, ctx.progress)
    if kept is None:
        return False
    if record is None or kept != record.canonical_bytes():
        raise RefusalError(
            v.ID_CONFLICT,
            f"Draft {record_id} is already kept with other bytes.",
            next=f"axs resubmit {record_id} or axs discard {record_id}",
        )
    return True


def _claimed_name(ctx: Context) -> str:
    """Return the name the enrollment file states, or refuse ``not_enrolled`` without one."""
    caller = ctx.caller
    assert caller is not None, "a participant command has a caller"
    if caller.claim is None:
        verify_enrollment(ctx)
    assert caller.claim is not None, "an enrollment without a claim is refused"
    return caller.claim.name


def _decide_before_drafting(
    ctx: Context, name: str, candidate: Candidate
) -> tuple[Record, tuple[str, ...]] | Success:
    """Resolve causes and recipients in the same read transaction."""
    with _store(ctx, writable=False) as opened, opened.reading():
        _verify(opened, ctx)
        skipped: tuple[str, ...] = ()
        if candidate.recipients == ("@all",):
            others, skipped = rules.expand_all(
                {
                    row.name: opened.unreceived_count(row.name)
                    for row in opened.participants()
                    if row.name != name
                }
            )
            candidate = replace(candidate, recipients=others)
        facts = opened.admission_facts(candidate, name)
        problem = rules.candidate_form_problem(candidate, facts)
        if problem is not None:
            raise RefusalError(v.INVALID_RECORD, problem)
        resolved = rules.resolve(candidate, facts)
        if _compare_kept(ctx, name, candidate.id, resolved):
            assert resolved is not None
            return resolved, skipped
        decision = rules.decide_admission(candidate, facts)
        if isinstance(decision, Refusal):
            _refuse(decision)
        if isinstance(decision, Duplicate):
            ctx.progress.admitted_id = decision.admission.id
            return _admitted(
                decision.admission, candidate, _still_owed(opened, candidate), duplicate=True
            )
        return decision.record, skipped


def _candidate(ctx: Context, name: str, request: SubmitRequest) -> Candidate:
    """Build the candidate record from the arguments of ``submit``.

    Recipients are sorted; each ref's size is that of its stored file, 0 when there is none.
    """
    record_id = request.record_id.lower() if request.record_id is not None else str(uuid.uuid4())
    causes = tuple(request.causes)
    return Candidate(
        id=record_id,
        author=name,
        recipients=tuple(sorted(request.to.split(","))),
        kind=request.kind,
        body=_body(ctx, name, request),
        subject=request.subject,
        causes=causes,
        refs=tuple(_ref(ctx, value) for value in request.refs),
        exchange=None if causes else record_id,
    )


def _ref(ctx: Context, value: str) -> Ref:
    digest, separator, name = value.partition(":")
    return Ref(digest, artifacts.stored_size(ctx.folder, digest), name if separator else None)


def _body(ctx: Context, name: str, request: SubmitRequest) -> str:
    """Return the body from its source; undecodable bytes are kept for the form check."""
    if request.body is not None:
        return request.body
    if request.body_file is not None:
        _check(rules.check_file_name(request.body_file))
        data = enrollment.read_outgoing(ctx.folder, name, request.body_file, v.BODY_BYTES + 1)
    else:
        data = request.body_bytes or b""
    return data.decode("utf-8", "surrogateescape")


@_operation("resubmit")
def resubmit(ctx: Context, draft_id: str) -> Success:
    """Submit a kept draft again, byte for byte."""
    with _store(ctx, writable=False) as opened, opened.reading():
        name = _verify(opened, ctx)
    data = (
        enrollment.read_draft(ctx.folder, name, draft_id, ctx.progress)
        if is_uuid(draft_id)
        else None
    )
    if data is None:
        raise RefusalError(v.UNKNOWN_DRAFT, f"No draft with id {draft_id!r} is kept for {name}.")
    ctx.progress.draft_id = draft_id
    try:
        record = _draft_record(draft_id, data)
    except RefusalError:
        _remove_draft(ctx, name, draft_id)
        raise
    return _admit_draft(ctx, name, draft_id, Candidate.from_record(record))


def _draft_record(draft_id: str, data: bytes) -> Record:
    """Return the record a kept draft holds, or refuse ``invalid_record``."""
    if len(data) > enrollment.DRAFT_MAX_BYTES:
        raise RefusalError(v.INVALID_RECORD, f"Draft {draft_id} is larger than any record can be.")
    try:
        record = record_from_bytes(data)
    except FormError as error:
        raise RefusalError(v.INVALID_RECORD, f"Draft {draft_id}: {error}") from error
    if record.id != draft_id:
        raise RefusalError(
            v.INVALID_RECORD, f"Member id {record.id} differs from the draft's name {draft_id}."
        )
    return record


def _admit_draft(
    ctx: Context, name: str, draft_id: str, candidate: Candidate, skipped: tuple[str, ...] = ()
) -> Success:
    """Admit a kept draft in one transaction; the draft goes once its outcome is known."""
    with _store(ctx, writable=True) as opened:
        try:
            with opened.writing() as transaction:
                _verify(opened, ctx)
                admission, duplicate, owed, targets = _decide_admission(
                    ctx, opened, transaction, candidate, name, skipped
                )
        except RefusalError:
            _remove_draft(ctx, name, draft_id)
            raise
        ctx.progress.admitted_id = admission.id
        _remove_draft(ctx, name, draft_id)
        reply = _admitted(admission, candidate, owed, duplicate=duplicate)
        if skipped and not duplicate:
            reply.reply["skipped"] = list(skipped)
        if targets:
            signals = _signal_recipients(ctx, opened, candidate, targets)
            if signals:
                reply.reply["signals"] = signals
        return reply


def _decide_admission(
    ctx: Context,
    opened: Store,
    transaction: Transaction,
    candidate: Candidate,
    name: str,
    skipped: tuple[str, ...],
) -> tuple[Admission, bool, list[str], list[str]]:
    """Decide and apply an admission inside an open write transaction."""
    decision = rules.decide_admission(candidate, opened.admission_facts(candidate, name))
    if isinstance(decision, Refusal):
        _refuse(decision)
    if isinstance(decision, Duplicate):
        return decision.admission, True, _still_owed(opened, candidate), []
    admission = opened.admit(decision, ctx.clock())
    if skipped:
        opened.keep_skips(admission, skipped)
    owed = _still_owed(opened, candidate)
    targets = opened.configured_targets(admission.id)
    _fault_point(FAULT_BEFORE_COMMIT)
    transaction.commit()
    _fault_point(FAULT_AFTER_COMMIT)
    return admission, False, owed, targets


def _still_owed(opened: Store, candidate: Candidate) -> list[str]:
    if candidate.kind == v.KIND_NOTE and candidate.causes:
        return opened.still_owed(candidate.id, candidate.author)
    return []


def _remove_draft(ctx: Context, name: str, draft_id: str) -> None:
    """Remove a draft whose outcome is known; a failure is only reported on stderr."""
    ctx.progress.draft_id = None
    try:
        enrollment.remove_draft(ctx.folder, name, draft_id, expected=ctx.progress.draft_bytes)
    except FailureError as error:
        _diagnose(ctx, str(error))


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


@_operation("discard")
def discard(ctx: Context, draft_id: str) -> Success:
    """Report admission at one snapshot and remove only this caller's draft by name."""
    with _store(ctx, writable=False) as opened, opened.reading():
        name = _verify(opened, ctx)
        if not is_uuid(draft_id):
            raise RefusalError(
                v.UNKNOWN_DRAFT, f"No draft with id {draft_id!r} is kept for {name}."
            )
        row = opened.record(draft_id)
        admitted = row is not None and row.author == name
    try:
        removed = enrollment.remove_draft(ctx.folder, name, draft_id, durable=True)
    except FailureError as error:
        raise FailureError(
            v.DRAFT_ERROR, COMMITTED_NO, error.failure.detail, next="axs drafts"
        ) from error
    if not removed:
        raise RefusalError(v.UNKNOWN_DRAFT, f"No draft with id {draft_id!r} is kept for {name}.")
    return Success({"discarded": draft_id, "admitted": admitted})


@_operation("drafts")
def drafts(ctx: Context) -> Success:
    """List the caller's kept drafts."""
    with _store(ctx, writable=False) as opened, opened.reading():
        name = _verify(opened, ctx)
    listed: list[JsonValue] = []
    unreadable: list[str] = []
    for draft_id in enrollment.draft_ids(ctx.folder, name):
        try:
            data = enrollment.read_draft(ctx.folder, name, draft_id)
        except FailureError:
            unreadable.append(draft_id)
            continue
        if data is not None:
            listed.append(_draft_entry(draft_id, data))
    if unreadable:
        raise FailureError(
            v.DRAFT_ERROR,
            COMMITTED_NO,
            f"Cannot read drafts {', '.join(unreadable)}.",
            next=f"axs discard {unreadable[0]}",
        )
    return Success({"drafts": listed})


def _draft_entry(draft_id: str, data: bytes) -> JsonObject:
    """Describe one draft; a draft that does not parse shows null kind and recipients."""
    try:
        record = record_from_bytes(data)
    except FormError:
        return {"id": draft_id, "kind": None, "recipients": None, "bytes": len(data)}
    return {
        "id": draft_id,
        "kind": record.kind,
        "recipients": list(record.recipients),
        "bytes": len(data),
    }


@_operation("worklist")
def worklist(ctx: Context, limit_text: str | None) -> Success:
    """Return the oldest unreceived records and record their first presentation."""
    return _worklist(ctx, limit_text, attention=False)


@_operation("check")
def check(ctx: Context, limit_text: str | None) -> Success:
    """Show the worklist and outstanding obligations in one store snapshot."""
    return _worklist(ctx, limit_text, attention=True)


def _worklist(ctx: Context, limit_text: str | None, *, attention: bool) -> Success:
    with _store(ctx, writable=True) as opened:
        with opened.reading():
            name = _verify(opened, ctx)
            limit = _limit(limit_text, v.WORKLIST_DEFAULT, v.WORKLIST_MAX)
            items = _worklist_page(opened, name, limit)
            bound = limit if attention else None
            reply = None if _fresh(items) else _worklist_reply(ctx, opened, name, items, {}, bound)
        if reply is None:
            reply = _present(ctx, opened, name, limit, bound)
    _touch_last_read(ctx, name)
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


def _worklist_page(opened: Store, name: str, limit: int) -> list[tuple[store.WorkItem, JsonObject]]:
    """Bound the page before deciding which records to present."""
    items: list[tuple[store.WorkItem, JsonObject]] = []
    remaining = v.REPLY_BODY_BYTES
    for item in opened.worklist(name, limit):
        record = _record_json(item.record)
        remaining -= _body_size(record)
        if remaining < 0 and items:
            break
        items.append((item, record))
        if remaining <= 0:
            break
    return items


def _fresh(items: list[tuple[store.WorkItem, JsonObject]]) -> list[str]:
    """Return the ids of the items never presented to the caller."""
    return [item.record.id for item, _ in items if item.state == v.STATE_ADMITTED]


def _present(ctx: Context, opened: Store, name: str, limit: int, bound: int | None) -> JsonObject:
    """Read the worklist again in a write transaction and record the first presentations."""
    with opened.writing():
        _verify(opened, ctx)
        items = _worklist_page(opened, name, limit)
        fresh = _fresh(items)
        at_ms = ctx.clock()
        if fresh:
            opened.present(name, fresh, at_ms)
        return _worklist_reply(ctx, opened, name, items, dict.fromkeys(fresh, at_ms), bound)


def _worklist_reply(
    ctx: Context,
    opened: Store,
    name: str,
    items: list[tuple[store.WorkItem, JsonObject]],
    fresh: dict[str, int],
    bound: int | None,
) -> JsonObject:
    """Build the worklist reply; ``fresh`` gives the time of each first presentation."""
    listed: list[JsonValue] = []
    for item, record in items:
        row = item.record
        presented = fresh.get(row.id, item.presented_at_ms)
        entry: JsonObject = {
            "record": record,
            "label": row.label,
            "position": row.position,
            "admitted_at_ms": row.at_ms,
            "presented_at_ms": presented,
            **_corrections(opened, row, bound),
        }
        if bound is not None and item.my_answer is not None:
            entry["my_answer"] = item.my_answer
        listed.append(entry)
    reply = _attention(ctx, opened, name, bound) if bound is not None else {}
    reply["items"] = listed
    reply["remaining"] = opened.unreceived_count(name) - len(items)
    return reply


def _corrections(opened: Store, row: RecordRow | store.AskRow, bound: int | None) -> JsonObject:
    labels = opened.citing_labels(
        row.id, v.KIND_CORRECTION, row.author, limit=-1 if bound is None else bound + 1
    )
    if bound is not None and len(labels) > bound:
        return {"corrected_by": [*labels[:bound]], "more_corrections": True}
    return {"corrected_by": [*labels]}


def _attention(ctx: Context, opened: Store, name: str, bound: int) -> JsonObject:
    """A summary never presents an item, including a correction or an earlier obligation."""
    due: list[JsonValue] = []
    waiting: list[JsonValue] = []
    for row in opened.owed_by(name):
        due.append({"label": row.label, "author": row.author, **_corrections(opened, row, bound)})
        if len(due) == bound:
            break
    for ask in opened.owed_to(name):
        waiting.append({"label": ask.record.label, "waiting_on": list(ask.waiting_on)})
        if len(waiting) == bound:
            break
    commons_id, commons_name = opened.commons_identity()
    reply: JsonObject = {
        "participant": name,
        "commons": {"id": commons_id, "name": commons_name},
        "position": opened.head()[0],
        "scope": "direct",
        "history_checked": False,
        "drafts": len(enrollment.draft_ids(ctx.folder, name)),
        "owed_by_me": opened.owed_by_count(name),
        "owed_to_me": opened.owed_to_count(name),
        "due": due,
        "waiting": waiting,
    }
    missed = _skipped(opened, {name: enrollment.last_read_ms(ctx.folder, name)})
    if name in missed:
        reply["skipped"] = missed[name]
    return reply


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


@_operation("receive")
def receive(ctx: Context, references: tuple[str, ...]) -> Success:
    """State that the caller holds each named record; all or none."""
    with _store(ctx, writable=True) as opened, opened.writing():
        name = _verify(opened, ctx)
        targets = [_reception_target(opened, reference, name) for reference in references]
        decided = rules.decide_reception(name, targets)
        if isinstance(decided, Refusal):
            _refuse(decided)
        fresh = [item.id for item in decided if not item.duplicate]
        if fresh:
            opened.receive(name, fresh, ctx.clock())
    received: list[JsonValue] = [
        {"id": item.id, "label": item.label, "duplicate": item.duplicate} for item in decided
    ]
    return Success({"received": received})


def _reception_target(opened: Store, reference: str, name: str) -> rules.ReceptionTarget:
    """Gather what ``receive`` needs to know about one argument."""
    row = opened.record(reference)
    if row is None:
        return rules.ReceptionTarget(reference, None, None, None)
    return rules.ReceptionTarget(reference, row.id, row.label, opened.recipient_state(row.id, name))


def _found(opened: Store, reference: str) -> RecordRow:
    """Return the record a RECORD argument names, or refuse ``unknown_record``."""
    row = opened.record(reference)
    if row is None:
        raise RefusalError(
            v.UNKNOWN_RECORD, f"No admitted record has the id or label {reference!r}."
        )
    return row


def _receipt(
    opened: Store, row: RecordRow, stored: JsonObject | None = None
) -> tuple[JsonObject, list[str], list[str]]:
    """Return a record's receipt with its recipients' states and answers, at one position."""
    asking = rules.asks(row.kind)
    recipients: JsonObject = {}
    states: list[str] = []
    answers: list[str] = []
    releases = opened.releases(row.id, row.author) if asking else {}
    for entry in opened.recipient_rows(row.id):
        described: JsonObject = {
            "state": entry.state,
            "presented": _moment(entry.presented_position, entry.presented_at_ms),
            "received": _moment(entry.received_position, entry.received_at_ms),
        }
        if asking:
            released_by = releases.get(entry.name, [])
            answer = rules.recipient_answer(entry.answered, bool(released_by))
            described["answer"] = answer
            described["answered_by"] = [*opened.citing_labels(row.id, v.KIND_RESULT, entry.name)]
            described["released_by"] = [*released_by]
            answers.append(answer)
        recipients[entry.name] = described
        states.append(entry.state)
    record: JsonObject = {
        "id": row.id,
        "label": row.label,
        "fingerprint": row.fingerprint,
        "kind": row.kind,
        "author": row.author,
        "exchange": row.exchange,
    }
    if stored is None:
        stored = _record_json(row)
    if "subject" in stored:
        record["subject"] = stored["subject"]
    receipt: JsonObject = {
        "record": record,
        "admitted": {"position": row.position, "at_ms": row.at_ms},
        "recipients": recipients,
        "state": rules.overall_state(states),
    }
    if asking:
        receipt["answer"] = rules.answer_state(answers)
    receipt["observed_position"] = opened.head()[0]
    return receipt, states, answers


def _moment(position: int | None, at_ms: int | None) -> JsonValue:
    """Return ``{"position", "at_ms"}`` or null."""
    if position is None or at_ms is None:
        return None
    return {"position": position, "at_ms": at_ms}


@_operation("receipt")
def receipt(ctx: Context, reference: str) -> Success:
    """What the commons knows about one record, read at one journal position."""
    with _store(ctx, writable=False) as opened, opened.reading():
        _verify(opened, ctx)
        found, _, _ = _receipt(opened, _found(opened, reference))
    return Success(found)


def _seconds(text: str | None) -> int:
    """Return a ``--seconds`` value from 0 to 600, 30 when absent."""
    if text is None:
        return v.WAIT_SECONDS_DEFAULT
    return _value(rules.parse_count(text, "--seconds", 0, v.WAIT_SECONDS_MAX))


@_operation("await")
def await_state(ctx: Context, reference: str, until_text: str, seconds_text: str | None) -> Success:
    """Wait until a record reaches a state for every recipient, or until the deadline."""
    with _store(ctx, writable=False) as opened:
        with opened.reading():
            _verify(opened, ctx)
            until = rules.parse_until(until_text)
            if isinstance(until, Refusal):
                _refuse(until)
            seconds = _seconds(seconds_text)
            row = _found(opened, reference)
            _check(rules.check_until(until, row.kind, row.label))
        deadline = time.monotonic() + seconds

        def observe() -> tuple[JsonObject, bool]:
            with opened.reading():
                found, states, answers = _receipt(opened, row)
            return found, rules.until_reached(until, states, answers)

        found, reached = _poll(opened, deadline, observe)
    return Success({"satisfied": reached, "receipt": found}, not_yet=not reached)


@_operation("watch")
def watch(ctx: Context, seconds_text: str | None) -> Success:
    """Wait until the caller's worklist holds a record never presented, or the deadline."""
    with _store(ctx, writable=False) as opened:
        with opened.reading():
            name = _verify(opened, ctx)
            seconds = _seconds(seconds_text)
        deadline = time.monotonic() + seconds

        def observe() -> tuple[JsonObject, bool]:
            with opened.reading():
                fresh = opened.unpresented_count(name)
                waiting = opened.unreceived_count(name)
            return {"new": fresh, "worklist": waiting}, fresh > 0

        counts, reached = _poll(opened, deadline, observe)
    _touch_last_read(ctx, name)
    return Success(counts, not_yet=not reached)


def _poll(
    opened: Store, deadline: float, observe: Callable[[], tuple[JsonObject, bool]]
) -> tuple[JsonObject, bool]:
    """Observe until satisfied or past the deadline, re-reading only after another commit.

    No transaction is open while sleeping, so no lock is held.
    """
    version: int | None = None
    found: JsonObject | None = None
    while True:
        limited = opened.limit_poll_wait(deadline - time.monotonic())
        try:
            current = opened.data_version()
            if current != version:
                limited = opened.limit_poll_wait(deadline - time.monotonic())
                found, reached = observe()
                if reached:
                    return found, True
                version = current
        except FailureError as error:
            if found is None or not limited or error.failure.code != v.STORAGE_BUSY:
                raise
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            assert found is not None
            return found, False
        time.sleep(min(POLL_SECONDS, remaining))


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
    """One record with its receipt, or records in admission order."""
    with _store(ctx, writable=False) as opened, opened.reading():
        name = _verify(opened, ctx)
        if request.record is not None:
            reply = _read_record(opened, request.record)
        else:
            reply = _read_records(opened, name, request)
    _touch_last_read(ctx, name)
    return Success(reply)


def _read_record(opened: Store, reference: str) -> JsonObject:
    """Return one record with its label, corrections and receipt."""
    row = _found(opened, reference)
    stored = _record_json(row)
    found, _, _ = _receipt(opened, row, stored)
    return {
        "record": stored,
        "label": row.label,
        **_corrections(opened, row, None),
        "receipt": found,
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
                    **_corrections(opened, row, None),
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


@_operation("pending")
def pending(ctx: Context) -> Success:
    """What the caller owes and what it is owed."""
    with _store(ctx, writable=False) as opened, opened.reading():
        name = _verify(opened, ctx)
        owed_by: list[JsonValue] = [
            {
                "id": row.id,
                "label": row.label,
                "kind": row.kind,
                "author": row.author,
                "admitted_at_ms": row.at_ms,
            }
            for row in opened.owed_by(name)
        ]
        owed_to: list[JsonValue] = [
            {
                "id": ask.record.id,
                "label": ask.record.label,
                "kind": ask.record.kind,
                "waiting_on": list(ask.waiting_on),
                "admitted_at_ms": ask.record.at_ms,
            }
            for ask in opened.owed_to(name)
        ]
    _touch_last_read(ctx, name)
    return Success({"owed_by_me": owed_by, "owed_to_me": owed_to})


# artifacts


@_operation("artifact put")
def artifact_put(ctx: Context, file_name: str) -> Success:
    """Store a file of the caller's outgoing folder as an artifact."""
    name = verify_enrollment(ctx)
    _check(rules.check_file_name(file_name))
    digest, size = artifacts.put(ctx.folder, name, file_name)
    with _store(ctx, writable=True) as opened, opened.writing():
        _verify(opened, ctx)
        duplicate = opened.artifact_size(digest) is not None
        if not duplicate:
            opened.store_artifact(digest, size, name, ctx.clock())
    return Success(
        {
            "artifact": {"sha256": digest, "size": size},
            "name": file_name,
            "ref": f"{digest}:{file_name}",
            "duplicate": duplicate,
        }
    )


@_operation("artifact get")
def artifact_get(ctx: Context, digest: str, source: str | None = None) -> Success:
    """Copy an artifact into the caller's incoming folder and check its digest."""
    with _store(ctx, writable=False) as opened, opened.reading():
        name = _verify(opened, ctx)
        _check(rules.check_digest_argument(digest))
        size = opened.artifact_size(digest)
        if size is None:
            raise RefusalError(v.UNKNOWN_ARTIFACT, f"No artifact with digest {digest} is stored.")
        filename = _reference_name(_found(opened, source), digest) if source is not None else None
    path = artifacts.get(ctx.folder, name, digest, size, filename)
    return Success({"artifact": {"sha256": digest, "size": size}, "file": path})


def _reference_name(row: RecordRow, digest: str) -> str | None:
    try:
        record = record_from_bytes(row.data)
    except FormError as error:
        raise FailureError(v.STORAGE_ERROR, COMMITTED_NO, f"Invalid record {row.label}.") from error
    for ref in record.refs:
        if ref.sha256 == digest:
            return ref.name
    raise RefusalError(v.INVALID_ARGUMENT, f"Record {row.label} does not cite {digest}.")


def _prepare_signal(
    ctx: Context, opened: Store, candidate: Candidate, target: str, deadline: float
) -> tuple[str, tuple[str, ...]] | str | None:
    opened.bound_wait(deadline)
    with opened.writing():
        opened.bound_wait(deadline)
        found = opened.participant(target)
        if found is None or found.signal_command is None:
            return None
        last = opened.signal_facts(target).last_intended_at_ms
        if rules.cue_outstanding(last, enrollment.last_read_ms(ctx.folder, target)):
            return v.OUTCOME_SKIPPED
        nonce = secrets.token_hex(v.SIGNAL_NONCE_HEX // 2)
        opened.intend_signal(nonce, target, candidate.author, ctx.clock(), record=candidate.id)
        opened.bound_wait(deadline)
    return nonce, (*found.signal_command, rules.signal_text(nonce))


def _signal_recipients(
    ctx: Context, opened: Store, candidate: Candidate, targets: list[str]
) -> JsonObject:
    deadline = time.monotonic() + v.SIGNAL_TIMEOUT_SECONDS
    until = deadline - rules.SIGNAL_CLEANUP_SECONDS
    results: JsonObject = dict.fromkeys(targets, v.OUTCOME_NOT_SENT)
    nonces: dict[str, str] = {}
    commands: dict[str, tuple[str, ...]] = {}
    for target in targets:
        if time.monotonic() >= until:
            break
        try:
            planned = _prepare_signal(ctx, opened, candidate, target, until)
        except FailureError as error:
            if error.failure.committed == COMMITTED_UNKNOWN:
                results[target] = v.OUTCOME_UNKNOWN
            continue
        except (OSError, sqlite3.Error):
            continue
        if planned is None:
            del results[target]
        elif isinstance(planned, str):
            results[target] = planned
        else:
            nonces[target], commands[target] = planned
            results[target] = v.OUTCOME_UNKNOWN
    if not commands:
        return results

    def record(target: str, outcome: str) -> None:
        nonce = nonces.pop(target)
        limit = deadline if outcome == v.OUTCOME_UNKNOWN else until
        try:
            opened.bound_wait(limit)
            with opened.writing():
                opened.bound_wait(limit)
                opened.signal_outcome(nonce, outcome, ctx.clock())
                opened.bound_wait(limit)
        except (FailureError, OSError, sqlite3.Error):
            return
        results[target] = outcome

    try:
        signal.run(commands, deadline, on_outcome=record)
    except OSError:
        for target in list(nonces):
            record(target, v.OUTCOME_UNKNOWN)
    return results


@_operation("signal")
def send_signal(ctx: Context, target: str, timeout_seconds: float) -> Success:
    """Journal the intent, run the target's signal command, and journal the outcome."""
    nonce = secrets.token_hex(v.SIGNAL_NONCE_HEX // 2)
    with _store(ctx, writable=True) as opened:
        with opened.writing():
            sender = _verify(opened, ctx)
            at_ms = ctx.clock()
            _check(rules.decide_signal(target, opened.signal_facts(target), at_ms))
            found = opened.participant(target)
            assert found is not None
            assert found.signal_command is not None
            opened.intend_signal(nonce, target, sender, at_ms)
        argv = (*found.signal_command, rules.signal_text(nonce))
        outcome = signal.run({target: argv}, time.monotonic() + timeout_seconds)[target]
        try:
            with opened.writing():
                opened.signal_outcome(nonce, outcome, ctx.clock())
        except FailureError as error:
            raise FailureError(
                error.failure.code,
                COMMITTED_UNKNOWN,
                f"The signal {nonce} was journalled and its command ended {outcome}, "
                f"but its outcome could not be journalled: {error.failure.detail}",
            ) from error
    return Success({"signal": {"to": target, "nonce": nonce, "outcome": outcome}})


@dataclass
class _Signals:
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(v.SIGNAL_OUTCOMES, 0))
    last_ms: int | None = None

    def add(self, outcome: str, at_ms: int) -> None:
        self.counts[outcome] += 1
        self.last_ms = at_ms

    def report(self) -> JsonObject:
        return {**self.counts, "last_ms": self.last_ms}


@dataclass
class _Refusals:
    by_command: dict[str, dict[str, int]] = field(default_factory=dict)
    last_ms: int | None = None

    def add(self, command: str, code: str, at_ms: int) -> None:
        counts = self.by_command.setdefault(command, {})
        counts[code] = counts.get(code, 0) + 1
        self.last_ms = at_ms

    def report(self) -> JsonObject:
        return {
            "by_command": {key: dict(counts) for key, counts in self.by_command.items()},
            "last_ms": self.last_ms,
        }


@_operation("status")
def status(ctx: Context) -> Success:
    """The commons at a glance."""
    with _store(ctx, writable=False) as opened, opened.reading():
        if ctx.caller is not None:
            _verify(opened, ctx)
        commons_id, commons_name = opened.commons_identity()
        position, digest = opened.head()
        participants: JsonObject = {}
        rows = opened.participants()
        latest = {row.name: enrollment.last_read_ms(ctx.folder, row.name) for row in rows}
        markers: dict[str, list[JsonValue]] = {row.name: [] for row in rows}
        seen: set[str] = set()
        shared: set[str] = set()
        for name, marker, first, last, count in opened.marker_history():
            if marker in seen:
                shared.add(marker)
            seen.add(marker)
            if len(markers[name]) < 8:
                markers[name].append(
                    {"marker": marker, "first": first, "last": last, "events": count}
                )
        skipped = _skipped(opened, latest)
        sent = {row.name: _Signals() for row in rows}
        received = {row.name: _Signals() for row in rows}
        refused = {row.name: _Refusals() for row in rows}
        for sender, target, at_ms, outcome in opened.signal_history():
            sent[sender].add(outcome, at_ms)
            received[target].add(outcome, at_ms)
        for participant, command, code, at_ms in opened.kept_refusals():
            if participant in refused:
                refused[participant].add(command, code, at_ms)
        for row in rows:
            activity = opened.activity(row.name)
            participants[row.name] = {
                "runtime": row.runtime,
                "signals": row.signal_command is not None,
                "signals_to": received[row.name].report(),
                "signals_by": sent[row.name].report(),
                "markers": markers[row.name],
                "refusals": refused[row.name].report(),
                "worklist": activity.worklist,
                "oldest_unreceived_ms": activity.oldest_unreceived_ms,
                "owed": activity.owed,
                "last_wrote_ms": activity.last_wrote_ms,
                "last_read_ms": latest[row.name],
                "skipped": skipped.get(row.name, {"records": 0, "since": None}),
            }
        counts: JsonObject = {}
        counts.update(opened.refusal_counts(ctx.clock() - DAY_MS))
        reply: JsonObject = {
            "commons": {"id": commons_id, "name": commons_name},
            "journal": {"position": position, "hash": digest},
            "records": opened.record_count(),
            "artifacts": opened.artifact_count(),
            "participants": participants,
            "shared_markers": [*sorted(shared)],
            "refusals": {"last_24h": counts},
        }
    return Success(reply)


# audit


@_operation("audit")
def audit_commons(ctx: Context, *, check_artifacts: bool) -> Success:
    """Run the independent audit; a defect ends with failure ``audit_failed``."""
    if ctx.caller is not None:
        verify_enrollment(ctx)
    try:
        result = audit.run(ctx.folder, check_artifacts=check_artifacts)
    except audit.AuditUnavailableError as error:
        raise FailureError(v.COMMONS_UNAVAILABLE, COMMITTED_NO, str(error)) from error
    if isinstance(result, audit.Defect):
        raise FailureError(v.AUDIT_FAILED, COMMITTED_NO, result.detail, position=result.position)
    reply: JsonObject = {
        "audit": "pass",
        "events": result.events,
        "events_by_type": dict(result.events_by_type),
        "records": result.records,
        "position": result.position,
        "hash": result.hash,
    }
    if result.artifacts_rehashed is not None:
        reply["artifacts_rehashed"] = result.artifacts_rehashed
    return Success(reply)


def init(
    folder: str,
    name: str,
    clock: Callable[[], int] = now_ms,
    *,
    progress: Progress | None = None,
    participants: tuple[str, ...] = (),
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
        if participants:
            with enrollment.folder(staging) as fd:
                enrollment.write_durably(fd, ".gitignore", b"*\n", enrollment.PRIVATE_FILE)
            for participant in participants:
                _enroll(
                    Context(staging, Progress()), participant, v.RUNTIME_UNSPECIFIED, None, target
                )
        enrollment.publish_commons(staging, Publication(target, commons_id), progress or Progress())
    except RefusalError as error:
        enrollment.discard_staging(staging)
        return error.refusal
    except BaseException:
        enrollment.discard_staging(staging)
        raise
    return Success({"commons": {"id": commons_id, "name": name}, "folder": target})


@_operation("enroll")
def enroll(ctx: Context, name: str, runtime: str, command_text: str | None) -> Success:
    """Enroll one more participant: enrollment file, folders, wrapper and journal event."""
    return _enroll(ctx, name, runtime, command_text, ctx.folder)


def _enroll(
    ctx: Context, name: str, runtime: str, command_text: str | None, target: str
) -> Success:
    _check(rules.check_name_argument(name))
    _check(rules.check_text_argument(runtime, "--runtime"))
    command = _signal_command(command_text)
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
        final_path = os.path.join(target, enrollment.ENROLLMENTS, f"{name}.json")
        wrapper = enrollment.write_wrapper(ctx.folder, name, commons_name, final_path)
        opened.enroll(name, runtime, rules.key_digest(key), command, ctx.clock())
    return Success({"participant": name, "enrollment": path, "command": wrapper})


def _signal_command(text: str | None) -> tuple[str, ...] | None:
    """Return a parsed signal command, None when absent, or refuse ``invalid_argument``."""
    if text is None:
        return None
    parsed = rules.parse_signal_command(text)
    if isinstance(parsed, Refusal):
        _refuse(parsed)
    return parsed


@_operation("set-signal")
def set_signal(ctx: Context, name: str, command_text: str | None) -> Success:
    """Set, replace or remove a participant's signal command; removing none appends nothing."""
    command = _signal_command(command_text)
    with _store(ctx, writable=True) as opened, opened.writing():
        found = opened.participant(name)
        _check(rules.check_participant(name, found is not None))
        assert found is not None
        if command is not None or found.signal_command is not None:
            opened.set_signal(name, command, ctx.clock())
    return Success({"participant": name, "signals": command is not None})
