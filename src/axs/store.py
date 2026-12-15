"""The SQLite store of a commons: schema, connection settings, transactions and queries.

Writes run in ``BEGIN IMMEDIATE`` transactions and append their journal event in the same
transaction; reads run in plain read transactions on connections that cannot write.
"""

from __future__ import annotations

import contextlib
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from axs import vocabulary as v
from axs.canonical import JsonObject, canonical, parse
from axs.fault import fault_point
from axs.journal import GENESIS_PREVIOUS, event_hash
from axs.outcome import COMMITTED_NO, COMMITTED_UNKNOWN, FailureError, Progress
from axs.record import is_uuid
from axs.rules import (
    Admission,
    AdmissionFacts,
    Admit,
    Candidate,
    CauseFacts,
    EnrollmentFacts,
    SignalFacts,
    asks,
    recipient_answer,
    record_id_of,
)

DATABASE = "commons.sqlite"
SCHEMA_VERSION = 2
APPLICATION_ID = int.from_bytes(b"AXS1", "big")
BUSY_TIMEOUT_SECONDS = 10.0
NOTE_BUSY_TIMEOUT_SECONDS = 1.0
MINIMUM_SQLITE = (3, 37, 0)

KEPT_TABLES = (
    """CREATE TABLE skips (
        id INTEGER PRIMARY KEY,
        participant TEXT NOT NULL,
        record_id TEXT NOT NULL,
        position INTEGER NOT NULL,
        at_ms INTEGER NOT NULL
    ) STRICT""",
    """CREATE TABLE markers (
        participant TEXT NOT NULL REFERENCES participants(name),
        marker TEXT NOT NULL,
        first INTEGER NOT NULL,
        last INTEGER NOT NULL,
        events INTEGER NOT NULL,
        PRIMARY KEY (participant, marker)
    ) STRICT""",
)

SCHEMA = (
    """CREATE TABLE commons (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        id TEXT NOT NULL,
        name TEXT NOT NULL,
        created_at_ms INTEGER NOT NULL
    ) STRICT""",
    """CREATE TABLE events (
        position INTEGER PRIMARY KEY,
        at_ms INTEGER NOT NULL,
        type TEXT NOT NULL,
        payload TEXT NOT NULL,
        previous TEXT NOT NULL,
        hash TEXT NOT NULL
    ) STRICT""",
    """CREATE TABLE participants (
        name TEXT PRIMARY KEY,
        runtime TEXT NOT NULL,
        key_sha256 TEXT NOT NULL,
        signal_command TEXT,
        enrolled_position INTEGER NOT NULL UNIQUE REFERENCES events (position)
    ) STRICT""",
    """CREATE TABLE records (
        id TEXT PRIMARY KEY,
        label TEXT NOT NULL UNIQUE,
        author TEXT NOT NULL REFERENCES participants (name),
        seq INTEGER NOT NULL,
        exchange TEXT NOT NULL,
        kind TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        bytes BLOB NOT NULL,
        position INTEGER NOT NULL UNIQUE REFERENCES events (position),
        admitted_at_ms INTEGER NOT NULL,
        UNIQUE (author, seq)
    ) STRICT""",
    "CREATE INDEX records_by_exchange ON records (exchange, position)",
    "CREATE INDEX records_by_author ON records (author, position)",
    """CREATE TABLE causes (
        record_id TEXT NOT NULL REFERENCES records (id),
        ordinal INTEGER NOT NULL,
        cause_id TEXT NOT NULL REFERENCES records (id),
        PRIMARY KEY (record_id, ordinal)
    ) STRICT, WITHOUT ROWID""",
    "CREATE INDEX causes_by_cause ON causes (cause_id, record_id)",
    """CREATE TABLE recipients (
        record_id TEXT NOT NULL REFERENCES records (id),
        recipient TEXT NOT NULL REFERENCES participants (name),
        author TEXT NOT NULL,
        record_position INTEGER NOT NULL,
        asking INTEGER NOT NULL,
        state TEXT NOT NULL,
        presented_position INTEGER REFERENCES events (position),
        presented_at_ms INTEGER,
        received_position INTEGER REFERENCES events (position),
        received_at_ms INTEGER,
        answered_position INTEGER REFERENCES events (position),
        PRIMARY KEY (record_id, recipient)
    ) STRICT, WITHOUT ROWID""",
    "CREATE INDEX recipients_by_state ON recipients (recipient, state, record_position)",
    "CREATE INDEX recipients_by_position ON recipients (recipient, record_position)",
    """CREATE INDEX receptions_by_recipient ON recipients (recipient, received_position)
        WHERE received_position IS NOT NULL""",
    """CREATE INDEX owed_by_recipient ON recipients (recipient, record_position)
        WHERE asking = 1 AND answered_position IS NULL""",
    """CREATE INDEX owed_to_author ON recipients (author, record_position, recipient)
        WHERE asking = 1 AND answered_position IS NULL""",
    """CREATE TABLE artifacts (
        sha256 TEXT PRIMARY KEY,
        size INTEGER NOT NULL,
        stored_by TEXT NOT NULL REFERENCES participants (name),
        position INTEGER NOT NULL UNIQUE REFERENCES events (position),
        stored_at_ms INTEGER NOT NULL
    ) STRICT""",
    """CREATE TABLE signals (
        nonce TEXT PRIMARY KEY,
        target TEXT NOT NULL REFERENCES participants (name),
        sender TEXT NOT NULL REFERENCES participants (name),
        intended_position INTEGER NOT NULL UNIQUE REFERENCES events (position),
        intended_at_ms INTEGER NOT NULL,
        outcome TEXT,
        outcome_position INTEGER UNIQUE REFERENCES events (position)
    ) STRICT""",
    "CREATE INDEX signals_by_target ON signals (target, intended_position)",
    """CREATE TABLE refusals (
        id INTEGER PRIMARY KEY,
        at_ms INTEGER NOT NULL,
        participant TEXT,
        command TEXT NOT NULL,
        code TEXT NOT NULL,
        detail TEXT NOT NULL
    ) STRICT""",
    "CREATE INDEX refusals_by_time ON refusals (at_ms)",
    *KEPT_TABLES,
)

