"""The independent audit of a commons (sections 9 and 11).

It verifies the journal's hash chain, rebuilds every derived table from the journal alone and
compares it with the stored one, recomputes every fingerprint from the stored bytes, and checks
the rules of sections 4 and 5 again with code of its own. It imports only the standard library,
``canonical``, ``journal`` and ``vocabulary``, and reports the first defect with its position.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from axs import vocabulary as v
from axs.canonical import CanonicalError, JsonObject, JsonValue, canonical, parse
from axs.journal import Chain, Event

DATABASE = "commons.sqlite"
COMMONS_FILE = "commons.json"
ARTIFACTS = "artifacts"
SCHEMA_VERSION = 2
APPLICATION_ID = int.from_bytes(b"AXS1", "big")
BUSY_TIMEOUT_SECONDS = 10.0
CHUNK_BYTES = 1 << 16

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_NONCE = re.compile(f"[0-9a-f]{{{v.SIGNAL_NONCE_HEX}}}")
# Section 4.1's white space (U+0009 to U+000D, U+0020), kept apart from record.py's.
_WHITE_SPACE = frozenset(chr(code) for code in (*range(0x09, 0x0E), 0x20))
_RECORD_MEMBERS = frozenset(
    ("axs", "id", "author", "recipients", "exchange", "kind", "body", "causes", "refs")
)
_REBUILT_SCHEMA = (
    "CREATE TABLE commons (id TEXT, name TEXT, created_at_ms INTEGER)",
    "CREATE TABLE participants (name TEXT PRIMARY KEY, runtime TEXT, signals INTEGER, "
    "enrolled_position INTEGER)",
    "CREATE TABLE records (id TEXT PRIMARY KEY, label TEXT, author TEXT, seq INTEGER, "
    "exchange TEXT, kind TEXT, fingerprint TEXT, position INTEGER, admitted_at_ms INTEGER)",
    "CREATE INDEX records_exchange ON records (exchange)",
    "CREATE INDEX records_author ON records (author, seq)",
    "CREATE TABLE causes (record_id TEXT, ordinal INTEGER, cause_id TEXT, "
    "PRIMARY KEY (record_id, ordinal))",
    "CREATE TABLE recipients (record_id TEXT, recipient TEXT, author TEXT, "
    "record_position INTEGER, asking INTEGER, state TEXT, presented_position INTEGER, "
    "presented_at_ms INTEGER, received_position INTEGER, received_at_ms INTEGER, "
    "answered_position INTEGER, PRIMARY KEY (record_id, recipient))",
    "CREATE INDEX recipients_state ON recipients (recipient, state)",
    "CREATE TABLE artifacts (sha256 TEXT PRIMARY KEY, size INTEGER, stored_by TEXT, "
    "position INTEGER, stored_at_ms INTEGER)",
    "CREATE TABLE signals (nonce TEXT PRIMARY KEY, target TEXT, sender TEXT, "
    "intended_position INTEGER, intended_at_ms INTEGER, outcome TEXT, outcome_position INTEGER)",
    "CREATE INDEX signals_target ON signals (target, intended_position)",
)


@dataclass(frozen=True)
class _Table:
    """A derived table compared row by row: its columns, key length and position column."""

    name: str
    query: str
    key_length: int
    position_index: int | None
    stored_query: str | None = None


_TABLES = (
    _Table(
        "commons",
        "SELECT id, name, created_at_ms FROM commons ORDER BY id",
        1,
        None,
    ),
    _Table(
        "participants",
        "SELECT name, runtime, signals, enrolled_position FROM participants ORDER BY name",
        1,
        3,
        stored_query="SELECT name, runtime, signal_command IS NOT NULL AS signals, "
        "enrolled_position FROM participants ORDER BY name",
    ),
    _Table(
        "records",
        "SELECT id, label, author, seq, exchange, kind, fingerprint, position, "
        "admitted_at_ms FROM records ORDER BY id",
        1,
        7,
    ),
    _Table(
        "causes",
        "SELECT record_id, ordinal, cause_id FROM causes ORDER BY record_id, ordinal",
        2,
        None,
    ),
    _Table(
        "recipients",
        "SELECT record_id, recipient, author, record_position, asking, state, "
        "presented_position, presented_at_ms, received_position, received_at_ms, "
        "answered_position FROM recipients ORDER BY record_id, recipient",
        2,
        3,
    ),
    _Table(
        "artifacts",
        "SELECT sha256, size, stored_by, position, stored_at_ms FROM artifacts ORDER BY sha256",
        1,
        3,
    ),
    _Table(
        "signals",
        "SELECT nonce, target, sender, intended_position, intended_at_ms, outcome, "
        "outcome_position FROM signals ORDER BY nonce",
        1,
        3,
    ),
)


@dataclass(frozen=True)
class Passed:
    """The audit found no defect: the journal's size, its records, and its head."""

    events: int
    events_by_type: dict[str, int]
    records: int
    position: int
    hash: str
    artifacts_rehashed: int | None


