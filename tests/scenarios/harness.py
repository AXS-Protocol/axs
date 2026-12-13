"""Fresh processes and an independent read-only observation of the journal."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SRC = REPO / "src"
INSTALLED = os.environ.get("AXS_SCENARIOS_INSTALLED") == "1"
if INSTALLED and SRC.exists():
    raise RuntimeError("AXS_SCENARIOS_INSTALLED=1 needs src moved away, so only the install runs")

VOCABULARY = json.loads((REPO / "spec" / "vocabulary.json").read_text(encoding="utf-8"))
REFUSALS = frozenset(VOCABULARY["refusals"])
FAILURES = frozenset(VOCABULARY["failures"])
LIMITS = VOCABULARY["limits"]
BODY_MAX = LIMITS["body_bytes"]
DEFAULT_TIMEOUT = 180


def new_id() -> str:
    return str(uuid.uuid4())


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value) -> bytes:
    """RFC 8785 form of a value made of objects, arrays, strings, integers and booleans.

    For such values (section 4.2: no number formatting question arises) the
    canonical form is: members sorted by name, no white space, UTF-8, and the
    shortest string escapes, which is what this produces.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def fingerprint(record: dict) -> str:
    return sha256_hex(canonical(record))


def event_hash(position: int, at_ms: int, type_: str, payload: dict, previous: str) -> str:
    """Section 9: SHA-256 of the canonical event with the previous hash."""
    return sha256_hex(
        canonical(
            {
                "position": position,
                "at_ms": at_ms,
                "type": type_,
                "payload": payload,
                "previous": previous,
            }
        )
    )