_RECORD_COLUMNS = "id, label, author, exchange, kind, fingerprint, bytes, position, admitted_at_ms"
_SELECT_RECORD_BY_ID = f"SELECT {_RECORD_COLUMNS} FROM records WHERE id = ?"  # noqa: S608
_SELECT_RECORD_BY_LABEL = f"SELECT {_RECORD_COLUMNS} FROM records WHERE label = ?"  # noqa: S608
_SELECT_RECORDS_AFTER = (
    f"SELECT {_RECORD_COLUMNS} FROM records "  # noqa: S608
    "WHERE position > ? ORDER BY position LIMIT ?"
)
_SELECT_EXCHANGE_AFTER = (
    f"SELECT {_RECORD_COLUMNS} FROM records "  # noqa: S608
    "WHERE exchange = ? AND position > ? ORDER BY position LIMIT ?"
)
_SELECT_MINE_AFTER = (
    f"SELECT {_RECORD_COLUMNS} FROM records WHERE position IN ("  # noqa: S608
    " SELECT position FROM (SELECT position FROM records"
    "  WHERE author = :name AND position > :since ORDER BY position LIMIT :count)"
    " UNION"
    " SELECT position FROM (SELECT record_position AS position FROM recipients"
    "  WHERE recipient = :name AND record_position > :since"
    "  ORDER BY record_position LIMIT :count)"
    ") ORDER BY position LIMIT :count"
)
_SELECT_OWED_BY = (
    "SELECT r.id, r.label, r.kind, r.author, r.admitted_at_ms "
    "FROM recipients AS p JOIN records AS r ON r.id = p.record_id "
    "WHERE p.recipient = ? AND p.asking = 1 AND p.answered_position IS NULL "
    "ORDER BY p.record_position"
)
_SELECT_OWED_TO = (
    "SELECT r.id, r.label, r.kind, r.author, r.admitted_at_ms, p.recipient "
    "FROM recipients AS p JOIN records AS r ON r.id = p.record_id "
    "WHERE p.author = ? AND p.asking = 1 AND p.answered_position IS NULL "
    "ORDER BY p.record_position, p.recipient"
)
_SELECT_WORKLIST = (
    "SELECT r.id, r.label, r.author, r.exchange, r.kind, r.fingerprint, r.bytes, "
    "r.position, r.admitted_at_ms, "
    "p.state, p.presented_at_ms, p.asking, p.answered_position "
    "FROM recipients AS p INDEXED BY recipients_by_state "
    "JOIN records AS r ON r.id = p.record_id "
    "WHERE p.recipient = ? AND p.state IN (?, ?) ORDER BY p.record_position LIMIT ?"
)


def sqlite_supported() -> bool:
    """Return whether the linked SQLite has STRICT tables (3.37 or later)."""
    return sqlite3.sqlite_version_info >= MINIMUM_SQLITE


@dataclass(frozen=True)
class RecordRow:
    """An admitted record as stored, with its label, position and time."""

    id: str
    label: str
    author: str
    exchange: str
    kind: str
    fingerprint: str
    data: bytes
    position: int
    at_ms: int


@dataclass(frozen=True)
class RecipientRow:
    """One recipient's presentation, reception and answer for one record."""

    name: str
    state: str
    presented_position: int | None
    presented_at_ms: int | None
    received_position: int | None
    received_at_ms: int | None
    answered: bool


@dataclass(frozen=True)
class WorkItem:
    """One unreceived record of a worklist with the caller's state for it."""

    record: RecordRow
    state: str
    presented_at_ms: int | None
    my_answer: str | None


@dataclass(frozen=True)
class AskRow:
    id: str
    label: str
    kind: str
    author: str
    at_ms: int


@dataclass(frozen=True)
class OpenAsk:
    """A request or question with the recipients that have not answered it."""

    record: AskRow
    waiting_on: tuple[str, ...]


@dataclass(frozen=True)
class ParticipantRow:
    """An enrolled participant: its name, runtime and signal command (None: none)."""

    name: str
    runtime: str
    signal_command: tuple[str, ...] | None


@dataclass(frozen=True)
class ParticipantActivity:
    """What ``status`` shows for one participant, apart from its last read."""

    worklist: int
    oldest_unreceived_ms: int | None
    owed: int
    last_wrote_ms: int | None


def _int(value: object) -> int:
    """Return a stored integer."""
    assert isinstance(value, int), "the column holds an integer"
    return value


def _optional_int(value: object) -> int | None:
    """Return a stored integer or NULL."""
    return None if value is None else _int(value)


def _str(value: object) -> str:
    """Return a stored text."""
    assert isinstance(value, str), "the column holds text"
    return value


def _bytes(value: object) -> bytes:
    """Return a stored blob."""
    assert isinstance(value, bytes), "the column holds a blob"
    return value


def _ask_row(row: tuple[object, ...]) -> AskRow:
    return AskRow(_str(row[0]), _str(row[1]), _str(row[2]), _str(row[3]), _int(row[4]))