@dataclass(frozen=True)
class Defect:
    """The first defect found, with the journal position it concerns."""

    position: int
    detail: str


class AuditUnavailableError(Exception):
    """The store cannot be opened for an audit; the message says why."""


class _DefectFoundError(Exception):
    """Carries the first defect out of the checks."""

    def __init__(self, position: int, detail: str) -> None:
        """Record the defect."""
        super().__init__(detail)
        self.defect = Defect(position, detail)


def run(folder: str, *, check_artifacts: bool) -> Passed | Defect:
    """Audit the commons in ``folder``; with ``check_artifacts`` also re-hash every artifact."""
    stored = _open_stored(Path(folder, DATABASE).absolute())
    rebuilt = sqlite3.connect("", isolation_level=None)
    try:
        stored.execute("BEGIN")
        rebuilt.execute("BEGIN")
        for statement in _REBUILT_SCHEMA:
            rebuilt.execute(statement)
        auditor = _Auditor(Path(folder).absolute(), stored, rebuilt)
        return auditor.audit(check_artifacts=check_artifacts)
    except _DefectFoundError as found:
        return found.defect
    except sqlite3.Error as error:
        raise AuditUnavailableError(
            f"The store could not be read for the audit: {error}."
        ) from error
    finally:
        rebuilt.close()
        stored.close()


def _open_stored(path: Path) -> sqlite3.Connection:
    """Open the store for reading only; a connection that cannot write any table."""
    try:
        conn = sqlite3.connect(
            f"{path.as_uri()}?mode=rw", uri=True, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None
        )
    except sqlite3.Error as error:
        raise AuditUnavailableError(f"The store {path} cannot be opened: {error}.") from error
    try:
        application = conn.execute("PRAGMA application_id").fetchone()
        version = conn.execute("PRAGMA user_version").fetchone()
        if application == (APPLICATION_ID,) and version in ((1,), (SCHEMA_VERSION,)):
            conn.execute("PRAGMA query_only = ON")
            return conn
    except sqlite3.Error as error:
        conn.close()
        raise AuditUnavailableError(f"The store {path} cannot be read: {error}.") from error
    conn.close()
    raise AuditUnavailableError(
        f"The store {path} is not an AXS 1 store of version {SCHEMA_VERSION}."
    )


def _int(value: object) -> int:
    """Return a column that holds an integer."""
    assert isinstance(value, int)
    return value


def _str(value: object) -> str:
    """Return a column that holds text."""
    assert isinstance(value, str)
    return value


