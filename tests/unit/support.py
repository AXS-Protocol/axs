"""Helpers shared by the unit tests: temporary commons, in-process and real command runs."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from axs import cli
from axs.outcome import Ending

REPOSITORY = Path(__file__).resolve().parents[2]
SOURCE = REPOSITORY / "src"
PACKAGE = SOURCE / "axs"


class Commons:
    """A commons in a temporary folder, removed when the test ends."""

    def __init__(self, test: unittest.TestCase, *names: str, name: str = "team") -> None:
        """Create the commons and enroll ``names``."""
        self.temporary = tempfile.mkdtemp(prefix="axs-unit-")
        test.addCleanup(shutil.rmtree, self.temporary, True)
        self.test = test
        self.folder = os.path.join(self.temporary, "commons")
        ended = cli.run(["init", "--commons", self.folder, "--name", name])
        test.assertEqual(ended.exit_status(), 0, ended.document())
        for participant in names:
            self.enroll(participant)

    def enroll(self, name: str, *options: str) -> dict[str, Any]:
        """Enroll one participant and return the reply."""
        return self.ok("enroll", "--commons", self.folder, name, *options)

    def enrollment(self, name: str) -> str:
        """Return the path of a participant's enrollment file."""
        return os.path.join(self.folder, "enrollments", f"{name}.json")

    def outgoing(self, name: str) -> Path:
        """Return a participant's outgoing folder."""
        return Path(self.folder, "work", name, "outgoing")

    def drafts(self, name: str) -> list[str]:
        """Return the file names in a participant's drafts folder."""
        return sorted(os.listdir(os.path.join(self.folder, "work", name, "drafts")))

    def run(self, *argv: str) -> Ending:
        """Run one command in this process."""
        return cli.run(list(argv))

    def as_(self, name: str, *argv: str) -> Ending:
        """Run a participant command in this process with ``name``'s enrollment."""
        return cli.run([*argv, "--enrollment", self.enrollment(name)])

    def ok(self, *argv: str) -> dict[str, Any]:
        """Run a command that must succeed and return its object."""
        ended = cli.run(list(argv))
        self.test.assertEqual(ended.exit_status(), 0, ended.document())
        return dict(ended.document())

    def ok_as(self, name: str, *argv: str) -> dict[str, Any]:
        """Run a participant command that must succeed and return its object."""
        return self.ok(*argv, "--enrollment", self.enrollment(name))

    def refused_as(self, name: str, code: str, *argv: str) -> dict[str, Any]:
        """Run a participant command that must be refused with ``code``; the head must not move."""
        before = self.head()
        ended = self.as_(name, *argv)
        document = dict(ended.document())
        self.test.assertEqual(ended.exit_status(), 2, document)
        self.test.assertEqual(document["refusal"]["code"], code, document)
        self.test.assertEqual(self.head(), before, "a refusal moved the journal head")
        return document

    def submit(
        self, author: str, to: str, kind: str = "note", body: str = "hello", *extra: str
    ) -> dict[str, Any]:
        """Submit a record that must be admitted and return the reply's record object."""
        reply = self.ok_as(author, "submit", "--to", to, "--kind", kind, "--body", body, *extra)
        record: dict[str, Any] = reply["record"]
        return record

    def head(self) -> tuple[int, str]:
        """Return the journal head read directly from the store."""
        rows = self.query("SELECT position, hash FROM events ORDER BY position DESC LIMIT 1")
        return int(rows[0][0]), str(rows[0][1])

    def connect(self) -> sqlite3.Connection:
        """Open the store directly, as a plant or an observer does."""
        return sqlite3.connect(os.path.join(self.folder, "commons.sqlite"), isolation_level=None)

    def query(self, sql: str, *params: object) -> list[tuple[Any, ...]]:
        """Run a query on the store and return all rows."""
        conn = self.connect()
        try:
            return [tuple(row) for row in conn.execute(sql, params)]
        finally:
            conn.close()

    def events(self, event_type: str) -> list[dict[str, Any]]:
        """Return the payloads of every event of one type, in order."""
        rows = self.query("SELECT payload FROM events WHERE type = ? ORDER BY position", event_type)
        return [json.loads(row[0]) for row in rows]

    def audit(self, *options: str) -> Ending:
        """Run the audit on this commons in this process."""
        return cli.run(["audit", "--commons", self.folder, *options])

    def copy(self) -> str:
        """Return a byte copy of the commons folder inside this test's temporary folder."""
        target = tempfile.mkdtemp(prefix="copy-", dir=self.temporary)
        os.rmdir(target)
        shutil.copytree(self.folder, target, symlinks=True)
        return target


def environment(**extra: str) -> dict[str, str]:
    """Return an environment that imports axs from the repository."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("AXS_")}
    env["PYTHONPATH"] = str(SOURCE)
    env.update(extra)
    return env


def run_axs(
    argv: Sequence[str | bytes],
    *,
    env: dict[str, str] | None = None,
    stdin: bytes = b"",
    timeout: float = 120,
) -> tuple[int, dict[str, Any], bytes]:
    """Run ``python -m axs`` in a subprocess; return the status, the object and raw stdout."""
    done = subprocess.run(
        [sys.executable, "-m", "axs", *argv],
        input=stdin,
        capture_output=True,
        env=env if env is not None else environment(),
        timeout=timeout,
        check=False,
    )
    document = json.loads(done.stdout) if done.stdout else {}
    return done.returncode, document, done.stdout