def _record_row(row: tuple[object, ...]) -> RecordRow:
    """Build a RecordRow from the columns of _RECORD_COLUMNS."""
    return RecordRow(
        id=_str(row[0]),
        label=_str(row[1]),
        author=_str(row[2]),
        exchange=_str(row[3]),
        kind=_str(row[4]),
        fingerprint=_str(row[5]),
        data=_bytes(row[6]),
        position=_int(row[7]),
        at_ms=_int(row[8]),
    )


def _is_busy(error: sqlite3.Error) -> bool:
    """Return whether SQLite reported the store locked by another connection."""
    code = getattr(error, "sqlite_errorcode", None)
    return isinstance(code, int) and code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def storage_failure(error: sqlite3.Error, committed: str) -> FailureError:
    """Map a SQLite error to failure ``storage_busy`` or ``storage_error``."""
    if _is_busy(error):
        return FailureError(
            v.STORAGE_BUSY,
            committed,
            "The store stayed locked longer than the wait limit.",
        )
    return FailureError(v.STORAGE_ERROR, committed, f"The store reported an error: {error}.")


def connect(
    folder: str,
    *,
    writable: bool,
    create: bool = False,
    timeout: float = BUSY_TIMEOUT_SECONDS,
) -> sqlite3.Connection:
    """Open the store of the commons in ``folder`` with the settings AXS requires.

    A writable connection uses the rollback journal with full synchronisation; any other
    connection is query-only. Raises failure ``commons_unavailable`` when it cannot be opened.
    """
    path = Path(folder, DATABASE).absolute()
    mode = "rwc" if create else "rw"
    try:
        conn = sqlite3.connect(
            f"{path.as_uri()}?mode={mode}",
            uri=True,
            timeout=timeout,
            isolation_level=None,
        )
    except sqlite3.Error as error:
        raise FailureError(
            v.COMMONS_UNAVAILABLE, COMMITTED_NO, f"The store {path} cannot be opened: {error}."
        ) from error
    try:
        if not create:
            _check_identity(conn, path)
        _configure(conn, writable=writable)
    except BaseException:
        conn.close()
        raise
    return conn


def _configure(conn: sqlite3.Connection, *, writable: bool) -> None:
    """Apply the connection settings of section 3.2."""
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        if writable:
            mode = conn.execute("PRAGMA journal_mode = DELETE").fetchone()
            conn.execute("PRAGMA synchronous = FULL")
            conn.execute("PRAGMA fullfsync = ON")
            if mode is None or str(mode[0]).lower() != "delete":
                raise FailureError(
                    v.UNSUPPORTED_PLATFORM,
                    COMMITTED_NO,
                    "The store cannot use the rollback journal.",
                )
        else:
            conn.execute("PRAGMA query_only = ON")
    except sqlite3.Error as error:
        if _is_busy(error):
            raise storage_failure(error, COMMITTED_NO) from error
        raise FailureError(
            v.COMMONS_UNAVAILABLE, COMMITTED_NO, f"The store cannot be used: {error}."
        ) from error


def _check_identity(conn: sqlite3.Connection, path: Path) -> None:
    """Refuse a database that is not an AXS 1 store of this schema version."""
    try:
        application = conn.execute("PRAGMA application_id").fetchone()
        version = conn.execute("PRAGMA user_version").fetchone()
    except sqlite3.DatabaseError as error:
        if isinstance(error, sqlite3.OperationalError) and _is_busy(error):
            raise storage_failure(error, COMMITTED_NO) from error
        raise FailureError(
            v.COMMONS_UNAVAILABLE, COMMITTED_NO, f"The store {path} is not a database: {error}."
        ) from error
    if application != (APPLICATION_ID,) or version not in ((1,), (SCHEMA_VERSION,)):
        raise FailureError(
            v.COMMONS_UNAVAILABLE,
            COMMITTED_NO,
            f"The store {path} is not an AXS 1 store of schema version {SCHEMA_VERSION}.",
        )


def create(folder: str, commons_id: str, name: str, at_ms: int) -> None:
    """Create the store of a new commons: schema, identity and the first journal event."""
    conn = connect(folder, writable=True, create=True)
    store = Store(conn, Progress())
    try:
        with store.writing():
            conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            for statement in SCHEMA:
                conn.execute(statement)
            conn.execute(
                "INSERT INTO commons (singleton, id, name, created_at_ms) VALUES (1, ?, ?, ?)",
                (commons_id, name, at_ms),
            )
            payload: JsonObject = {"id": commons_id, "name": name, "axs": v.PROTOCOL}
            store.append_event(v.EVENT_COMMONS_CREATED, payload, at_ms)
    finally:
        store.close()


