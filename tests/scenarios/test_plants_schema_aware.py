"""G3, G7, G10 planted violations that need the store's schema.

The specification does not give the schema of commons.sqlite.  These plants
discover table and column names read-only with sqlite3 and skip, with the
reason, when the table or column they need is not found (AMBIGUITIES.md).  Every plant first
shows that the audit passes on the same commons, then changes one thing,
checks that the change landed, and requires the audit not to pass.
"""

from __future__ import annotations

import re
import sqlite3

from .harness import ScenarioCase

JOURNAL = (r"journal", r"event")
DERIVED = (
    r"record",
    r"recipient",
    r"present",
    r"recei",
    r"recept",
    r"participant",
    r"artifact",
    r"cause",
    r"answer",
    r"label",
    r"exchange",
    r"correct",
)
NOT_DERIVED = (
    "refusal",
    "journal",
    "event",
    "signal",
    "key",
    "meta",
    "draft",
    "config",
    "setting",
    "version",
    "sqlite_",
)


def read_schema(store) -> dict:
    """Table name -> column names, read through a read-only connection."""
    conn = sqlite3.connect(store.as_uri() + "?mode=ro", uri=True)
    try:
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {t: [row[1] for row in conn.execute(f'PRAGMA table_info("{t}")')] for t in tables}
    finally:
        conn.close()


def row_count(store, table) -> int:
    conn = sqlite3.connect(store.as_uri() + "?mode=ro", uri=True)
    try:
        return conn.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
    finally:
        conn.close()


def find_table(schema: dict, patterns, exclude=("refusal",)):
    found = [
        t
        for t in schema
        if any(re.search(p, t, re.IGNORECASE) for p in patterns)
        and not any(word in t.lower() for word in exclude)
    ]
    return sorted(found, key=len)[0] if found else None


def find_column(columns, pattern, exclude=()):
    found = [
        c
        for c in columns
        if re.search(pattern, c, re.IGNORECASE) and not any(word in c.lower() for word in exclude)
    ]
    return sorted(found, key=len)[0] if found else None