class _Auditor:
    """Replays the journal into a private database, checking every rule on the way."""

    def __init__(
        self, folder: Path, stored: sqlite3.Connection, rebuilt: sqlite3.Connection
    ) -> None:
        """Audit the commons in ``folder`` through two open connections."""
        self.folder = folder
        self.stored = stored
        self.version = stored.execute("PRAGMA user_version").fetchone()[0]
        self.rebuilt = rebuilt
        self.chain = Chain()
        self.events_by_type: dict[str, int] = {}
        self.records = 0
        self.cues: set[tuple[str, str]] = set()
        self.handlers: dict[str, Callable[[_Payload], None]] = {
            v.EVENT_COMMONS_CREATED: self._commons_created,
            v.EVENT_PARTICIPANT_ENROLLED: self._participant_enrolled,
            v.EVENT_SIGNAL_SET: self._signal_set,
            v.EVENT_RECORD_ADMITTED: self._record_admitted,
            v.EVENT_RECORD_PRESENTED: self._record_presented,
            v.EVENT_RECORD_RECEIVED: self._record_received,
            v.EVENT_ARTIFACT_STORED: self._artifact_stored,
            v.EVENT_SIGNAL_INTENDED: self._signal_intended,
            v.EVENT_SIGNAL_OUTCOME: self._signal_outcome,
        }

    def audit(self, *, check_artifacts: bool) -> Passed:
        """Run every check in order and return the summary, or raise _DefectFoundError."""
        cursor = self.stored.execute(
            "SELECT position, at_ms, type, payload, previous, hash FROM events ORDER BY position"
        )
        for row in cursor:
            self._event(tuple(row))
        if self.chain.position == 0:
            raise _DefectFoundError(0, "The journal holds no event.")
        self._compare_tables()
        self._compare_commons_file()
        checked = self._check_artifact_files() if check_artifacts else None
        return Passed(
            self.chain.position,
            self.events_by_type,
            self.records,
            self.chain.position,
            self.chain.head,
            checked,
        )

    # Events.

    def _event(self, row: tuple[object, ...]) -> None:
        """Check one stored event and apply it to the rebuilt tables."""
        position = _int(row[0])
        expected = self.chain.position + 1
        payload_text = _str(row[3])
        try:
            payload = parse(payload_text.encode("utf-8"))
        except CanonicalError as error:
            raise _DefectFoundError(
                expected, f"Event {position} has a payload that does not parse: {error}"
            ) from error
        if not isinstance(payload, dict) or canonical(payload) != payload_text.encode("utf-8"):
            raise _DefectFoundError(
                expected, f"Event {position} has a payload that is not a canonical object."
            )
        event = Event(position, _int(row[1]), _str(row[2]), payload, _str(row[4]), _str(row[5]))
        try:
            problem = self.chain.extend(event)
        except CanonicalError as error:
            raise _DefectFoundError(
                expected, f"Event {position} cannot be hashed: {error}"
            ) from error
        if problem is not None:
            raise _DefectFoundError(expected, problem)
        self._check_event(event)

    def _check_event(self, event: Event) -> None:
        """Check one event's type and rules, then rebuild from it."""
        if event.at_ms < 0:
            raise _DefectFoundError(event.position, f"Event {event.position} has a negative time.")
        if (event.position == 1) != (event.type == v.EVENT_COMMONS_CREATED):
            raise _DefectFoundError(
                event.position, "Only the first event is commons.created, and it must be."
            )
        handler = self.handlers.get(event.type)
        if handler is None:
            raise _DefectFoundError(
                event.position, f"Event {event.position} has the unknown type {event.type!r}."
            )
        handler(_Payload(event))
        self.events_by_type[event.type] = self.events_by_type.get(event.type, 0) + 1

    def _commons_created(self, payload: _Payload) -> None:
        """The commons' identity."""
        payload.members("id", "name", "axs")
        if payload.integer("axs") != v.PROTOCOL:
            payload.defect("names another protocol than AXS 1")
        self._execute(
            "INSERT INTO commons VALUES (?, ?, ?)",
            (payload.uuid("id"), payload.text("name"), payload.at_ms),
        )

    def _participant_enrolled(self, payload: _Payload) -> None:
        """A new participant with a name never enrolled before."""
        payload.members("name", "runtime", "signals")
        name = payload.text("name")
        if v.NAME_PATTERN.fullmatch(name) is None or name in v.RESERVED_NAMES:
            payload.defect(f"enrolls {name!r}, which is not a participant name")
        if self.enrolled(name):
            payload.defect(f"enrolls {name} a second time")
        self._execute(
            "INSERT INTO participants VALUES (?, ?, ?, ?)",
            (name, payload.text("runtime"), int(payload.boolean("signals")), payload.position),
        )

    def _signal_set(self, payload: _Payload) -> None:
        """A change of an enrolled participant's signal command."""
        payload.members("name", "signals")
        name = self._participant(payload, "name")
        self._execute(
            "UPDATE participants SET signals = ? WHERE name = ?",
            (int(payload.boolean("signals")), name),
        )

    def _record_admitted(self, payload: _Payload) -> None:
        """An admission: the rules of section 4 and the stored bytes."""
        admitted = _Admitted.read(payload, self)
        self._check_causes(payload, admitted)
        self._check_kind_rule(payload, admitted)
        self._check_refs(payload, admitted)
        self._check_capacity(payload, admitted)
        self._check_stored_bytes(payload, admitted)
        self._rebuild_admission(payload, admitted)

    def _check_causes(self, payload: _Payload, admitted: _Admitted) -> None:
        """Every cause was admitted earlier in the same exchange; no cause opens a new one."""
        for cause in admitted.causes:
            exchange = self._scalar("SELECT exchange FROM records WHERE id = ?", (cause,))
            if exchange is None:
                payload.defect(f"cites {cause}, which was not admitted before it")
            if exchange != admitted.exchange:
                payload.defect(f"cites {cause}, which belongs to another exchange")
        if not admitted.causes and admitted.exchange != admitted.id:
            payload.defect("has no causes but does not open its own exchange")

    def _check_kind_rule(self, payload: _Payload, admitted: _Admitted) -> None:
        """A result answers an asking record addressed to its author; a correction cites its own."""
        if admitted.kind == v.KIND_RESULT and not any(
            self._asks(cause, admitted.author) for cause in admitted.causes
        ):
            payload.defect("is a result that cites no request or question addressed to its author")
        if admitted.kind == v.KIND_CORRECTION and not any(
            self._scalar("SELECT author FROM records WHERE id = ?", (cause,)) == admitted.author
            for cause in admitted.causes
        ):
            payload.defect("is a correction that cites no record of its author")

        if admitted.kind == v.KIND_RELEASE:
            if self.version == 1:
                payload.defect("holds a release in a version-1 store")
            for target in admitted.recipients:
                if not any(
                    self._scalar("SELECT author FROM records WHERE id = ?", (cause,))
                    == admitted.author
                    and self._asks(cause, target)
                    for cause in admitted.causes
                ):
                    payload.defect(f"releases {target} from no request or question by its author")

    def _asks(self, cause: str, author: str) -> bool:
        """Return whether ``cause`` is a request or question addressed to ``author``."""
        kind = self._scalar("SELECT kind FROM records WHERE id = ?", (cause,))
        addressed = self._scalar(
            "SELECT 1 FROM recipients WHERE record_id = ? AND recipient = ?", (cause, author)
        )
        return kind in v.ASKING_KINDS and addressed is not None

    def _check_refs(self, payload: _Payload, admitted: _Admitted) -> None:
        """Every ref names an artifact stored earlier, with its size."""
        for ref in admitted.refs:
            digest, size = _str(ref["sha256"]), _int(ref["size"])
            stored = self._scalar("SELECT size FROM artifacts WHERE sha256 = ?", (digest,))
            if stored != size:
                payload.defect(
                    f"cites artifact {digest}, which was not stored before with that size"
                )

    def _check_capacity(self, payload: _Payload, admitted: _Admitted) -> None:
        """No recipient already held the maximum number of unreceived records."""
        for name in admitted.recipients:
            waiting = self._scalar(
                "SELECT count(*) FROM recipients WHERE recipient = ? AND state IN (?, ?)",
                (name, v.STATE_ADMITTED, v.STATE_PRESENTED),
            )
            if _int(waiting) >= v.UNRECEIVED_MAX:
                payload.defect(
                    f"was admitted while {name} held {v.UNRECEIVED_MAX} unreceived records"
                )

    def _check_stored_bytes(self, payload: _Payload, admitted: _Admitted) -> None:
        """The stored bytes are canonical, hash to the fingerprint and say what the event says."""
        row = self.stored.execute(
            "SELECT bytes FROM records WHERE id = ?", (admitted.id,)
        ).fetchone()
        if row is None or not isinstance(row[0], bytes):
            payload.defect(f"admits {admitted.id}, whose bytes are not stored")
        data: bytes = row[0]
        if hashlib.sha256(data).hexdigest() != admitted.fingerprint:
            payload.defect(
                f"names a fingerprint that the stored bytes of {admitted.label} do not have"
            )
        try:
            value = parse(data)
        except CanonicalError as error:
            payload.defect(f"admits {admitted.label}, whose stored bytes do not parse: {error}")
        if not isinstance(value, dict) or canonical(value) != data:
            payload.defect(
                f"admits {admitted.label}, whose stored bytes are not a canonical object"
            )
        problem = _record_problem(value, admitted)
        if problem is not None:
            payload.defect(f"admits {admitted.label}, whose stored record {problem}")

    def _rebuild_admission(self, payload: _Payload, admitted: _Admitted) -> None:
        """Add the record, its causes and its recipients; a result answers what it cites."""
        self.records += 1
        position = payload.position
        self._execute(
            "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                admitted.id,
                admitted.label,
                admitted.author,
                admitted.seq,
                admitted.exchange,
                admitted.kind,
                admitted.fingerprint,
                position,
                payload.at_ms,
            ),
        )
        for ordinal, cause in enumerate(admitted.causes):
            self._execute("INSERT INTO causes VALUES (?, ?, ?)", (admitted.id, ordinal, cause))
        asking = int(admitted.kind in v.ASKING_KINDS)
        for name in admitted.recipients:
            self._execute(
                "INSERT INTO recipients VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, NULL)",
                (admitted.id, name, admitted.author, position, asking, v.STATE_ADMITTED),
            )
        if admitted.kind == v.KIND_RESULT:
            for cause in admitted.causes:
                if self._asks(cause, admitted.author):
                    self._execute(
                        "UPDATE recipients SET answered_position = ? WHERE record_id = ? "
                        "AND recipient = ? AND answered_position IS NULL",
                        (position, cause, admitted.author),
                    )
        elif admitted.kind == v.KIND_RELEASE:
            for cause in admitted.causes:
                for target in admitted.recipients:
                    self._execute(
                        "UPDATE recipients SET asking = 0 WHERE record_id = ? AND recipient = ? "
                        "AND author = ? AND answered_position IS NULL",
                        (cause, target, admitted.author),
                    )

    def _record_presented(self, payload: _Payload) -> None:
        """A first presentation needs an admission to that recipient (section 5)."""
        payload.members("to", "records")
        name = self._participant(payload, "to")
        for record_id in payload.distinct_ids("records"):
            self._advance(payload, record_id, name, v.STATE_ADMITTED, v.STATE_PRESENTED)

    def _record_received(self, payload: _Payload) -> None:
        """A first reception needs a presentation to that recipient (section 5)."""
        payload.members("by", "records")
        name = self._participant(payload, "by")
        for record_id in payload.distinct_ids("records"):
            self._advance(payload, record_id, name, v.STATE_PRESENTED, v.STATE_RECEIVED)

    def _advance(
        self, payload: _Payload, record_id: str, name: str, before: str, after: str
    ) -> None:
        """Move one recipient's state from ``before`` to ``after``."""
        state = self._scalar(
            "SELECT state FROM recipients WHERE record_id = ? AND recipient = ?", (record_id, name)
        )
        if state is None:
            payload.defect(
                f"names {record_id}, which is not an admitted record addressed to {name}"
            )
        if state != before:
            payload.defect(f"moves {record_id} for {name} to {after}, but it was {state}")
        sql = (
            "UPDATE recipients SET state = ?, presented_position = ?, presented_at_ms = ? "
            "WHERE record_id = ? AND recipient = ?"
            if after == v.STATE_PRESENTED
            else "UPDATE recipients SET state = ?, received_position = ?, received_at_ms = ? "
            "WHERE record_id = ? AND recipient = ?"
        )
        self._execute(sql, (after, payload.position, payload.at_ms, record_id, name))

    def _artifact_stored(self, payload: _Payload) -> None:
        """An artifact stored once, within the size limit, by an enrolled participant."""
        payload.members("sha256", "size", "by")
        digest = payload.hex64("sha256")
        size = payload.integer("size")
        if not 0 <= size <= v.ARTIFACT_BYTES:
            payload.defect(f"stores an artifact of {size} bytes")
        if self._scalar("SELECT 1 FROM artifacts WHERE sha256 = ?", (digest,)) is not None:
            payload.defect(f"stores artifact {digest} a second time")
        by = self._participant(payload, "by")
        self._execute(
            "INSERT INTO artifacts VALUES (?, ?, ?, ?, ?)",
            (digest, size, by, payload.position, payload.at_ms),
        )

    def _signal_intended(self, payload: _Payload) -> None:
        automatic = "record" in payload.event.payload
        if automatic:
            if self.version == 1:
                payload.defect("holds an admission cue in a version-1 store")
            payload.members("nonce", "to", "by", "record")
        else:
            payload.members("nonce", "to", "by")
        nonce = payload.text("nonce")
        if _NONCE.fullmatch(nonce) is None:
            payload.defect(f"has the nonce {nonce!r}, which is not {v.SIGNAL_NONCE_HEX} hex")
        if self._scalar("SELECT 1 FROM signals WHERE nonce = ?", (nonce,)) is not None:
            payload.defect(f"uses the nonce {nonce} a second time")
        target = self._participant(payload, "to")
        sender = self._participant(payload, "by")
        if not self._scalar("SELECT signals FROM participants WHERE name = ?", (target,)):
            payload.defect(f"signals {target}, which has no signal command")
        if automatic:
            record = payload.uuid("record")
            author = self._scalar(
                "SELECT author FROM recipients WHERE record_id = ? AND recipient = ?",
                (record, target),
            )
            if author != sender:
                payload.defect(f"has no prior admission of {record} by {sender} to {target}")
            if (record, target) in self.cues:
                payload.defect(f"signals {target} twice for {record}")
            self.cues.add((record, target))
        else:
            last = self._scalar(
                "SELECT intended_at_ms FROM signals WHERE target = ? "
                "ORDER BY intended_position DESC LIMIT 1",
                (target,),
            )
            if last is not None and payload.at_ms - _int(last) < v.SIGNAL_INTERVAL_SECONDS * 1000:
                payload.defect(f"signals {target} less than a minute after the previous signal")
        self._execute(
            "INSERT INTO signals VALUES (?, ?, ?, ?, ?, NULL, NULL)",
            (nonce, target, sender, payload.position, payload.at_ms),
        )

    def _signal_outcome(self, payload: _Payload) -> None:
        """The one outcome of an intended signal."""
        payload.members("nonce", "outcome")
        nonce = payload.text("nonce")
        outcome = payload.text("outcome")
        row = self.rebuilt.execute(
            "SELECT outcome FROM signals WHERE nonce = ?", (nonce,)
        ).fetchone()
        if row is None:
            payload.defect(f"gives the outcome of {nonce}, which was never intended")
        elif row[0] is not None:
            payload.defect(f"gives a second outcome of {nonce}")
        if outcome not in v.SIGNAL_OUTCOMES:
            payload.defect(f"gives the unknown outcome {outcome!r}")
        self._execute(
            "UPDATE signals SET outcome = ?, outcome_position = ? WHERE nonce = ?",
            (outcome, payload.position, nonce),
        )

    # Helpers on the rebuilt tables.

    def _execute(self, sql: str, params: tuple[object, ...]) -> None:
        """Change the rebuilt tables."""
        self.rebuilt.execute(sql, params)

    def _scalar(self, sql: str, params: tuple[object, ...]) -> object:
        """Return the first column of the first row of a query on the rebuilt tables."""
        row = self.rebuilt.execute(sql, params).fetchone()
        return None if row is None else row[0]

    def enrolled(self, name: str) -> bool:
        """Return whether the journal so far enrolled ``name``."""
        return self._scalar("SELECT 1 FROM participants WHERE name = ?", (name,)) is not None

    def _participant(self, payload: _Payload, member: str) -> str:
        """Return a payload member that must name an enrolled participant."""
        name = payload.text(member)
        if not self.enrolled(name):
            payload.defect(f"names {name!r} as {member}, which was not enrolled before")
        return name

    def next_seq(self, author: str) -> int:
        """Return the count of ``author``'s admitted records plus one."""
        found = self._scalar("SELECT max(seq) FROM records WHERE author = ?", (author,))
        return (0 if found is None else _int(found)) + 1

    def known_record(self, record_id: str) -> bool:
        """Return whether the journal so far admitted ``record_id``."""
        return self._scalar("SELECT 1 FROM records WHERE id = ?", (record_id,)) is not None

    # Comparisons.

    def _compare_tables(self) -> None:
        """Compare every derived table with its rebuilt form; report the earliest difference."""
        found = [defect for table in _TABLES if (defect := self._compare(table)) is not None]
        if found:
            first = min(found, key=lambda defect: defect.position)
            raise _DefectFoundError(first.position, first.detail)

    def _compare(self, table: _Table) -> Defect | None:
        """Return the first difference between a stored table and its rebuilt form, or None."""
        stored = self._rows(self.stored, table.stored_query or table.query)
        rebuilt = self._rows(self.rebuilt, table.query)
        left = next(stored, None)
        right = next(rebuilt, None)
        earliest = None
        while left is not None or right is not None:
            if left != right:
                defect = self._difference(table, left, right)
                if earliest is None or defect.position < earliest.position:
                    earliest = defect
            if (
                left is None
                or right is None
                or left[: table.key_length] == right[: table.key_length]
            ):
                left = next(stored, None)
                right = next(rebuilt, None)
            elif _key(left[: table.key_length]) < _key(right[: table.key_length]):
                left = next(stored, None)
            else:
                right = next(rebuilt, None)
        return earliest

    def _rows(self, conn: sqlite3.Connection, sql: str) -> Iterator[tuple[object, ...]]:
        for row in conn.execute(sql):
            yield tuple(row)

    def _difference(
        self, table: _Table, left: tuple[object, ...] | None, right: tuple[object, ...] | None
    ) -> Defect:
        """Describe the first difference between a stored row and a rebuilt row."""
        size = table.key_length
        if left is not None and right is not None and left[:size] == right[:size]:
            return Defect(
                self._row_position(table, right),
                f"Table {table.name}: the stored row {left[:size]} differs from the journal.",
            )
        if right is None or (left is not None and _key(left[:size]) < _key(right[:size])):
            assert left is not None
            return Defect(
                self._row_position(table, left),
                f"Table {table.name}: the stored row {left[:size]} has no event in the journal.",
            )
        return Defect(
            self._row_position(table, right),
            f"Table {table.name}: the row {right[:size]} that the journal gives is not stored.",
        )

    def _row_position(self, table: _Table, row: tuple[object, ...]) -> int:
        """Return the journal position a row concerns."""
        if table.position_index is not None and isinstance(row[table.position_index], int):
            return _int(row[table.position_index])
        if table.name == "causes":
            found = self._scalar("SELECT position FROM records WHERE id = ?", (row[0],))
            return found if isinstance(found, int) else 0
        return 1

    def _compare_commons_file(self) -> None:
        """``commons.json`` states the identity the first event gives."""
        row = self.rebuilt.execute("SELECT id, name, created_at_ms FROM commons").fetchone()
        expected: JsonObject = {
            "axs": v.PROTOCOL,
            "id": _str(row[0]),
            "name": _str(row[1]),
            "created_at_ms": _int(row[2]),
        }
        try:
            fd = os.open(self.folder / COMMONS_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise _DefectFoundError(1, f"{COMMONS_FILE} is not a regular file.")
                with os.fdopen(fd, "rb", closefd=False) as source:
                    matches = canonical(parse(source.read())) == canonical(expected)
            finally:
                os.close(fd)
        except (OSError, CanonicalError):
            matches = False
        if not matches:
            raise _DefectFoundError(
                1, f"{COMMONS_FILE} does not state the identity of the first event."
            )

    def _check_artifact_files(self) -> int:
        """Every stored artifact's file holds bytes with its digest and size."""
        rows = self.rebuilt.execute(
            "SELECT sha256, size, position FROM artifacts ORDER BY position"
        )
        checked = 0
        for digest, size, position in rows:
            if _file_digest(self.folder / ARTIFACTS, _str(digest), _int(size)) != digest:
                raise _DefectFoundError(
                    _int(position), f"The file of artifact {digest} does not hold its bytes."
                )
            checked += 1
        return checked


def _key(values: tuple[object, ...]) -> tuple[str, ...]:
    """Return a sort key that orders like SQLite's ORDER BY for text and integer keys."""
    return tuple(f"{value:020d}" if isinstance(value, int) else str(value) for value in values)


def _file_digest(directory: Path, digest: str, size: int) -> str | None:
    try:
        parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open(digest, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            try:
                return _hash_file(fd, size)
            finally:
                os.close(fd)
        finally:
            os.close(parent)
    except OSError:
        return None


def _hash_file(fd: int, size: int) -> str | None:
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size != size:
        return None
    hasher = hashlib.sha256()
    remaining = size
    while chunk := os.read(fd, min(CHUNK_BYTES, remaining + 1)):
        remaining -= len(chunk)
        if remaining < 0:
            return None
        hasher.update(chunk)
    return hasher.hexdigest() if remaining == 0 else None


class _Payload:
    """Typed access to an event's payload; any problem is a defect at the event's position."""

    def __init__(self, event: Event) -> None:
        """Wrap one event."""
        self.event = event
        self.position = event.position
        self.at_ms = event.at_ms

    def defect(self, text: str) -> NoReturn:
        """Report that the event ``text``."""
        raise _DefectFoundError(self.position, f"Event {self.position} ({self.event.type}) {text}.")

    def members(self, *names: str) -> None:
        """Require exactly the named members."""
        if sorted(self.event.payload) != sorted(names):
            self.defect(f"has the members {sorted(self.event.payload)}, not {sorted(names)}")

    def value(self, name: str) -> JsonValue:
        """Return one member."""
        return self.event.payload[name]

    def text(self, name: str) -> str:
        """Return a member that must be a string."""
        found = self.value(name)
        if not isinstance(found, str):
            self.defect(f"has a member {name} that is not a string")
        return str(found)

    def integer(self, name: str) -> int:
        """Return a member that must be an integer."""
        found = self.value(name)
        if not isinstance(found, int) or isinstance(found, bool):
            self.defect(f"has a member {name} that is not an integer")
        return _int(found)

    def boolean(self, name: str) -> bool:
        """Return a member that must be true or false."""
        found = self.value(name)
        if not isinstance(found, bool):
            self.defect(f"has a member {name} that is not true or false")
        return bool(found)

    def uuid(self, name: str) -> str:
        """Return a member that must be a lower-case UUID."""
        found = self.text(name)
        if _UUID.fullmatch(found) is None:
            self.defect(f"has a member {name} that is not a lower-case UUID")
        return found

    def hex64(self, name: str) -> str:
        """Return a member that must be a lower-case SHA-256."""
        found = self.text(name)
        if _HEX64.fullmatch(found) is None:
            self.defect(f"has a member {name} that is not a lower-case SHA-256")
        return found

    def texts(self, name: str) -> list[str]:
        """Return a member that must be a list of strings."""
        found = self.value(name)
        if not isinstance(found, list) or not all(isinstance(item, str) for item in found):
            self.defect(f"has a member {name} that is not a list of strings")
        assert isinstance(found, list)
        return [str(item) for item in found]

    def distinct_ids(self, name: str) -> list[str]:
        """Return a non-empty list of distinct record ids."""
        found = self.texts(name)
        if not found or len(set(found)) != len(found):
            self.defect(f"has a member {name} that is empty or names a record twice")
        return found


@dataclass(frozen=True)
class _Admitted:
    """The members of a ``record.admitted`` payload, checked for form."""

    id: str
    label: str
    seq: int
    fingerprint: str
    author: str
    recipients: tuple[str, ...]
    exchange: str
    kind: str
    causes: tuple[str, ...]
    refs: tuple[JsonObject, ...]

    @classmethod
    def read(cls, payload: _Payload, auditor: _Auditor) -> _Admitted:
        """Read and check the payload against the journal so far."""
        payload.members(
            "id",
            "label",
            "fingerprint",
            "author",
            "recipients",
            "exchange",
            "kind",
            "causes",
            "refs",
        )
        record_id = payload.uuid("id")
        if auditor.known_record(record_id):
            payload.defect(f"admits {record_id} a second time")
        author = payload.text("author")
        if not auditor.enrolled(author):
            payload.defect(f"has the author {author!r}, who was not enrolled before")
        seq = auditor.next_seq(author)
        label = payload.text("label")
        if label != f"{author}-{seq}":
            payload.defect(f"labels the record {label!r}, not {author}-{seq}")
        return cls(
            id=record_id,
            label=label,
            seq=seq,
            fingerprint=payload.hex64("fingerprint"),
            author=author,
            recipients=_recipients(payload, auditor, author),
            exchange=payload.uuid("exchange"),
            kind=_kind(payload),
            causes=_causes(payload),
            refs=_refs(payload),
        )


def _recipients(payload: _Payload, auditor: _Auditor, author: str) -> tuple[str, ...]:
    """1 to 16 enrolled names, distinct, ascending, without the author."""
    names = payload.texts("recipients")
    if not 1 <= len(names) <= v.RECIPIENTS_MAX:
        payload.defect(f"has {len(names)} recipients")
    if names != sorted(set(names)):
        payload.defect("has recipients that are repeated or out of order")
    if author in names:
        payload.defect("addresses its own author")
    for name in names:
        if not auditor.enrolled(name):
            payload.defect(f"addresses {name!r}, who was not enrolled before")
    return tuple(names)


def _kind(payload: _Payload) -> str:
    """One of the six kinds."""
    kind = payload.text("kind")
    if kind not in v.KINDS:
        payload.defect(f"has the unknown kind {kind!r}")
    return kind


def _causes(payload: _Payload) -> tuple[str, ...]:
    """0 to 16 distinct record ids."""
    causes = payload.texts("causes")
    if len(causes) > v.CAUSES_MAX or len(set(causes)) != len(causes):
        payload.defect("has too many causes or names a cause twice")
    if any(_UUID.fullmatch(cause) is None for cause in causes):
        payload.defect("has a cause that is not a lower-case UUID")
    return tuple(causes)


def _refs(payload: _Payload) -> tuple[JsonObject, ...]:
    """0 to 8 objects with a distinct digest and a size."""
    items = payload.value("refs")
    if not isinstance(items, list) or len(items) > v.REFS_MAX:
        payload.defect("has refs that are not a list of at most 8")
    assert isinstance(items, list)
    refs: list[JsonObject] = []
    for item in items:
        if not isinstance(item, dict) or set(item) not in (
            {"sha256", "size"},
            {"sha256", "size", "name"},
        ):
            payload.defect("has a ref that is not an object with sha256 and size")
        assert isinstance(item, dict)
        digest = item["sha256"]
        size = item["size"]
        if not isinstance(digest, str) or _HEX64.fullmatch(digest) is None:
            payload.defect("has a ref whose sha256 is not a lower-case SHA-256")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            payload.defect("has a ref whose size is not a non-negative integer")
        if "name" in item:
            name = item["name"]
            if not isinstance(name, str) or not v.is_file_name(name):
                payload.defect("has a ref with an invalid file name")
        refs.append(item)
    if len({_str(ref["sha256"]) for ref in refs}) != len(refs):
        payload.defect("cites one artifact twice")
    return tuple(refs)


def _record_problem(value: JsonValue, admitted: _Admitted) -> str | None:
    """Return how a stored record differs from its admission event or from section 4.1."""
    assert isinstance(value, dict)
    if value.keys() - {"subject"} != _RECORD_MEMBERS:
        return "has missing or unexpected members"
    if "subject" in value:
        subject = value["subject"]
        if (
            not isinstance(subject, str)
            or not 1 <= len(subject) <= v.SUBJECT_CHARACTERS
            or subject.isspace()
            or re.search(r"[\x00-\x1f\x7f\x85\u2028\u2029]", subject)
        ):
            return "has an invalid subject"
    expected: dict[str, JsonValue] = {
        "axs": v.PROTOCOL,
        "id": admitted.id,
        "author": admitted.author,
        "recipients": list(admitted.recipients),
        "exchange": admitted.exchange,
        "kind": admitted.kind,
        "causes": list(admitted.causes),
        "refs": list(admitted.refs),
    }
    for name, member in expected.items():
        if canonical(value[name]) != canonical(member):
            return f"differs from its event in member {name}"
    return _body_problem(value["body"])


def _body_problem(body: JsonValue) -> str | None:
    """A body is text of 1 to 65,536 UTF-8 bytes, not blank, without NUL."""
    if not isinstance(body, str):
        return "has a body that is not text"
    if not 1 <= len(body.encode("utf-8")) <= v.BODY_BYTES:
        return f"has a body outside 1 to {v.BODY_BYTES:,} bytes"
    if "\x00" in body or set(body) <= _WHITE_SPACE:
        return "has a body that is only white space or holds NUL"
    return None