def _upgrade(conn: sqlite3.Connection) -> None:
    """Check under the writer lock so competing first writes migrate just once."""
    version = conn.execute("PRAGMA user_version").fetchone()
    if version == (SCHEMA_VERSION,):
        return
    if version != (1,):
        raise FailureError(v.COMMONS_UNAVAILABLE, COMMITTED_NO, "Unsupported store version.")
    for statement in KEPT_TABLES:
        conn.execute(statement)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def note_refusal(
    folder: str, at_ms: int, participant: str | None, command: str, code: str, detail: str
) -> None:
    """Keep one refusal beside the journal, dropping all but the latest 4,096."""
    conn = connect(folder, writable=True, timeout=NOTE_BUSY_TIMEOUT_SECONDS)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO refusals (at_ms, participant, command, code, detail) "
            "VALUES (?, ?, ?, ?, ?)",
            (at_ms, participant, command, code, detail),
        )
        conn.execute(
            "DELETE FROM refusals WHERE id <= (SELECT max(id) FROM refusals) - ?",
            (v.REFUSALS_KEPT,),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()


class Transaction:
    """An open write transaction that commits once."""

    def __init__(self, conn: sqlite3.Connection, progress: Progress) -> None:
        """Wrap an open ``BEGIN IMMEDIATE`` transaction."""
        self._conn = conn
        self._progress = progress
        self.committed = False

    def commit(self) -> None:
        """Commit; a lock timeout leaves nothing committed, any other error leaves it unknown."""
        self._progress.commit_attempted = True
        try:
            self._conn.execute("COMMIT")
        except sqlite3.Error as error:
            if _is_busy(error):
                _rollback(self._conn)
                raise storage_failure(error, COMMITTED_NO) from error
            raise storage_failure(error, COMMITTED_UNKNOWN) from error
        self.committed = True


def _rollback(conn: sqlite3.Connection) -> None:
    """Roll back the open transaction, if any."""
    with contextlib.suppress(sqlite3.Error):
        conn.execute("ROLLBACK")


class Store:
    """One open connection to a commons store, with its transactions and queries."""

    def __init__(self, conn: sqlite3.Connection, progress: Progress) -> None:
        """Wrap an open connection; ``progress`` learns when a commit is attempted."""
        self.conn = conn
        self.progress = progress
        self.session: tuple[str, str] | None = None

    @classmethod
    def open(cls, folder: str, progress: Progress, *, writable: bool) -> Store:
        """Open the store of the commons in ``folder``."""
        return cls(connect(folder, writable=writable), progress)

    def close(self) -> None:
        """Close the connection."""
        self.conn.close()

    @contextlib.contextmanager
    def reading(self) -> Iterator[None]:
        """Run the block in one read transaction: every query sees one journal position."""
        try:
            self.conn.execute("BEGIN")
        except sqlite3.Error as error:
            raise storage_failure(error, COMMITTED_NO) from error
        try:
            yield
        except sqlite3.Error as error:
            raise storage_failure(error, COMMITTED_NO) from error
        finally:
            _rollback(self.conn)

    @contextlib.contextmanager
    def writing(self) -> Iterator[Transaction]:
        """Run the block in one ``BEGIN IMMEDIATE`` transaction, committed at its end.

        Any exception rolls the transaction back unless it already committed.
        """
        try:
            self.conn.execute("BEGIN IMMEDIATE")
        except sqlite3.Error as error:
            raise storage_failure(error, COMMITTED_NO) from error
        transaction = Transaction(self.conn, self.progress)
        try:
            yield transaction
            if not transaction.committed:
                transaction.commit()
        except sqlite3.Error as error:
            if transaction.committed:
                raise storage_failure(error, COMMITTED_UNKNOWN) from error
            _rollback(self.conn)
            raise storage_failure(error, COMMITTED_NO) from error
        except BaseException:
            if not transaction.committed:
                _rollback(self.conn)
            raise

    def limit_poll_wait(self, remaining: float) -> bool:
        """Cap the next lock wait and report whether the poll deadline sets the limit."""
        milliseconds = int(1000 * max(0.0, min(remaining, BUSY_TIMEOUT_SECONDS)))
        try:
            self.conn.execute(f"PRAGMA busy_timeout = {milliseconds}")
        except sqlite3.Error as error:
            raise storage_failure(error, COMMITTED_NO) from error
        return remaining <= BUSY_TIMEOUT_SECONDS

    def data_version(self) -> int:
        """Return a number that changes whenever another connection commits."""
        try:
            row = self._one("PRAGMA data_version", ())
        except sqlite3.Error as error:
            raise storage_failure(error, COMMITTED_NO) from error
        assert row is not None
        return _int(row[0])

    # Rows.

    def _one(self, sql: str, params: tuple[object, ...]) -> tuple[object, ...] | None:
        """Return the first row of a query, or None."""
        row: tuple[object, ...] | None = self.conn.execute(sql, params).fetchone()
        return row

    def _rows(
        self, sql: str, params: tuple[object, ...] | dict[str, object]
    ) -> Iterator[tuple[object, ...]]:
        """Yield the rows of a query."""
        yield from self.conn.execute(sql, params)

    def _value(self, sql: str, params: tuple[object, ...]) -> object:
        """Return the first column of the first row of a query, or None."""
        row = self._one(sql, params)
        return None if row is None else row[0]

    # Journal.

    def head(self) -> tuple[int, str]:
        """Return the position and hash of the latest event."""
        row = self._one("SELECT position, hash FROM events ORDER BY position DESC LIMIT 1", ())
        if row is None:
            return 0, GENESIS_PREVIOUS
        return _int(row[0]), _str(row[1])

    def append_event(self, event_type: str, payload: JsonObject, at_ms: int) -> int:
        """Append one event after the current head and return its position."""
        _upgrade(self.conn)
        position, previous = self.head()
        position += 1
        digest = event_hash(position, at_ms, event_type, payload, previous)
        self.conn.execute(
            "INSERT INTO events (position, at_ms, type, payload, previous, hash) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (position, at_ms, event_type, canonical(payload).decode("utf-8"), previous, digest),
        )
        if self.session is not None:
            self.conn.execute(
                "INSERT INTO markers (participant, marker, first, last, events) "
                "VALUES (?, ?, ?, ?, 1) ON CONFLICT (participant, marker) "
                "DO UPDATE SET last = excluded.last, events = events + 1",
                (*self.session, position, position),
            )
        return position

    # Commons and participants.

    def commons_identity(self) -> tuple[str, str]:
        """Return the commons id and name."""
        row = self._one("SELECT id, name FROM commons WHERE singleton = 1", ())
        if row is None:
            raise FailureError(v.COMMONS_UNAVAILABLE, COMMITTED_NO, "The store names no commons.")
        return _str(row[0]), _str(row[1])

    def enrollment_facts(self, name: str) -> EnrollmentFacts:
        """Return the commons id and the stored key digest of ``name``."""
        commons_id, _ = self.commons_identity()
        key = self._value("SELECT key_sha256 FROM participants WHERE name = ?", (name,))
        return EnrollmentFacts(commons_id, None if key is None else _str(key))

    def is_enrolled(self, name: str) -> bool:
        """Return whether ``name`` is enrolled."""
        return self._one("SELECT 1 FROM participants WHERE name = ?", (name,)) is not None

    def participants(self) -> list[ParticipantRow]:
        """Return every enrolled participant, by name."""
        rows = self._rows(
            "SELECT name, runtime, signal_command FROM participants ORDER BY name", ()
        )
        return [ParticipantRow(_str(row[0]), _str(row[1]), _command(row[2])) for row in rows]

    def participant(self, name: str) -> ParticipantRow | None:
        """Return one enrolled participant, or None."""
        row = self._one(
            "SELECT name, runtime, signal_command FROM participants WHERE name = ?", (name,)
        )
        return None if row is None else ParticipantRow(_str(row[0]), _str(row[1]), _command(row[2]))

    def enroll(
        self, name: str, runtime: str, key_sha256: str, command: tuple[str, ...] | None, at_ms: int
    ) -> None:
        """Enroll a participant and journal it."""
        payload: JsonObject = {"name": name, "runtime": runtime, "signals": command is not None}
        position = self.append_event(v.EVENT_PARTICIPANT_ENROLLED, payload, at_ms)
        self.conn.execute(
            "INSERT INTO participants "
            "(name, runtime, key_sha256, signal_command, enrolled_position) "
            "VALUES (?, ?, ?, ?, ?)",
            (name, runtime, key_sha256, _command_text(command), position),
        )

    def set_signal(self, name: str, command: tuple[str, ...] | None, at_ms: int) -> None:
        """Set or remove a participant's signal command and journal it."""
        payload: JsonObject = {"name": name, "signals": command is not None}
        self.append_event(v.EVENT_SIGNAL_SET, payload, at_ms)
        self.conn.execute(
            "UPDATE participants SET signal_command = ? WHERE name = ?",
            (_command_text(command), name),
        )

    # Records.

    def record(self, reference: str) -> RecordRow | None:
        """Return the record a RECORD argument names (an id, else a label), or None."""
        if not reference.isascii():
            return None
        record_id = record_id_of(reference)
        if record_id is not None:
            row = self._one(_SELECT_RECORD_BY_ID, (record_id,))
        else:
            row = self._one(_SELECT_RECORD_BY_LABEL, (reference,))
        return None if row is None else _record_row(row)

    def recipient_rows(self, record_id: str) -> list[RecipientRow]:
        """Return each recipient's state for a record, by name."""
        rows = self._rows(
            "SELECT recipient, state, presented_position, presented_at_ms, received_position, "
            "received_at_ms, answered_position FROM recipients WHERE record_id = ? "
            "ORDER BY recipient",
            (record_id,),
        )
        return [
            RecipientRow(
                name=_str(row[0]),
                state=_str(row[1]),
                presented_position=_optional_int(row[2]),
                presented_at_ms=_optional_int(row[3]),
                received_position=_optional_int(row[4]),
                received_at_ms=_optional_int(row[5]),
                answered=row[6] is not None,
            )
            for row in rows
        ]

    def recipient_state(self, record_id: str, name: str) -> str | None:
        """Return ``name``'s state for a record, or None if it is not a recipient."""
        state = self._value(
            "SELECT state FROM recipients WHERE record_id = ? AND recipient = ?", (record_id, name)
        )
        return None if state is None else _str(state)

    def still_owed(self, record_id: str, author: str) -> list[str]:
        rows = self._rows(
            "SELECT r.label FROM causes AS c JOIN records AS r ON r.id = c.cause_id "
            "JOIN recipients AS p ON p.record_id = r.id WHERE c.record_id = ? "
            "AND p.recipient = ? AND p.asking = 1 AND p.answered_position IS NULL "
            "ORDER BY r.position",
            (record_id, author),
        )
        return [_str(row[0]) for row in rows]

    def recipient_names(self, record_id: str) -> tuple[str, ...]:
        """Return the recipients of a record in ascending order."""
        rows = self._rows(
            "SELECT recipient FROM recipients WHERE record_id = ? ORDER BY recipient", (record_id,)
        )
        return tuple(_str(row[0]) for row in rows)

    def citing_labels(
        self, record_id: str, kind: str, author: str, *, limit: int = -1
    ) -> list[str]:
        """Return the labels, in admission order, of ``author``'s records of ``kind`` citing one."""
        rows = self._rows(
            "SELECT r.label FROM causes AS c JOIN records AS r ON r.id = c.record_id "
            "WHERE c.cause_id = ? AND r.kind = ? AND r.author = ? ORDER BY r.position LIMIT ?",
            (record_id, kind, author, limit),
        )
        return [_str(row[0]) for row in rows]

    def releases(self, record_id: str, author: str) -> dict[str, list[str]]:
        rows = self._rows(
            "SELECT p.recipient, r.label FROM causes c JOIN records r ON r.id = c.record_id "
            "JOIN recipients p ON p.record_id = r.id "
            "WHERE c.cause_id = ? AND r.kind = ? AND r.author = ? ORDER BY r.position",
            (record_id, v.KIND_RELEASE, author),
        )
        labels: dict[str, list[str]] = {}
        for recipient, label in rows:
            labels.setdefault(_str(recipient), []).append(_str(label))
        return labels

    def records_after(self, since: int, count: int) -> Iterator[RecordRow]:
        """Return records admitted after a journal position, in admission order."""
        return map(_record_row, self._rows(_SELECT_RECORDS_AFTER, (since, count)))

    def records_of_exchange(self, exchange: str, since: int, count: int) -> Iterator[RecordRow]:
        """Return the records of an exchange admitted after a position, in admission order."""
        rows = self._rows(_SELECT_EXCHANGE_AFTER, (exchange, since, count))
        return map(_record_row, rows)

    def records_of(self, name: str, since: int, count: int) -> Iterator[RecordRow]:
        """Return records written by or sent to ``name`` after a position, in admission order."""
        rows = self._rows(_SELECT_MINE_AFTER, {"name": name, "since": since, "count": count})
        return map(_record_row, rows)

    def record_count(self) -> int:
        """Return the number of admitted records."""
        return _int(self._value("SELECT count(*) FROM records", ()))

    # Admission.

    def admission_facts(self, candidate: Candidate, caller: str) -> AdmissionFacts:
        """Gather every fact the admission rules need for ``candidate``."""
        recipients = candidate.recipients[: v.RECIPIENTS_MAX]
        causes: dict[str, CauseFacts] = {}
        for reference in candidate.causes[: v.CAUSES_MAX]:
            cause = self._cause_facts(reference)
            if cause is not None:
                causes[reference] = cause
        sizes: dict[str, int] = {}
        for ref in candidate.refs[: v.REFS_MAX]:
            size = self.artifact_size(ref.sha256)
            if size is not None:
                sizes[ref.sha256] = size
        return AdmissionFacts(
            caller=caller,
            existing=self.admission(candidate.id) if is_uuid(candidate.id) else None,
            enrolled_recipients=frozenset(
                name for name in recipients if v.is_name(name) and self.is_enrolled(name)
            ),
            causes=causes,
            artifact_sizes=sizes,
            unreceived={
                name: self.unreceived_count(name) for name in recipients if v.is_name(name)
            },
        )

    def _cause_facts(self, reference: str) -> CauseFacts | None:
        """Return what the rules need about one cause, or None if it is not admitted."""
        row = self.record(reference)
        if row is None:
            return None
        return CauseFacts(
            id=row.id,
            label=row.label,
            exchange=row.exchange,
            kind=row.kind,
            author=row.author,
            recipients=self.recipient_names(row.id),
        )

    def admission(self, record_id: str) -> Admission | None:
        """Return the admission of a record id, or None."""
        row = self._one(_SELECT_RECORD_BY_ID, (record_id,))
        if row is None:
            return None
        found = _record_row(row)
        return Admission(found.id, found.label, found.fingerprint, found.position, found.at_ms)

    def admit(self, decision: Admit, at_ms: int) -> Admission:
        """Admit a record: label it, store its bytes, journal it, and address it."""
        record = decision.record
        seq = _optional_int(
            self._value("SELECT max(seq) FROM records WHERE author = ?", (record.author,))
        )
        seq = (seq or 0) + 1
        label = f"{record.author}-{seq}"
        payload: JsonObject = {
            "id": record.id,
            "label": label,
            "fingerprint": decision.fingerprint,
            "author": record.author,
            "recipients": list(record.recipients),
            "exchange": record.exchange,
            "kind": record.kind,
            "causes": list(record.causes),
            "refs": [ref.to_json() for ref in record.refs],
        }
        position = self.append_event(v.EVENT_RECORD_ADMITTED, payload, at_ms)
        self.conn.execute(
            "INSERT INTO records (id, label, author, seq, exchange, kind, fingerprint, bytes, "
            "position, admitted_at_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record.id,
                label,
                record.author,
                seq,
                record.exchange,
                record.kind,
                decision.fingerprint,
                decision.data,
                position,
                at_ms,
            ),
        )
        self.conn.executemany(
            "INSERT INTO causes (record_id, ordinal, cause_id) VALUES (?, ?, ?)",
            [(record.id, ordinal, cause) for ordinal, cause in enumerate(record.causes)],
        )
        self.conn.executemany(
            "INSERT INTO recipients (record_id, recipient, author, record_position, asking, state) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    record.id,
                    name,
                    record.author,
                    position,
                    int(asks(record.kind)),
                    v.STATE_ADMITTED,
                )
                for name in record.recipients
            ],
        )
        if record.kind == v.KIND_RESULT:
            self.conn.executemany(
                "UPDATE recipients SET answered_position = ? WHERE record_id = ? AND recipient = ? "
                "AND answered_position IS NULL AND EXISTS "
                "(SELECT 1 FROM records WHERE id = recipients.record_id AND kind IN (?, ?))",
                [(position, cause, record.author, *v.ASKING_KINDS) for cause in record.causes],
            )
        elif record.kind == v.KIND_RELEASE:
            self.conn.execute(
                "UPDATE recipients SET asking = 0 WHERE author = ? AND asking = 1 "
                "AND answered_position IS NULL "
                "AND record_id IN (SELECT cause_id FROM causes WHERE record_id = ?) "
                "AND recipient IN (SELECT recipient FROM recipients WHERE record_id = ?)",
                (record.author, record.id, record.id),
            )
        return Admission(record.id, label, decision.fingerprint, position, at_ms)

    def worklist(self, name: str, count: int) -> Iterator[WorkItem]:
        """Return the oldest records addressed to ``name`` that it has not received."""
        rows = self._rows(_SELECT_WORKLIST, (name, v.STATE_ADMITTED, v.STATE_PRESENTED, count))
        for row in rows:
            record = _record_row(row)
            answer = None
            if asks(record.kind):
                # A release clears asking. A later result still takes precedence.
                answer = recipient_answer(answered=row[12] is not None, released=row[11] == 0)
            yield WorkItem(record, _str(row[9]), _optional_int(row[10]), answer)

    def unreceived_count(self, name: str) -> int:
        """Return how many records addressed to ``name`` it has not received."""
        return _int(
            self._value(
                "SELECT count(*) FROM recipients WHERE recipient = ? AND state IN (?, ?)",
                (name, v.STATE_ADMITTED, v.STATE_PRESENTED),
            )
        )

    def unpresented_count(self, name: str) -> int:
        """Return how many records addressed to ``name`` were never presented to it."""
        return _int(
            self._value(
                "SELECT count(*) FROM recipients WHERE recipient = ? AND state = ?",
                (name, v.STATE_ADMITTED),
            )
        )

    def present(self, name: str, record_ids: list[str], at_ms: int) -> None:
        """Record the first presentation of records to ``name`` in one event."""
        payload: JsonObject = {"to": name, "records": list(record_ids)}
        position = self.append_event(v.EVENT_RECORD_PRESENTED, payload, at_ms)
        self.conn.executemany(
            "UPDATE recipients SET state = ?, presented_position = ?, presented_at_ms = ? "
            "WHERE record_id = ? AND recipient = ?",
            [(v.STATE_PRESENTED, position, at_ms, record_id, name) for record_id in record_ids],
        )

    def receive(self, name: str, record_ids: list[str], at_ms: int) -> None:
        """Record that ``name`` holds records, in one event."""
        payload: JsonObject = {"by": name, "records": list(record_ids)}
        position = self.append_event(v.EVENT_RECORD_RECEIVED, payload, at_ms)
        for index, record_id in enumerate(record_ids):
            self.conn.execute(
                "UPDATE recipients SET state = ?, received_position = ?, received_at_ms = ? "
                "WHERE record_id = ? AND recipient = ?",
                (v.STATE_RECEIVED, position, at_ms, record_id, name),
            )
            if index == 0:
                fault_point("die_after_first_receive_row")

    def owed_by(self, name: str) -> Iterator[AskRow]:
        """Yield the requests and questions addressed to ``name`` that it has not answered."""
        return map(_ask_row, self._rows(_SELECT_OWED_BY, (name,)))

    def owed_by_count(self, name: str) -> int:
        """Return how many requests and questions addressed to ``name`` it has not answered."""
        return _int(
            self._value(
                "SELECT count(*) FROM recipients WHERE recipient = ? AND asking = 1 "
                "AND answered_position IS NULL",
                (name,),
            )
        )

    def owed_to(self, name: str) -> Iterator[OpenAsk]:
        """Yield each open ask in admission order with its remaining recipients."""
        ask: AskRow | None = None
        waiting: list[str] = []
        for row in self._rows(_SELECT_OWED_TO, (name,)):
            if ask is None or ask.id != row[0]:
                if ask is not None:
                    yield OpenAsk(ask, tuple(waiting))
                ask = _ask_row(row)
                waiting = []
            waiting.append(_str(row[5]))
        if ask is not None:
            yield OpenAsk(ask, tuple(waiting))

    def owed_to_count(self, name: str) -> int:
        """Return how many of ``name``'s requests and questions are still open."""
        return _int(
            self._value(
                "SELECT count(DISTINCT record_id) FROM recipients WHERE author = ? AND asking = 1 "
                "AND answered_position IS NULL",
                (name,),
            )
        )

    def activity(self, name: str) -> ParticipantActivity:
        """Return the worklist, oldest unreceived, owed answers and last write of ``name``."""
        oldest = self._value(
            "SELECT r.admitted_at_ms FROM recipients AS p INDEXED BY recipients_by_state "
            "JOIN records AS r ON r.id = p.record_id "
            "WHERE p.recipient = ? AND p.state IN (?, ?) ORDER BY p.record_position LIMIT 1",
            (name, v.STATE_ADMITTED, v.STATE_PRESENTED),
        )
        admitted = self._value(
            "SELECT admitted_at_ms FROM records WHERE author = ? ORDER BY position DESC LIMIT 1",
            (name,),
        )
        received = self._value(
            "SELECT received_at_ms FROM recipients WHERE recipient = ? "
            "AND received_position IS NOT NULL ORDER BY received_position DESC LIMIT 1",
            (name,),
        )
        writes = [_int(value) for value in (admitted, received) if value is not None]
        return ParticipantActivity(
            worklist=self.unreceived_count(name),
            oldest_unreceived_ms=_optional_int(oldest),
            owed=self.owed_by_count(name),
            last_wrote_ms=max(writes) if writes else None,
        )

    # Artifacts.

    def artifact_size(self, sha256: str) -> int | None:
        """Return the size of a stored artifact, or None."""
        return _optional_int(self._value("SELECT size FROM artifacts WHERE sha256 = ?", (sha256,)))

    def artifact_count(self) -> int:
        """Return the number of stored artifacts."""
        return _int(self._value("SELECT count(*) FROM artifacts", ()))

    def store_artifact(self, sha256: str, size: int, by: str, at_ms: int) -> None:
        """Record a stored artifact and journal it."""
        payload: JsonObject = {"sha256": sha256, "size": size, "by": by}
        position = self.append_event(v.EVENT_ARTIFACT_STORED, payload, at_ms)
        self.conn.execute(
            "INSERT INTO artifacts (sha256, size, stored_by, position, stored_at_ms) "
            "VALUES (?, ?, ?, ?, ?)",
            (sha256, size, by, position, at_ms),
        )

    # Signals.

    def configured_targets(self, record_id: str) -> list[str]:
        rows = self._rows(
            "SELECT p.name FROM recipients r JOIN participants p ON p.name = r.recipient "
            "WHERE r.record_id = ? AND p.signal_command IS NOT NULL ORDER BY p.name",
            (record_id,),
        )
        return [_str(row[0]) for row in rows]

    def bound_wait(self, deadline: float) -> None:
        seconds = min(BUSY_TIMEOUT_SECONDS, deadline - time.monotonic())
        if seconds <= 0:
            raise TimeoutError("The admission signal deadline passed.")
        self.conn.execute(f"PRAGMA busy_timeout = {int(seconds * 1000)}")

    def signal_facts(self, target: str) -> SignalFacts:
        """Return whether ``target`` is enrolled, has a signal command, and when last signalled."""
        found = self.participant(target)
        last = self._value(
            "SELECT intended_at_ms FROM signals WHERE target = ? "
            "ORDER BY intended_position DESC LIMIT 1",
            (target,),
        )
        return SignalFacts(
            enrolled=found is not None,
            has_command=found is not None and found.signal_command is not None,
            last_intended_at_ms=_optional_int(last),
        )

    def intend_signal(
        self, nonce: str, target: str, sender: str, at_ms: int, *, record: str | None = None
    ) -> None:
        """Journal the intent to signal ``target``."""
        payload: JsonObject = {"nonce": nonce, "to": target, "by": sender}
        if record is not None:
            payload["record"] = record
        position = self.append_event(v.EVENT_SIGNAL_INTENDED, payload, at_ms)
        self.conn.execute(
            "INSERT INTO signals (nonce, target, sender, intended_position, intended_at_ms) "
            "VALUES (?, ?, ?, ?, ?)",
            (nonce, target, sender, position, at_ms),
        )

    def signal_outcome(self, nonce: str, outcome: str, at_ms: int) -> None:
        """Journal the outcome of a signal."""
        payload: JsonObject = {"nonce": nonce, "outcome": outcome}
        position = self.append_event(v.EVENT_SIGNAL_OUTCOME, payload, at_ms)
        self.conn.execute(
            "UPDATE signals SET outcome = ?, outcome_position = ? WHERE nonce = ?",
            (outcome, position, nonce),
        )

    def keep_skips(self, admission: Admission, skipped: tuple[str, ...]) -> None:
        self.conn.executemany(
            "INSERT INTO skips (participant, record_id, position, at_ms) VALUES (?, ?, ?, ?)",
            [(name, admission.id, admission.position, admission.at_ms) for name in skipped],
        )
        self.conn.execute(
            "DELETE FROM skips WHERE id <= (SELECT max(id) FROM skips) - ?", (v.SKIPS_KEPT,)
        )

    def marker_history(self) -> Iterator[tuple[str, str, int, int, int]]:
        if self._one("PRAGMA user_version", ()) == (1,):
            return
        rows = self._rows(
            "SELECT participant, marker, first, last, events FROM markers ORDER BY last DESC", ()
        )
        for name, marker, first, last, count in rows:
            yield _str(name), _str(marker), _int(first), _int(last), _int(count)

    def skip_history(self) -> Iterator[tuple[str, int, int]]:
        if self._one("PRAGMA user_version", ()) == (1,):
            return
        rows = self._rows("SELECT participant, position, at_ms FROM skips ORDER BY id", ())
        for name, position, at_ms in rows:
            yield _str(name), _int(position), _int(at_ms)

    def signal_history(self) -> Iterator[tuple[str, str, int, str]]:
        rows = self._rows(
            "SELECT sender, target, intended_at_ms, outcome FROM signals "
            "ORDER BY intended_position",
            (),
        )
        for sender, target, at_ms, outcome in rows:
            yield (
                _str(sender),
                _str(target),
                _int(at_ms),
                v.OUTCOME_UNKNOWN if outcome is None else _str(outcome),
            )

    def kept_refusals(self) -> Iterator[tuple[str, str, str, int]]:
        rows = self._rows(
            "SELECT participant, command, code, at_ms FROM refusals "
            "WHERE participant IS NOT NULL ORDER BY id",
            (),
        )
        for participant, command, code, at_ms in rows:
            yield _str(participant), _str(command), _str(code), _int(at_ms)

    def refusal_counts(self, since_ms: int) -> dict[str, int]:
        """Return the number of kept refusals per code since a time."""
        rows = self._rows(
            "SELECT code, count(*) FROM refusals WHERE at_ms >= ? GROUP BY code ORDER BY code",
            (since_ms,),
        )
        return {_str(row[0]): _int(row[1]) for row in rows}


def _command(value: object) -> tuple[str, ...] | None:
    """Return a stored signal command."""
    if value is None:
        return None
    parsed = parse(_str(value).encode("utf-8"))
    assert isinstance(parsed, list), "a stored signal command is a JSON array"
    return tuple(_str(item) for item in parsed)


def _command_text(command: tuple[str, ...] | None) -> str | None:
    """Return the stored form of a signal command."""
    return None if command is None else canonical(list(command)).decode("utf-8")