class SchemaAwarePlants(ScenarioCase):
    def build(self, folder="commons"):
        """A commons with every kind of derived fact; the last event is a record's admission."""
        c = self.bare(folder)
        c.init("team")
        for name in ("a", "b", "c"):
            c.enroll(name)
        artifact = c.put_artifact("a", "plan.txt", b"the plan\n")
        request = self.admit(c, "a", "b", "request", refs=[artifact["sha256"]])
        self.take(c, "b", request["id"])
        self.admit(c, "b", "a", "result", causes=[request["id"]])
        note = self.admit(c, "a", ["b", "c"], "note")
        self.admit(c, "a", ["b", "c"], "correction", causes=[note["id"]])
        self.present(c, "b")
        last = self.admit(c, "a", "c", "finding")
        self.check_audit_pass(self.ok(c.audit("--artifacts")))
        return c, last

    def audit_does_not_pass(self, c):
        reply = c.audit("--artifacts")
        self.assertNotEqual(
            reply.status, 0, "the audit passed a planted violation" + reply.describe()
        )
        self.failure(reply, status=3)

    def write(self, c, sql, params=()):
        """Run one changing statement on the store; triggers that refuse it are dropped first."""
        conn = sqlite3.connect(str(c.store), isolation_level=None)
        try:
            try:
                changed = conn.execute(sql, params).rowcount
            except sqlite3.DatabaseError:
                for (name,) in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'trigger'"
                ).fetchall():
                    conn.execute(f'DROP TRIGGER "{name}"')
                changed = conn.execute(sql, params).rowcount
        finally:
            conn.close()
        self.assertGreater(changed, 0, "the plant landed")
        return changed

    def last_row(self, c, table):
        conn = sqlite3.connect(c.store.as_uri() + "?mode=ro", uri=True)
        try:
            try:
                return conn.execute(f'SELECT max(rowid) FROM "{table}"').fetchone()[0]
            except sqlite3.OperationalError:
                return None
        finally:
            conn.close()

    def last_key(self, c, table):
        """Return the primary-key columns and values of one row of a table that has no rowid."""
        conn = sqlite3.connect(c.store.as_uri() + "?mode=ro", uri=True)
        try:
            info = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
            keys = [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5] > 0]
            if not keys:
                return None
            columns = ", ".join(f'"{k}"' for k in keys)
            order = ", ".join(f'"{k}" DESC' for k in keys)
            row = conn.execute(
                f'SELECT {columns} FROM "{table}" ORDER BY {order} LIMIT 1'
            ).fetchone()
            return keys, tuple(row)
        finally:
            conn.close()

    def journal_of(self, c):
        schema = read_schema(c.store)
        table = find_table(schema, JOURNAL)
        if table is None:
            self.skipTest(f"no journal table found among {sorted(schema)}")
        return table, schema[table]

    def test_record_without_its_admission_event_fails_the_audit(self):
        """G3 planted violation: the last record stays, its record.admitted event is removed."""
        c, _ = self.build()
        table, _ = self.journal_of(c)
        rowid = self.last_row(c, table)
        if rowid is None:
            self.skipTest(f"journal table {table} has no rowid")
        self.damage(c)
        self.write(c, f'DELETE FROM "{table}" WHERE rowid = ?', (rowid,))
        self.audit_does_not_pass(c)

    def test_changed_event_hash_fails_the_audit(self):
        """G10 planted violation: one stored event hash in the middle of the chain is changed."""
        c, _ = self.build()
        table, columns = self.journal_of(c)
        column = find_column(columns, r"hash", exclude=("prev",))
        if column is None:
            self.skipTest(f"no hash column found in {table}: {columns}")
        conn = sqlite3.connect(c.store.as_uri() + "?mode=ro", uri=True)
        try:
            rowid, value = conn.execute(
                f'SELECT rowid, "{column}" FROM "{table}" ORDER BY rowid LIMIT 1 OFFSET 2'
            ).fetchone()
        finally:
            conn.close()
        if isinstance(value, bytes):
            changed = value[:-1] + bytes([value[-1] ^ 0x01])
        elif isinstance(value, str) and value:
            changed = value[:-1] + ("0" if value[-1] != "0" else "1")
        else:
            self.skipTest(f"{table}.{column} holds {type(value).__name__}, not a hash")
        self.damage(c)
        self.write(c, f'UPDATE "{table}" SET "{column}" = ? WHERE rowid = ?', (changed, rowid))
        self.audit_does_not_pass(c)

    def test_changed_event_payload_fails_the_audit(self):
        """G10 planted violation: the label in the last record.admitted payload is changed."""
        c, last = self.build()
        table, columns = self.journal_of(c)
        column = find_column(columns, r"payload")
        if column is None:
            self.skipTest(f"no payload column found in {table}: {columns}")
        conn = sqlite3.connect(c.store.as_uri() + "?mode=ro", uri=True)
        try:
            rows = conn.execute(f'SELECT rowid, "{column}" FROM "{table}"').fetchall()
        finally:
            conn.close()
        old = f'"{last["label"]}"'
        targets = [
            (rowid, v)
            for rowid, v in rows
            if (v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)).find(last["id"])
            >= 0
            and old in (v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v))
        ]
        if not targets:
            self.skipTest(
                f"no {table}.{column} value holds the admitted record's id and label as text"
            )
        rowid, value = targets[-1]
        if isinstance(value, bytes):
            new_value = value.replace(old.encode(), b'"a-999"')
        else:
            new_value = value.replace(old, '"a-999"')
        self.damage(c)
        self.write(c, f'UPDATE "{table}" SET "{column}" = ? WHERE rowid = ?', (new_value, rowid))
        self.audit_does_not_pass(c)

    def test_deleted_row_of_each_derived_table_fails_the_audit(self):
        """G10 planted violation per derived table (and G7 for presentations): one row removed."""
        c, _ = self.build("discover")
        schema = read_schema(c.store)
        tables = [
            t
            for t in schema
            if any(re.search(p, t, re.IGNORECASE) for p in DERIVED)
            and not any(word in t.lower() for word in NOT_DERIVED)
        ]
        if not tables:
            self.skipTest(f"no derived table found among {sorted(schema)}")
        for n, table in enumerate(sorted(tables)):
            with self.subTest(table=table):
                plant, _ = self.build(f"plant-{n}")
                if row_count(plant.store, table) == 0:
                    self.skipTest(f"table {table} has no row in this commons")
                rowid = self.last_row(plant, table)
                if rowid is not None:
                    where, values = "rowid = ?", (rowid,)
                else:
                    key = self.last_key(plant, table)
                    if key is None:
                        self.skipTest(f"table {table} has neither a rowid nor a primary key")
                    where = " AND ".join(f'"{k}" = ?' for k in key[0])
                    values = key[1]
                self.damage(plant)
                self.write(plant, f'DELETE FROM "{table}" WHERE {where}', values)
                self.audit_does_not_pass(plant)
