"""The pure decisions of AXS 1.

Each function takes a request and the facts the store gathered and returns a decision or a
typed refusal, checking in exactly the order the specification gives. No I/O happens here.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from axs import vocabulary as v
from axs.canonical import CanonicalError, parse
from axs.outcome import Refusal
from axs.record import (
    Record,
    Ref,
    author_problem,
    body_problem,
    duplicate_problem,
    exchange_problem,
    id_problem,
    is_digest,
    is_uuid,
    kind_problem,
    own_exchange_problem,
    recipients_problem,
    refs_problem,
    subject_problem,
)

_DECIMAL = re.compile(r"[0-9]{1,18}")
_STATE_ORDER = (v.STATE_ADMITTED, v.STATE_PRESENTED, v.STATE_RECEIVED)
SIGNAL_CLEANUP_SECONDS = 0.05
UNTIL_STATES = (v.STATE_PRESENTED, v.STATE_RECEIVED, v.ANSWER_ANSWERED)


def valid_marker(marker: str) -> bool:
    return re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", marker) is not None


def record_id_of(reference: str) -> str | None:
    """Return a RECORD argument in lower-case UUID form as an id, else None (a label)."""
    return reference if is_uuid(reference) else None


# Enrollment (section 3.4).


@dataclass(frozen=True)
class Claim:
    """What an enrollment file states: the commons, the name and the key."""

    commons_id: str
    name: str
    key: str


@dataclass(frozen=True)
class EnrollmentFacts:
    """The commons id, and the stored key digest of the claimed name (None: not enrolled)."""

    commons_id: str
    key_sha256: str | None


def key_digest(key: str) -> str:
    """Return the digest the store keeps for an enrollment key."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def check_enrollment(claim: Claim | None, facts: EnrollmentFacts) -> Refusal | None:
    """Refuse ``not_enrolled`` unless the claim matches the commons, a name and its key."""
    if (
        claim is not None
        and facts.key_sha256 is not None
        and hmac.compare_digest(claim.commons_id, facts.commons_id)
        and hmac.compare_digest(key_digest(claim.key), facts.key_sha256)
    ):
        return None
    return Refusal(
        v.NOT_ENROLLED,
        "The enrollment does not match a participant of this commons.",
    )


# Admission (section 6.1, submit).


@dataclass(frozen=True)
class Candidate:
    """A record as submitted: its causes may be labels.

    ``exchange`` None means "take the exchange of the first cause".
    """

    id: str
    author: str
    recipients: tuple[str, ...]
    kind: str
    body: str
    causes: tuple[str, ...]
    refs: tuple[Ref, ...]
    exchange: str | None
    subject: str | None = None

    @classmethod
    def from_record(cls, record: Record) -> Candidate:
        """Return the candidate that submits ``record`` exactly."""
        return cls(
            id=record.id,
            author=record.author,
            recipients=record.recipients,
            kind=record.kind,
            body=record.body,
            subject=record.subject,
            causes=record.causes,
            refs=record.refs,
            exchange=record.exchange,
        )


@dataclass(frozen=True)
class CauseFacts:
    """What the rules need to know about one admitted record named as a cause."""

    id: str
    label: str
    exchange: str
    kind: str
    author: str
    recipients: tuple[str, ...]


@dataclass(frozen=True)
class Admission:
    """An existing admission: the record's id, label, fingerprint, position and time."""

    id: str
    label: str
    fingerprint: str
    position: int
    at_ms: int


@dataclass(frozen=True)
class AdmissionFacts:
    """The facts an admission depends on, gathered in the admission transaction.

    ``causes`` is keyed by each cause reference as given; absent references are unknown.
    """

    caller: str
    existing: Admission | None
    enrolled_recipients: frozenset[str]
    causes: Mapping[str, CauseFacts]
    artifact_sizes: Mapping[str, int]
    unreceived: Mapping[str, int]


@dataclass(frozen=True)
class Admit:
    """The decision to admit ``record``, with its canonical bytes and fingerprint."""

    record: Record
    data: bytes
    fingerprint: str


@dataclass(frozen=True)
class Duplicate:
    """The same id with the same bytes: the original admission is the answer."""

    admission: Admission