def _no_duplicate_members(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate member {key!r}")
        out[key] = value
    return out


def _argv_item(a):
    return a if isinstance(a, bytes) else str(a)


class Reply:
    """What one run of the command left behind."""

    def __init__(self, argv, status, out: bytes, err: bytes, seconds: float):
        self.argv = [_argv_item(a) for a in argv]
        self.status = status
        self.out = out
        self.err = err
        self.seconds = seconds
        self.obj = None

    def __getitem__(self, key):
        return self.obj[key]

    @property
    def text(self) -> str:
        return self.out.decode("utf-8", "replace")

    def describe(self) -> str:
        shown = []
        for item in self.argv:
            a = item.decode("utf-8", "backslashreplace") if isinstance(item, bytes) else item
            shown.append(a if len(a) <= 200 else a[:200] + f"...({len(a)} characters)")
        out = self.out.decode("utf-8", "replace")
        err = self.err.decode("utf-8", "replace")
        return (
            f"\n  command: {shown}"
            f"\n  exit status: {self.status}"
            f"\n  seconds: {self.seconds:.2f}"
            f"\n  standard output: {out[:3000]!r}"
            f"\n  standard error: {err[-3000:]!r}"
        )

    def _fail(self, message: str):
        raise AssertionError(message + self.describe())

    def parse(self):
        """Appendix A: exactly one JSON object, UTF-8, ending in a newline."""
        try:
            text = self.out.decode("utf-8")
        except UnicodeDecodeError:
            self._fail("standard output is not UTF-8 (Appendix A)")
        if not text.endswith("\n"):
            self._fail("standard output does not end in a newline (Appendix A)")
        try:
            obj = json.loads(text, object_pairs_hook=_no_duplicate_members)
        except ValueError as exc:
            self._fail(f"standard output is not exactly one JSON object (Appendix A): {exc}")
        if not isinstance(obj, dict):
            self._fail("standard output is JSON but not an object (Appendix A)")
        self.obj = obj
        return self

    def check_ending(self):
        """Section 10: the exit status and the form of the object agree."""
        status = self.status
        endings = [m for m in ("refusal", "failure", "usage") if m in self.obj]
        if status in (0, 1):
            self._check_success(endings)
        elif status == 2:
            self._check_refusal(endings)
        elif status in (3, 4):
            self._check_failure(endings)
        elif status == 64:
            self._check_usage(endings)
        else:
            self._fail("the exit status is none of section 10 (G13)")
        return self

    def _check_success(self, endings):
        obj, status = self.obj, self.status
        if obj.get("ok") is not True:
            self._fail(f'exit status {status} needs "ok": true (section 10)')
        if endings:
            self._fail(f"a success object carries {endings} (section 10)")

        no_new = type(obj.get("new")) is int and obj["new"] == 0
        if status == 1 and obj.get("satisfied") is not False and not no_new:
            self._fail('exit status 1 needs "satisfied": false or "new": 0 (section 10)')

    def _check_refusal(self, endings):
        refusal = self.obj.get("refusal")
        if self.obj.get("ok") is not False or not isinstance(refusal, dict):
            self._fail('exit status 2 needs {"ok": false, "refusal": {...}} (section 10)')
        if endings != ["refusal"]:
            self._fail('exit status 2 needs {"ok": false, "refusal": {...}} (section 10)')
        if refusal.get("code") not in REFUSALS:
            self._fail("the refusal code is not in the vocabulary (section 10)")
        # Section 10 shows "detail"; Appendix A makes its wording informative, so only
        # its presence as text is checked, never its wording.
        if not isinstance(refusal.get("detail"), str):
            self._fail('a refusal carries a "detail" text (section 10)')

    def _check_failure(self, endings):
        status = self.status
        failure = self.obj.get("failure")
        shape = f'exit status {status} needs {{"ok": false, "failure": {{...}}}} (section 10)'
        if self.obj.get("ok") is not False or not isinstance(failure, dict):
            self._fail(shape)
        if endings != ["failure"]:
            self._fail(shape)
        if failure.get("code") not in FAILURES:
            self._fail("the failure code is not in the vocabulary (section 10)")
        wanted = "no" if status == 3 else "unknown"
        if failure.get("committed") != wanted:
            self._fail(f'exit status {status} needs "committed": "{wanted}" (section 10)')
        if not isinstance(failure.get("detail"), str):
            self._fail('a failure carries a "detail" text (section 10)')
        if status == 4 and not isinstance(failure.get("next"), str):
            self._fail('exit status 4 needs a "next" text (section 10)')

    def _check_usage(self, endings):
        obj = self.obj
        if obj.get("ok") is not False or not isinstance(obj.get("usage"), str):
            self._fail('exit status 64 needs {"ok": false, "usage": TEXT} (section 10)')
        if endings != ["usage"]:
            self._fail('exit status 64 needs {"ok": false, "usage": TEXT} (section 10)')


def base_env(extra: dict | None = None) -> dict:
    """The environment of a call: PYTHONPATH is src unless installed; nothing of AXS leaks in."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("AXS_ENROLLMENT", "AXS_SESSION", "AXS_FAULT", "PYTHONPATH")
    }
    if not INSTALLED:
        env["PYTHONPATH"] = str(SRC)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    for key, value in (extra or {}).items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = str(value)
    return env


def run(
    argv, *, cwd, env=None, stdin: bytes | None = None, timeout=DEFAULT_TIMEOUT, raw=False
) -> Reply:
    """Run one command.  ``raw`` skips the output checks (for the raw body form)."""
    kwargs = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "env": base_env(env),
        "cwd": str(cwd),
        "timeout": timeout,
    }
    if stdin is None:
        kwargs["stdin"] = subprocess.DEVNULL
    else:
        kwargs["input"] = stdin
    started = time.monotonic()
    proc = subprocess.run([_argv_item(a) for a in argv], check=False, **kwargs)
    reply = Reply(argv, proc.returncode, proc.stdout, proc.stderr, time.monotonic() - started)
    if not raw:
        reply.parse().check_ending()
    return reply


def axs(*args) -> list:
    """The command, as the specification allows it: ``python -m axs``."""
    return [sys.executable, "-m", "axs", *[_argv_item(a) for a in args]]


def expect_ok(reply: Reply) -> dict:
    if reply.status != 0:
        raise AssertionError("expected a success (exit status 0)" + reply.describe())
    return reply.obj


def expect_refusal(reply: Reply, code) -> dict:
    """Exit status 2 and the given code (or one of several given codes)."""
    codes = (code,) if isinstance(code, str) else tuple(code)
    if reply.status != 2:
        raise AssertionError(
            f"expected the refusal {' or '.join(codes)} (exit status 2)" + reply.describe()
        )
    if reply.obj["refusal"]["code"] not in codes:
        raise AssertionError(f"expected the refusal {' or '.join(codes)}" + reply.describe())
    return reply.obj["refusal"]


def expect_usage(reply: Reply) -> dict:
    if reply.status != 64:
        raise AssertionError("expected a usage ending (exit status 64)" + reply.describe())
    return reply.obj


class ScenarioCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.folder = self.home / "commons"
        self.created = expect_ok(self.command("init", "--commons", self.folder, "--name", "team"))
        self.a = self.enroll("alice")
        self.b = self.enroll("bob")
        self.addCleanup(self.verify_chain)

    def command(self, *args, **options):
        return run(axs(*args), cwd=self.home, **options)

    def enroll(self, name):
        return expect_ok(self.command("enroll", "--commons", self.folder, name))["command"]

    def call(self, wrapper, *args, **options):
        return run([wrapper, *args], cwd=self.home, **options)

    def read(self, wrapper, *args):
        return expect_ok(self.call(wrapper, "read", *args))

    def send(
        self, author, to="bob", kind="note", body="hello", *, uid=None, causes=(), subject=None
    ):
        args = ["submit", "--to", to, "--kind", kind, "--id", new_id() if uid is None else uid]
        for cause in causes:
            args += ["--cause", cause]
        if subject is not None:
            args += ["--subject", subject]
        if isinstance(body, bytes):
            return self.call(author, *args, "--body-stdin", stdin=body)
        return self.call(author, *args, "--body", body)

    def query(self, sql):
        uri = (self.folder / "commons.sqlite").as_uri() + "?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
            return db.execute(sql).fetchall()

    def snapshot(self):
        return [
            self.query(f"SELECT * FROM {table} ORDER BY {order}")
            for table, order in (
                ("events", "position"),
                ("records", "position"),
                ("causes", "record_id,ordinal"),
                ("recipients", "record_id,recipient"),
                ("participants", "name"),
            )
        ]

    def verify_chain(self):
        previous = "0" * 64
        events = self.query(
            "SELECT position,at_ms,type,payload,previous,hash FROM events ORDER BY position"
        )
        self.assertGreaterEqual(len(events), 3)
        for i, (pos, ms, kind, data, prior, digest) in enumerate(events, 1):
            self.assertEqual((pos, prior), (i, previous))
            previous = event_hash(
                pos, ms, kind, json.loads(data, object_pairs_hook=_no_duplicate_members), prior
            )
            self.assertEqual(digest, previous)
        for uid, raw, fp in self.query("SELECT id,bytes,fingerprint FROM records"):
            record = json.loads(raw, object_pairs_hook=_no_duplicate_members)
            self.assertEqual(record["id"], uid)
            self.assertEqual(raw, canonical(record))
            self.assertEqual(fp, fingerprint(record))