def expand_all(unreceived: Mapping[str, int]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    others = sorted(unreceived)
    recipients = tuple(name for name in others if unreceived[name] < v.UNRECEIVED_MAX)
    skipped = tuple(name for name in others if unreceived[name] >= v.UNRECEIVED_MAX)
    return recipients, skipped


def decide_admission(candidate: Candidate, facts: AdmissionFacts) -> Admit | Duplicate | Refusal:
    """Decide a submission in the order of section 6.1.

    Form, existing id, recipients, causes, the kind's rule, refs, capacity.
    """
    problem = candidate_form_problem(candidate, facts)
    if problem is not None:
        return Refusal(v.INVALID_RECORD, problem)
    record = resolve(candidate, facts)
    if facts.existing is not None:
        return _existing(candidate, record, facts.existing)
    for check in (_recipients, _causes, _kind_rule, _refs, _capacity):
        refusal = check(candidate, facts)
        if refusal is not None:
            return refusal
    assert record is not None, "every reference resolves once every check has passed"
    data = record.canonical_bytes()
    return Admit(record, data, hashlib.sha256(data).hexdigest())


def form_record(candidate: Candidate, caller: str) -> Record | Refusal:
    """Return the record of a candidate without causes, which needs no stored fact.

    Only the form is checked; every other check happens at admission.
    """
    facts = AdmissionFacts(caller, None, frozenset(), {}, {}, {})
    problem = candidate_form_problem(candidate, facts)
    if problem is not None:
        return Refusal(v.INVALID_RECORD, problem)
    record = resolve(candidate, facts)
    assert record is not None, "a record without causes resolves from itself"
    return record


def candidate_form_problem(candidate: Candidate, facts: AdmissionFacts) -> str | None:
    """Return the first problem with the candidate's form, in member order, or None."""
    problems = (
        id_problem(candidate.id),
        author_problem(candidate.author),
        _caller_problem(candidate, facts),
        recipients_problem(candidate.recipients),
        _exchange_problem(candidate),
        kind_problem(candidate.kind),
        subject_problem(candidate.subject),
        body_problem(candidate.body),
        _causes_problem(candidate, facts),
        refs_problem(candidate.refs),
    )
    return next((problem for problem in problems if problem is not None), None)


def resolve(candidate: Candidate, facts: AdmissionFacts) -> Record | None:
    """Return the record the candidate stands for, or None if a cause is unknown."""
    causes = [facts.causes.get(reference) for reference in candidate.causes]
    exchange = effective_exchange(candidate, facts)
    if exchange is None or None in causes:
        return None
    return Record(
        id=candidate.id,
        author=candidate.author,
        recipients=candidate.recipients,
        exchange=exchange,
        kind=candidate.kind,
        body=candidate.body,
        subject=candidate.subject,
        causes=tuple(cause.id for cause in causes if cause is not None),
        refs=candidate.refs,
    )


def effective_exchange(candidate: Candidate, facts: AdmissionFacts) -> str | None:
    """Return the record's exchange: as given, else the first cause's (None if unknown)."""
    if candidate.exchange is not None:
        return candidate.exchange
    first = facts.causes.get(candidate.causes[0]) if candidate.causes else None
    return first.exchange if first is not None else None


def _caller_problem(candidate: Candidate, facts: AdmissionFacts) -> str | None:
    """A record's author is always the participant that submits it."""
    if candidate.author != facts.caller:
        return f"Member author {candidate.author} is not the submitting participant {facts.caller}."
    return None


def _exchange_problem(candidate: Candidate) -> str | None:
    """A record without causes opens its own exchange; one with causes may leave it to them."""
    if not candidate.causes:
        return own_exchange_problem(candidate.id, candidate.exchange)
    if candidate.exchange is None:
        return None
    return exchange_problem(candidate.exchange)


def _causes_problem(candidate: Candidate, facts: AdmissionFacts) -> str | None:
    """At most 16 causes, naming 16 distinct records once labels are resolved."""
    if len(candidate.causes) > v.CAUSES_MAX:
        return f"Member causes holds {len(candidate.causes)} records, more than {v.CAUSES_MAX}."
    named = tuple(_cause_id(reference, facts) for reference in candidate.causes)
    return duplicate_problem("causes", named)


def _cause_id(reference: str, facts: AdmissionFacts) -> str:
    """Return the id a cause reference resolves to, or the reference itself."""
    cause = facts.causes.get(reference)
    return cause.id if cause is not None else reference


def _existing(
    candidate: Candidate, record: Record | None, existing: Admission
) -> Duplicate | Refusal:
    """The same id: identical bytes return the original admission, others conflict."""
    if record is not None and record.fingerprint() == existing.fingerprint:
        return Duplicate(existing)
    return Refusal(
        v.ID_CONFLICT,
        f"Record {candidate.id} was already admitted as {existing.label} with other bytes.",
    )


def _recipients(candidate: Candidate, facts: AdmissionFacts) -> Refusal | None:
    """Every recipient is enrolled, then none is the author."""
    for name in candidate.recipients:
        if name not in facts.enrolled_recipients:
            return Refusal(
                v.UNKNOWN_RECIPIENT, f"Recipient {name} is not enrolled in this commons."
            )
    if candidate.author in candidate.recipients:
        return Refusal(
            v.SELF_ADDRESSED,
            f"Recipient {candidate.author} is the author of the record.",
        )
    return None


def _causes(candidate: Candidate, facts: AdmissionFacts) -> Refusal | None:
    """Every cause is admitted, then every cause lies in the record's exchange."""
    for reference in candidate.causes:
        if reference not in facts.causes:
            return Refusal(
                v.UNKNOWN_CAUSE,
                f"Cause {reference!r} is not an admitted record of this commons.",
            )
    exchange = effective_exchange(candidate, facts)
    for reference in candidate.causes:
        cause = facts.causes[reference]
        if cause.exchange != exchange:
            return Refusal(
                v.EXCHANGE_MISMATCH,
                f"Cause {cause.label} belongs to exchange {cause.exchange}, "
                f"not to the record's exchange {exchange}.",
            )
    return None


def _kind_rule(candidate: Candidate, facts: AdmissionFacts) -> Refusal | None:
    """Check what the author may answer, correct or release."""
    causes = [facts.causes[reference] for reference in candidate.causes]
    author = candidate.author
    if candidate.kind == v.KIND_RESULT and not any(
        asks(cause.kind) and author in cause.recipients for cause in causes
    ):
        if any(cause.kind == v.KIND_NOTE for cause in causes):
            return Refusal(
                v.NOTHING_TO_ANSWER,
                "A note is not answered. To reply to a note, send a note.",
            )
        return Refusal(
            v.NOTHING_TO_ANSWER,
            f"A result must cite a request or a question addressed to {author}; "
            f"no cause of record {candidate.id} is one.",
        )
    if candidate.kind == v.KIND_CORRECTION and not any(cause.author == author for cause in causes):
        return Refusal(
            v.NOTHING_TO_CORRECT,
            f"A correction must cite an earlier record by {author}; "
            f"no cause of record {candidate.id} is one.",
        )
    if candidate.kind == v.KIND_RELEASE:
        eligible = {
            name
            for cause in causes
            if cause.author == author and asks(cause.kind)
            for name in cause.recipients
        }
        for name in candidate.recipients:
            if name not in eligible:
                return Refusal(
                    v.NOTHING_TO_RELEASE,
                    f"No cited request or question by {author} asks {name} for an answer.",
                )
    return None


def _refs(candidate: Candidate, facts: AdmissionFacts) -> Refusal | None:
    """Every ref names a stored artifact, with its stored size."""
    for ref in candidate.refs:
        stored = facts.artifact_sizes.get(ref.sha256)
        if stored is None:
            return Refusal(
                v.UNKNOWN_ARTIFACT, f"Ref {ref.sha256} names an artifact that is not stored."
            )
        if ref.size != stored:
            return Refusal(
                v.UNKNOWN_ARTIFACT,
                f"Ref {ref.sha256} states size {ref.size}, but the artifact has {stored} bytes.",
            )
    return None


def _capacity(candidate: Candidate, facts: AdmissionFacts) -> Refusal | None:
    """No recipient already holds the maximum number of records it has not received."""
    for name in candidate.recipients:
        if facts.unreceived.get(name, 0) >= v.UNRECEIVED_MAX:
            return Refusal(
                v.CAPACITY_EXHAUSTED,
                f"Recipient {name} already has {v.UNRECEIVED_MAX} records it has not received.",
            )
    return None


@dataclass(frozen=True)
class ReceptionTarget:
    """One RECORD argument of receive: what it names and the caller's state for it.

    ``record_id`` None: no such record. ``state`` None: the caller is not a recipient.
    """

    reference: str
    record_id: str | None
    label: str | None
    state: str | None


@dataclass(frozen=True)
class Received:
    """One record of a receive reply."""

    id: str
    label: str
    duplicate: bool


def decide_reception(
    caller: str, targets: Sequence[ReceptionTarget]
) -> tuple[Received, ...] | Refusal:
    """All or none: every record is known, addressed to the caller and presented to it.

    Returns one item per distinct record, in the order first named.
    """
    for target in targets:
        refusal = _reception_refusal(caller, target)
        if refusal is not None:
            return refusal
    items: dict[str, Received] = {}
    for target in targets:
        assert target.record_id is not None
        assert target.label is not None
        if target.record_id not in items:
            duplicate = target.state == v.STATE_RECEIVED
            items[target.record_id] = Received(target.record_id, target.label, duplicate)
    return tuple(items.values())


def _reception_refusal(caller: str, target: ReceptionTarget) -> Refusal | None:
    """Return why the caller cannot receive one record, or None."""
    if target.record_id is None:
        return Refusal(
            v.UNKNOWN_RECORD, f"No admitted record has the id or label {target.reference}."
        )
    if target.state is None:
        return Refusal(v.NOT_A_RECIPIENT, f"{caller} is not a recipient of record {target.label}.")
    if target.state == v.STATE_ADMITTED:
        return Refusal(
            v.NOT_PRESENTED,
            f"Record {target.label} has not been presented to {caller}; read the worklist first.",
        )
    return None


def overall_state(states: Sequence[str]) -> str:
    """Return the least advanced state among the recipients' states."""
    return min(states, key=_STATE_ORDER.index)


def recipient_answer(answered: bool, released: bool) -> str:
    if answered:
        return v.ANSWER_ANSWERED
    return v.ANSWER_RELEASED if released else v.ANSWER_OPEN


def answer_state(answers: Sequence[str]) -> str:
    if v.ANSWER_OPEN in answers:
        return v.ANSWER_OPEN
    return v.ANSWER_ANSWERED if v.ANSWER_ANSWERED in answers else v.ANSWER_RELEASED


def until_reached(until: str, states: Sequence[str], answers: Sequence[str]) -> bool:
    """Return whether every recipient has reached ``until`` (presented, received, answered)."""
    if until == v.ANSWER_ANSWERED:
        return v.ANSWER_OPEN not in answers
    floor = _STATE_ORDER.index(until)
    return all(_STATE_ORDER.index(state) >= floor for state in states)


def asks(kind: str) -> bool:
    """Return whether records of ``kind`` are open until answered."""
    return kind in v.ASKING_KINDS


# Arguments.


def parse_count(text: str, option: str, low: int, high: int) -> int | Refusal:
    """Return a decimal integer from ``low`` to ``high``, or refuse ``invalid_argument``."""
    digits = text.lstrip("0") or ("0" if text else "")
    if _DECIMAL.fullmatch(digits) is None or not low <= int(digits) <= high:
        return Refusal(
            v.INVALID_ARGUMENT,
            f"Argument {option} must be an integer from {low} to {high}, not {text!r}.",
        )
    return int(digits)


def parse_until(text: str) -> str | Refusal:
    """Return the state ``await`` waits for, or refuse ``invalid_argument``."""
    if text not in UNTIL_STATES:
        return Refusal(
            v.INVALID_ARGUMENT,
            f"Argument --until must be one of {', '.join(UNTIL_STATES)}, not {text!r}.",
        )
    return text


def check_until(until: str, kind: str, label: str) -> Refusal | None:
    """Only a request or a question can be awaited until answered."""
    if until == v.ANSWER_ANSWERED and not asks(kind):
        return Refusal(
            v.INVALID_ARGUMENT,
            f"Record {label} is a {kind}; only a request or a question can be answered.",
        )
    return None


def check_name_argument(name: str) -> Refusal | None:
    """A name for a new participant follows section 3.3."""
    if not v.is_name(name):
        return Refusal(
            v.INVALID_ARGUMENT,
            f"Argument NAME {name!r} is not a valid participant name.",
        )
    return None


def check_text_argument(text: str, option: str) -> Refusal | None:
    """A free text argument must be valid UTF-8 text without NUL."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return Refusal(v.INVALID_ARGUMENT, f"Argument {option} is not valid UTF-8 text.")
    if "\x00" in text:
        return Refusal(v.INVALID_ARGUMENT, f"Argument {option} contains a NUL character.")
    return None


@dataclass(frozen=True)
class ReadFilters:
    """The four optional constraints on a listing after a position."""

    author: str | None = None
    kind: str | None = None
    subject_contains: str | None = None
    text: str | None = None

    def check(self) -> Refusal | None:
        if self.author is not None and not v.is_name(self.author):
            return Refusal(v.INVALID_ARGUMENT, "--author requires a participant name.")
        if self.kind is not None and self.kind not in v.KINDS:
            return Refusal(v.INVALID_ARGUMENT, "--kind requires a record kind.")
        for option, value in (("--subject-contains", self.subject_contains), ("--text", self.text)):
            if value is not None:
                if not value:
                    return Refusal(v.INVALID_ARGUMENT, f"{option} requires nonempty text.")
                if problem := check_text_argument(value, option):
                    return problem
        return None

    def matches(self, record: Mapping[str, object]) -> bool:
        return (
            (self.author is None or self.author == record.get("author"))
            and (self.kind is None or self.kind == record.get("kind"))
            and _contains(record.get("subject"), self.subject_contains)
            and _contains(record.get("body"), self.text)
        )


def _contains(value: object, text: str | None) -> bool:
    """Lowercase only ASCII letters in the UTF-8 bytes."""
    return text is None or (
        isinstance(value, str) and text.encode().lower() in value.encode().lower()
    )


def check_file_name(name: str) -> Refusal | None:
    """A file name a participant passes is one path component of the allowed pattern."""
    if not v.is_file_name(name):
        return Refusal(
            v.INVALID_ARGUMENT,
            f"File name {name!r} is not one path component of letters, digits, '.', '_' or '-'.",
        )
    return None


def check_digest_argument(text: str) -> Refusal | None:
    """An artifact argument is a SHA-256 in lower-case hex."""
    if not is_digest(text):
        return Refusal(v.INVALID_ARGUMENT, f"Argument SHA256 {text!r} is not a lower-case SHA-256.")
    return None


def parse_signal_command(text: str) -> tuple[str, ...] | Refusal:
    """Return a signal command: a JSON array of 1 to 16 strings without NUL."""
    refusal = Refusal(
        v.INVALID_ARGUMENT,
        f"Argument --signal-command must be a JSON array of 1 to {v.SIGNAL_COMMAND_MAX} "
        "strings without NUL.",
    )
    try:
        value = parse(text.encode("utf-8"))
    except (CanonicalError, UnicodeEncodeError):
        return refusal
    if not isinstance(value, list) or not 1 <= len(value) <= v.SIGNAL_COMMAND_MAX:
        return refusal
    if not all(isinstance(item, str) and "\x00" not in item for item in value):
        return refusal
    return tuple(str(item) for item in value)


def decide_enroll(name: str, taken: bool) -> Refusal | None:
    """A new name is valid and was never enrolled."""
    refusal = check_name_argument(name)
    if refusal is not None:
        return refusal
    if taken:
        return Refusal(
            v.NAME_TAKEN,
            f"A participant named {name} is already enrolled; names are never reused.",
        )
    return None


def check_participant(name: str, enrolled: bool) -> Refusal | None:
    """The named participant must be enrolled."""
    if not enrolled:
        return Refusal(v.UNKNOWN_PARTICIPANT, f"No participant named {name!r} is enrolled.")
    return None


@dataclass(frozen=True)
class SignalFacts:
    """Whether the target is enrolled, has a signal command, and when it was last signalled."""

    enrolled: bool
    has_command: bool
    last_intended_at_ms: int | None


def cue_outstanding(last_intent: int | None, last_read: int | None) -> bool:
    return last_intent is not None and (last_read is None or last_intent > last_read)


def decide_signal(target: str, facts: SignalFacts, now_ms: int) -> Refusal | None:
    """The target is enrolled, has a signal command, and was not signalled within a minute."""
    refusal = check_participant(target, facts.enrolled)
    if refusal is not None:
        return refusal
    if not facts.has_command:
        return Refusal(v.SIGNAL_UNSUPPORTED, f"Participant {target} has no signal command.")
    interval_ms = v.SIGNAL_INTERVAL_SECONDS * 1000
    last = facts.last_intended_at_ms
    if last is not None and now_ms - last < interval_ms:
        return Refusal(
            v.SIGNAL_TOO_SOON,
            f"Participant {target} was signalled {max(now_ms - last, 0)} ms ago; "
            f"signals to one participant are at least {v.SIGNAL_INTERVAL_SECONDS} seconds apart.",
        )
    return None


def signal_text(nonce: str) -> str:
    """Return the fixed signal text for ``nonce``."""
    return f"{v.SIGNAL_TEXT_PREFIX}{nonce}"


def signal_outcome(returncode: int | None) -> str:
    """Classify a signal command: status 0 queued, another status failed, None unknown."""
    if returncode is None:
        return v.OUTCOME_UNKNOWN
    return v.OUTCOME_QUEUED if returncode == 0 else v.OUTCOME_FAILED


# Artifacts (section 7).


def check_artifact_size(name: str, size: int) -> Refusal | None:
    """An artifact is at most 8 MiB."""
    if size > v.ARTIFACT_BYTES:
        return Refusal(
            v.ARTIFACT_TOO_LARGE,
            f"File {name} has more than the artifact limit of {v.ARTIFACT_BYTES} bytes.",
        )
    return None
