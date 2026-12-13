"""Plumbing for the AXS 1 scenario suite.

Every scenario builds a fresh commons in a temporary folder and drives the
real command, ``python -m axs``, through ``subprocess``.  Nothing here imports
the implementation: the only contract is ``spec/AXS-1.md`` and
``spec/vocabulary.json``.

What the plumbing itself enforces on every call (guarantee G13, Appendix A):

* standard output is exactly one JSON object, UTF-8, ending in a newline;
* the exit status is one of section 10, and the object has the form that
  section 10 gives for that status.

A scenario then states the ending it expects (``ok``, ``not_yet``, ``refusal``,
``usage``, ``failure``), so no call goes without an asserted exit status.

``ScenarioCase.tearDown`` runs ``axs audit --artifacts`` on every commons the
scenario built and fails the scenario if the audit does not pass, unless the
scenario damaged that commons on purpose (``self.damage(commons)``).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SRC = REPO / "src"
INSTALLED = os.environ.get("AXS_SCENARIOS_INSTALLED") == "1"
if INSTALLED and SRC.exists():
    raise RuntimeError("AXS_SCENARIOS_INSTALLED=1 needs src moved away, so only the install runs")

VOCABULARY = json.loads((REPO / "spec" / "vocabulary.json").read_text(encoding="utf-8"))
KINDS = tuple(VOCABULARY["kinds"])
ASKS = ("request", "question")
REFUSALS = frozenset(VOCABULARY["refusals"])
FAILURES = frozenset(VOCABULARY["failures"]) | {"audit_failed"}
LIMITS = VOCABULARY["limits"]
EVENT_TYPES = tuple(VOCABULARY["events"])
SIGNAL_OUTCOMES = tuple(VOCABULARY["signal_outcomes"])

BODY_MAX = LIMITS["body_bytes"]
RECIPIENTS_MAX = LIMITS["recipients"]
CAUSES_MAX = LIMITS["causes"]
REFS_MAX = LIMITS["refs"]
UNRECEIVED_MAX = LIMITS["unreceived_per_recipient"]
ARTIFACT_MAX = LIMITS["artifact_bytes"]
WORKLIST_DEFAULT = LIMITS["worklist_default"]
WORKLIST_MAX = LIMITS["worklist_max"]
READ_MAX = LIMITS["read_max"]
WAIT_MAX = LIMITS["wait_seconds_max"]
SIGNAL_TIMEOUT = LIMITS["signal_timeout_seconds"]

RECORD_MEMBERS = frozenset(
    {"axs", "id", "author", "recipients", "exchange", "kind", "body", "causes", "refs"}
)
STATES = ("admitted", "presented", "received")

UUID_RE = re.compile(r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
HEX64_RE = re.compile(r"\A[0-9a-f]{64}\Z")
KEY_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
LABEL_RE = re.compile(r"\A[a-z][a-z0-9-]{0,31}-[1-9][0-9]*\Z")
NAME_RE = re.compile(r"\A[a-z][a-z0-9-]{0,31}\Z")
# Section 8: "the nonce is 16 lower-case hex characters".
NONCE_RE = re.compile(r"\A[0-9a-f]{16}\Z")
SIGNAL_TEXT_RE = re.compile(r"\AAXS: worklist ([0-9a-f]{16})\Z")
ZERO_HASH = "0" * 64

# A process ended by the documented test aid AXS_FAULT: "exit status 137".
# A process that ends itself with SIGKILL is reported by subprocess as -9 and
# by a shell as 137; both are taken as the same abrupt end.
KILLED = (137, -9)

DEFAULT_TIMEOUT = 180

SKIP_SLOW = os.environ.get("AXS_SCENARIOS_SKIP_SLOW") == "1"


def slow(reason: str):
    """Mark a scenario that takes long; skipped when AXS_SCENARIOS_SKIP_SLOW=1."""
    return unittest.skipIf(SKIP_SLOW, f"slow scenario skipped on request: {reason}")


def new_id() -> str:
    return str(uuid.uuid4())


def now_ms() -> int:
    return int(time.time() * 1000)


def is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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


def find_event_time(
    target: str,
    position: int,
    type_: str,
    payload: dict,
    previous: str,
    start_ms: int,
    end_ms: int,
    hints=(),
) -> int | None:
    """The ``at_ms`` in [start_ms, end_ms] for which the event hashes to ``target``, or None.

    An event's time is not reported by any command, so it is searched within
    the wall-clock window of the command that wrote the event.  "at_ms" sorts
    first among the five members, so only the prefix changes per candidate.
    """
    rest = canonical(
        {"payload": payload, "position": position, "previous": previous, "type": type_}
    )
    tail = b"," + rest[1:]
    for t in [*hints, *range(start_ms, end_ms + 1)]:
        if not is_int(t):
            continue
        if hashlib.sha256(b'{"at_ms":' + str(t).encode("ascii") + tail).hexdigest() == target:
            return t
    return None


def without(mapping: dict, *keys) -> dict:
    return {k: v for k, v in mapping.items() if k not in keys}


def parallel(function, items, workers: int = 8) -> list:
    """Run ``function`` over ``items`` in threads; results in the items' order."""
    items = list(items)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(function, items))


class Window:
    """The wall-clock span of a step, to check times the commons reports (Appendix A)."""

    SLACK_MS = 2000

    def __enter__(self):
        self.start = now_ms()
        return self

    def __exit__(self, *exc):
        self.end = now_ms()
        return False

    def holds(self, ms) -> bool:
        return is_int(ms) and self.start - self.SLACK_MS <= ms <= self.end + self.SLACK_MS


# --------------------------------------------------------------------------
# Signal commands used by the scenarios (section 8): argument lists, no shell
# --------------------------------------------------------------------------


def recording_command(path) -> list:
    """Appends its arguments after the file name, as one JSON line, to ``path``."""
    code = "import sys, json; open(sys.argv[1], 'a').write(json.dumps(sys.argv[2:]) + chr(10))"
    return [sys.executable, "-c", code, str(path)]


def exiting_command(status: int) -> list:
    return [sys.executable, "-c", f"import sys; sys.exit({int(status)})"]


def sleeping_command(seconds: float) -> list:
    return [sys.executable, "-c", f"import time; time.sleep({float(seconds)})"]


def chattering_command(path) -> list:
    """Records its arguments, then writes to its own standard output and error."""
    code = (
        "import sys, json; open(sys.argv[1], 'a').write(json.dumps(sys.argv[2:]) + chr(10)); "
        "print('{\"ok\": true, \"leak\": 1}'); sys.stderr.write('noise' + chr(10))"
    )
    return [sys.executable, "-c", code, str(path)]


def recorded_lines(path) -> list:
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# --------------------------------------------------------------------------
# One call of the command
# --------------------------------------------------------------------------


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
        if status == 1:
            deadline = obj.get("satisfied") is False or (is_int(obj.get("new")) and obj["new"] == 0)
            if not deadline:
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
    """Run one command.  ``raw`` skips the output checks (for a killed process)."""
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


# --------------------------------------------------------------------------
# Plain expectations (usable outside a TestCase, e.g. in worker threads)
# --------------------------------------------------------------------------


def expect_ok(reply: Reply) -> dict:
    if reply.status != 0:
        raise AssertionError("expected a success (exit status 0)" + reply.describe())
    return reply.obj


def expect_not_yet(reply: Reply) -> dict:
    if reply.status != 1:
        raise AssertionError('expected "not yet" (exit status 1)' + reply.describe())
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


def expect_failure(reply: Reply, code=None, status=3) -> dict:
    statuses = (status,) if is_int(status) else tuple(status)
    if reply.status not in statuses:
        raise AssertionError(f"expected a failure (exit status {status})" + reply.describe())
    if code is not None and reply.obj["failure"]["code"] != code:
        raise AssertionError(f"expected the failure {code}" + reply.describe())
    return reply.obj["failure"]


# --------------------------------------------------------------------------
# One commons
# --------------------------------------------------------------------------


class Commons:
    """One commons folder and the ways to run commands against it."""

    _bodies = 0
    _bodies_lock = threading.Lock()

    def __init__(self, root: Path, folder: str = "commons"):
        self.root = Path(root)
        self.dir = self.root / folder
        self.initialised = False
        # Set by a scenario that damages the commons on purpose: no audit at the end.
        self.damaged = False
        self.id = None
        self.name = None

    # -- paths of section 3.2 ------------------------------------------------

    @property
    def store(self) -> Path:
        return self.dir / "commons.sqlite"

    def enrollment(self, name: str) -> Path:
        return self.dir / "enrollments" / f"{name}.json"

    def enrollment_content(self, name: str) -> dict:
        return json.loads(self.enrollment(name).read_text(encoding="utf-8"))

    def wrapper(self, name: str) -> Path:
        return self.dir / "bin" / name

    def work(self, name: str, sub: str) -> Path:
        return self.dir / "work" / name / sub

    def artifact_file(self, digest: str) -> Path:
        return self.dir / "artifacts" / digest

    def draft_file(self, name: str, record_id: str) -> Path:
        return self.work(name, "drafts") / f"{record_id}.json"

    def put_outgoing(self, name: str, file_name: str, data: bytes) -> Path:
        """Put a file where section 3.2 says a participant leaves files to store or to read."""
        path = self.work(name, "outgoing") / file_name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def write_draft(self, name: str, file_id: str, data: bytes) -> Path:
        """Write a draft file by hand: work/<name>/drafts/<file_id>.json holding ``data``."""
        path = self.draft_file(name, file_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def plant_enrollment(self, file_name: str, content) -> Path:
        """Write an enrollment file by hand into this commons' enrollments folder."""
        path = self.dir / "enrollments" / file_name
        text = content if isinstance(content, str) else json.dumps(content)
        path.write_text(text, encoding="utf-8")
        os.chmod(path, 0o600)
        return path

    # -- running -------------------------------------------------------------

    def op(self, command: str, *args, env=None, timeout=DEFAULT_TIMEOUT, raw=False) -> Reply:
        """An operator command: ``axs COMMAND --commons DIR ...``."""
        return run(
            axs(command, "--commons", self.dir, *args),
            cwd=self.root,
            env=env,
            timeout=timeout,
            raw=raw,
        )

    def sym(
        self,
        name: str,
        *args,
        via: str = "flag",
        enrollment=None,
        stdin=None,
        env=None,
        timeout=DEFAULT_TIMEOUT,
        raw=False,
    ) -> Reply:
        """A participant command, with the enrollment given one of the three ways.

        ``via`` is ``flag`` (``--enrollment FILE`` after the other arguments),
        ``env`` (``AXS_ENROLLMENT``) or ``wrapper`` (the generated ``bin/<name>``).
        """
        path = Path(enrollment) if enrollment is not None else self.enrollment(name)
        env = dict(env or {})
        if via == "flag":
            argv = axs(*args, "--enrollment", path)
        elif via == "env":
            argv = axs(*args)
            env["AXS_ENROLLMENT"] = str(path)
        elif via == "wrapper":
            # Appendix A: the wrapper works whatever the caller's environment holds.
            argv = [str(self.wrapper(name)), *[_argv_item(a) for a in args]]
            env.setdefault("PYTHONPATH", None)
        else:
            raise ValueError(via)
        return run(argv, cwd=self.root, env=env, stdin=stdin, timeout=timeout, raw=raw)

    @classmethod
    def next_body(cls) -> str:
        with cls._bodies_lock:
            cls._bodies += 1
            return f"scenario body {cls._bodies}"

    def submit(
        self,
        author: str,
        to,
        kind: str = "note",
        body=None,
        *,
        body_file: str | None = None,
        body_stdin: bytes | None = None,
        causes=(),
        refs=(),
        id=None,
        fault=None,
        extra=(),
        via: str = "flag",
        enrollment=None,
        raw=False,
        timeout=DEFAULT_TIMEOUT,
    ) -> Reply:
        """``axs submit``; the ending is not asserted here.  ``body`` may be bytes (raw argv)."""
        to_text = to if isinstance(to, str) else ",".join(to)
        args = ["submit", "--to", to_text, "--kind", kind]
        stdin = None
        if body_file is not None:
            args += ["--body-file", body_file]
        elif body_stdin is not None:
            args += ["--body-stdin"]
            stdin = body_stdin
        else:
            args += ["--body", self.next_body() if body is None else body]
        for cause in causes:
            args += ["--cause", cause]
        for ref in refs:
            args += ["--ref", ref]
        if id is not None:
            args += ["--id", id]
        args += list(extra)
        env = {"AXS_FAULT": fault} if fault else None
        return self.sym(
            author,
            *args,
            via=via,
            enrollment=enrollment,
            stdin=stdin,
            env=env,
            raw=raw,
            timeout=timeout,
        )

    # -- reading (each asserts its own success) --------------------------------

    def status(self) -> dict:
        return expect_ok(self.op("status"))

    def head(self) -> tuple:
        """The journal head: (position, hash), read with ``axs status``."""
        journal = self.status()["journal"]
        return (journal["position"], journal["hash"])

    def audit(self, *flags) -> Reply:
        return self.op("audit", *flags)

    def receipt(self, name: str, record: str) -> dict:
        return expect_ok(self.sym(name, "receipt", record))

    def read_record(self, name: str, record: str) -> dict:
        return expect_ok(self.sym(name, "read", record))

    def read_exchange(self, name: str, exchange: str) -> dict:
        return expect_ok(self.sym(name, "read", "--exchange", exchange))

    def read_since(self, name: str, since, every: bool = False, limit=None) -> dict:
        args = ["read", "--since", since]
        if every:
            args.append("--all")
        if limit is not None:
            args += ["--limit", limit]
        return expect_ok(self.sym(name, *args))

    def whoami(self, name: str) -> dict:
        return expect_ok(self.sym(name, "whoami"))

    def drafts(self, name: str) -> list:
        return expect_ok(self.sym(name, "drafts"))["drafts"]

    def pending(self, name: str) -> dict:
        return expect_ok(self.sym(name, "pending"))

    def worklist(self, name: str, limit=None) -> dict:
        args = ["worklist"] if limit is None else ["worklist", "--limit", limit]
        return expect_ok(self.sym(name, *args))

    def receive(self, name: str, *records) -> list:
        return expect_ok(self.sym(name, "receive", *records))["received"]

    def put_artifact(self, name: str, file_name: str, data: bytes) -> dict:
        self.put_outgoing(name, file_name, data)
        return expect_ok(self.sym(name, "artifact", "put", file_name))["artifact"]

    # -- building --------------------------------------------------------------

    def init(self, name: str = "team") -> dict:
        obj = expect_ok(self.op("init", "--name", name))
        self.initialised = True
        self.id = obj["commons"]["id"]
        self.name = obj["commons"]["name"]
        return obj

    def enroll(self, name: str, *, runtime: str | None = "scenario", signal_command=None) -> dict:
        args = [name]
        if runtime is not None:
            args += ["--runtime", runtime]
        if signal_command is not None:
            args += ["--signal-command", json.dumps(signal_command)]
        return expect_ok(self.op("enroll", *args))

    def set_signal(self, name: str, signal_command=None) -> dict:
        if signal_command is None:
            return expect_ok(self.op("set-signal", name, "--none"))
        return expect_ok(
            self.op("set-signal", name, "--signal-command", json.dumps(signal_command))
        )

    def admit(self, author: str, to, kind: str = "note", body=None, **kw) -> dict:
        """Submit and require admission; returns the ``record`` member of the reply."""
        obj = expect_ok(self.submit(author, to, kind, body, **kw))
        if obj.get("state") != "admitted" or not isinstance(obj.get("record"), dict):
            raise AssertionError(f"submit succeeded without an admission: {obj!r}")
        return obj["record"]

    def admit_many(
        self, author: str, to, count: int, kind: str = "note", workers: int = 8, **kw
    ) -> list:
        """``count`` admissions by one author, several processes at a time; sorted by position."""
        bodies = [f"bulk {author} {n}" for n in range(count)]
        records = parallel(lambda body: self.admit(author, to, kind, body, **kw), bodies, workers)
        return sorted(records, key=lambda r: r["position"])


def make_root() -> Path:
    return Path(os.path.realpath(tempfile.mkdtemp(prefix="axs-scn-")))


def remove_tree(path) -> None:
    """Remove a scenario's folder; artifacts are read-only, so open the folders first.

    Links are never followed: only real folders inside the scenario's own
    temporary folder have their mode changed.
    """
    path = str(path)
    if os.path.islink(path) or not os.path.isdir(path):
        return
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
    for dirpath, dirnames, _ in os.walk(path):
        for d in dirnames:
            full = os.path.join(dirpath, d)
            if not os.path.islink(full):
                with contextlib.suppress(OSError):
                    os.chmod(full, 0o700)
    shutil.rmtree(path, ignore_errors=True)


def expect_audit_pass(commons: Commons, *flags) -> dict:
    reply = commons.audit("--artifacts", *flags)
    if reply.status != 0 or reply.obj.get("audit") != "pass":
        raise AssertionError(
            "the audit does not pass on the commons this scenario left behind" + reply.describe()
        )
    return reply.obj


def same_path(a, b) -> bool:
    return os.path.realpath(str(a)) == os.path.realpath(str(b))


# --------------------------------------------------------------------------
# Something another process does a little later
# --------------------------------------------------------------------------


class Later(threading.Thread):
    """Run ``action`` after ``delay`` seconds; ``result()`` joins and re-raises."""

    def __init__(self, delay: float, action):
        super().__init__(daemon=True)
        self._delay = delay
        self._action = action
        self._value = None
        self._error = None
        self.start()

    def run(self):
        time.sleep(self._delay)
        try:
            self._value = self._action()
        except BaseException as exc:  # handed to the scenario by result()
            self._error = exc

    def result(self, timeout: float = DEFAULT_TIMEOUT):
        self.join(timeout)
        if self.is_alive():
            raise AssertionError("the delayed action did not end")
        if self._error is not None:
            raise self._error
        return self._value


# --------------------------------------------------------------------------
# The base of every scenario
# --------------------------------------------------------------------------


class ScenarioCase(unittest.TestCase):
    """A scenario: fresh commons, real command, audit at the end.

    ``tearDown`` runs ``axs audit --artifacts`` on every commons the scenario
    created and did not damage on purpose, and fails the scenario if the audit
    does not pass (guarantee G10, and the specification's "audit" column).
    """

    maxDiff = None

    def setUp(self):
        self.root = make_root()
        self.addCleanup(remove_tree, self.root)
        self._commons = []
        self._before_audit = []

    def tearDown(self):
        for action in reversed(self._before_audit):
            action()
        for commons in self._commons:
            if commons.initialised and not commons.damaged:
                expect_audit_pass(commons)

    def before_audit(self, action):
        """Undo something the scenario placed by hand before the closing audit runs."""
        self._before_audit.append(action)

    def damage(self, commons: Commons):
        """This scenario damages the commons on purpose: no closing audit for it."""
        commons.damaged = True

    # -- building --------------------------------------------------------------

    def bare(self, folder: str = "commons") -> Commons:
        """A Commons object for a folder on which ``init`` has not run yet."""
        commons = Commons(self.root, folder)
        self._commons.append(commons)
        return commons

    def commons(self, *names, folder: str = "commons", name: str = "team") -> Commons:
        commons = self.bare(folder)
        commons.init(name)
        for participant in names:
            commons.enroll(participant)
        return commons

    # -- endings ---------------------------------------------------------------

    def ok(self, reply: Reply) -> dict:
        return expect_ok(reply)

    def not_yet(self, reply: Reply) -> dict:
        return expect_not_yet(reply)

    def refusal(self, reply: Reply, code) -> dict:
        return expect_refusal(reply, code)

    def usage(self, reply: Reply) -> dict:
        return expect_usage(reply)

    def failure(self, reply: Reply, code=None, status=3) -> dict:
        return expect_failure(reply, code, status)

    def refuse(self, commons: Commons, code, name: str, *args, **kw) -> Reply:
        """A participant command that must be refused, and must change nothing (G8)."""
        before = commons.head()
        reply = commons.sym(name, *args, **kw)
        expect_refusal(reply, code)
        self.assertEqual(
            commons.head(), before, "G8: after a refusal the journal head is where it was"
        )
        return reply

    def refuse_submit(
        self, commons: Commons, code, author: str, to, kind: str = "note", body=None, **kw
    ) -> Reply:
        """A submission that must be refused, and must change nothing (G8)."""
        before = commons.head()
        reply = commons.submit(author, to, kind, body, **kw)
        expect_refusal(reply, code)
        self.assertEqual(
            commons.head(), before, "G8: after a refusal the journal head is where it was"
        )
        return reply

    def refuse_op(self, commons: Commons, code, command: str, *args, **kw) -> Reply:
        """An operator command that must be refused, and must change nothing (G8)."""
        before = commons.head()
        reply = commons.op(command, *args, **kw)
        expect_refusal(reply, code)
        self.assertEqual(
            commons.head(), before, "G8: after a refusal the journal head is where it was"
        )
        return reply

    def unchanged(self, commons: Commons, action):
        """Run ``action`` and require the journal head to be where it was (G9)."""
        before = commons.head()
        value = action()
        self.assertEqual(commons.head(), before, "G9: the journal head is where it was")
        return value

    def advanced(self, commons: Commons, by: int, action):
        """Run ``action`` and require the journal to have grown by exactly ``by`` events."""
        before = commons.head()
        value = action()
        after = commons.head()
        self.assertEqual(
            after[0], before[0] + by, f"the journal grows by {by} event(s) (section 9)"
        )
        if by:
            self.assertNotEqual(after[1], before[1])
        return value

    def killed(self, reply: Reply) -> Reply:
        self.assertIn(
            reply.status, KILLED, "AXS_FAULT ends the process abruptly" + reply.describe()
        )
        return reply

    # -- frequent steps ----------------------------------------------------------

    def admit(self, commons: Commons, author: str, to, kind: str = "note", body=None, **kw) -> dict:
        """Submit, require the success form of section 6.1, return its ``record``."""
        obj = self.ok(commons.submit(author, to, kind, body, **kw))
        self.check_admission(obj, author)
        self.assertIs(obj["duplicate"], False)
        return obj["record"]

    def present(self, commons: Commons, name: str, limit=None) -> list:
        """Read the worklist; returns its items."""
        return commons.worklist(name, limit)["items"]

    def take(self, commons: Commons, name: str, *records) -> list:
        """Read the worklist, then receive the named records."""
        commons.worklist(name, 64)
        return commons.receive(name, *records)

    # -- forms the specification shows ---------------------------------------------

    def check_path(self, reported, expected):
        self.assertIsInstance(reported, str)
        self.assertTrue(os.path.isabs(reported), f"{reported!r} is an absolute path")
        self.assertTrue(same_path(reported, expected), f"{reported!r} is {str(expected)!r}")

    def check_admission(self, obj: dict, author: str | None = None):
        """The success object of ``submit`` and ``resubmit`` (section 6.1)."""
        record = obj["record"]
        self.assertIsInstance(record, dict)
        self.assertRegex(record["id"], UUID_RE)
        self.assertRegex(record["label"], LABEL_RE)
        if author is not None:
            self.assertRegex(record["label"], r"\A" + re.escape(author) + r"-[1-9][0-9]*\Z")
        self.assertRegex(record["fingerprint"], HEX64_RE)
        self.assertTrue(is_int(record["position"]) and record["position"] >= 1)
        self.assertTrue(is_int(record["admitted_at_ms"]))
        self.assertEqual(obj["state"], "admitted")
        self.assertIsInstance(obj["duplicate"], bool)

    def check_record(self, record: dict):
        """The required members of section 4.1 and the optional subject."""
        self.assertIsInstance(record, dict)
        self.assertEqual(set(record) - {"subject"}, set(RECORD_MEMBERS))
        if "subject" in record:
            self.assertIsInstance(record["subject"], str)
            self.assertTrue(record["subject"].strip())
            self.assertLessEqual(len(record["subject"]), 120)
            self.assertNotRegex(record["subject"], r"[\x00-\x1f\x7f\x85\u2028\u2029]")
        self.assertTrue(is_int(record["axs"]) and record["axs"] == 1)
        self.assertRegex(record["id"], UUID_RE)
        self.assertIsInstance(record["author"], str)
        self.assertRegex(record["author"], NAME_RE)
        recipients = record["recipients"]
        self.assertIsInstance(recipients, list)
        self.assertTrue(1 <= len(recipients) <= RECIPIENTS_MAX)
        self.assertEqual(
            recipients, sorted(set(recipients)), "recipients are distinct and ascending (4.1)"
        )
        self.assertNotIn(record["author"], recipients)
        self.assertRegex(record["exchange"], UUID_RE)
        if not record["causes"]:
            self.assertEqual(
                record["exchange"],
                record["id"],
                "section 4.1: a record without causes opens its own exchange",
            )
        self.assertIn(record["kind"], KINDS)
        self.assertIsInstance(record["body"], str)
        self.assertTrue(1 <= len(record["body"].encode("utf-8")) <= BODY_MAX)
        self.assertNotIn("\x00", record["body"])
        causes = record["causes"]
        self.assertIsInstance(causes, list)
        self.assertTrue(len(causes) <= CAUSES_MAX and len(set(causes)) == len(causes))
        for cause in causes:
            self.assertRegex(cause, UUID_RE)
        refs = record["refs"]
        self.assertIsInstance(refs, list)
        self.assertLessEqual(len(refs), REFS_MAX)
        for ref in refs:
            self.assertIn(set(ref), ({"sha256", "size"}, {"sha256", "size", "name"}))
            if "name" in ref:
                self.assertRegex(ref["name"], r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
            self.assertRegex(ref["sha256"], HEX64_RE)
            self.assertTrue(is_int(ref["size"]) and 0 <= ref["size"] <= ARTIFACT_MAX)
        self.assertEqual(len({r["sha256"] for r in refs}), len(refs))

    def check_moment(self, moment: dict):
        self.assertIsInstance(moment, dict)
        self.assertTrue(is_int(moment["position"]) and moment["position"] >= 1)
        self.assertTrue(is_int(moment["at_ms"]))

    def check_labels(self, labels, author: str | None = None):
        self.assertIsInstance(labels, list)
        for label in labels:
            self.assertRegex(label, LABEL_RE)
            if author is not None:
                self.assertTrue(label.startswith(author + "-"), f"{label} is by {author}")

    def check_receipt(self, receipt: dict):
        """The receipt of section 6.1, and the order of section 5 inside it (G7)."""
        record = receipt["record"]
        self.assertRegex(record["id"], UUID_RE)
        self.assertRegex(record["label"], LABEL_RE)
        self.assertRegex(record["fingerprint"], HEX64_RE)
        self.assertIn(record["kind"], KINDS)
        self.assertIsInstance(record["author"], str)
        self.assertTrue(record["label"].startswith(record["author"] + "-"))
        self.assertRegex(record["exchange"], UUID_RE)
        self.check_moment(receipt["admitted"])
        asks = record["kind"] in ASKS
        recipients = receipt["recipients"]
        self.assertIsInstance(recipients, dict)
        self.assertTrue(1 <= len(recipients) <= RECIPIENTS_MAX)
        positions = [receipt["admitted"]["position"]]
        for name, entry in recipients.items():
            self.assertIn(entry["state"], STATES)
            presented, received = entry["presented"], entry["received"]
            if entry["state"] == "admitted":
                self.assertIsNone(presented, f"{name}: not presented yet")
                self.assertIsNone(received, f"{name}: not received yet")
            else:
                self.check_moment(presented)
                positions.append(presented["position"])
                self.assertGreater(
                    presented["position"],
                    receipt["admitted"]["position"],
                    "G7: presentation needs admission",
                )
                if entry["state"] == "presented":
                    self.assertIsNone(received, f"{name}: not received yet")
                else:
                    self.check_moment(received)
                    positions.append(received["position"])
                    self.assertGreater(
                        received["position"],
                        presented["position"],
                        "G7: reception needs presentation",
                    )
            # Section 6.1: answered_by is present only for a request or a question.
            if asks:
                # answered_by: the results by this recipient that cite the record (4.3).
                self.check_labels(entry["answered_by"], name)
                self.check_labels(entry["released_by"], record["author"])
                expected = (
                    "answered"
                    if entry["answered_by"]
                    else "released"
                    if entry["released_by"]
                    else "open"
                )
                self.assertEqual(entry["answer"], expected)
            else:
                for key in ("answered_by", "released_by", "answer"):
                    self.assertNotIn(key, entry, f"{name}: only requests and questions")
        least = min(STATES.index(entry["state"]) for entry in recipients.values())
        self.assertEqual(
            receipt["state"],
            STATES[least],
            "section 5: the overall state is the least advanced among the recipients",
        )
        if asks:
            answers = {entry["answer"] for entry in recipients.values()}
            expected = next(state for state in ("open", "answered", "released") if state in answers)
            self.assertEqual(receipt["answer"], expected)
        else:
            self.assertNotIn("answer", receipt, "answer is only for requests and questions")
        self.assertTrue(is_int(receipt["observed_position"]))
        self.assertGreaterEqual(receipt["observed_position"], max(positions))

    def check_item(self, item: dict, worklist: bool = False):
        """One item of a worklist reply or of a read reply (section 6.1)."""
        self.check_record(item["record"])
        self.assertRegex(item["label"], LABEL_RE)
        self.assertTrue(item["label"].startswith(item["record"]["author"] + "-"))
        self.assertTrue(is_int(item["position"]) and item["position"] >= 1)
        self.assertTrue(is_int(item["admitted_at_ms"]))
        # corrected_by: corrections by the same author, in admission order (6.1).
        self.check_labels(item["corrected_by"], item["record"]["author"])
        if worklist:
            self.assertTrue(is_int(item["presented_at_ms"]))
            self.assertGreaterEqual(item["presented_at_ms"], item["admitted_at_ms"])

    def check_worklist(self, obj: dict, name: str | None = None) -> list:
        """The worklist reply of section 6.1; items oldest first."""
        items = obj["items"]
        self.assertIsInstance(items, list)
        for item in items:
            self.check_item(item, worklist=True)
            if name is not None:
                self.assertIn(
                    name, item["record"]["recipients"], "G1: only records addressed to the caller"
                )
        positions = [item["position"] for item in items]
        self.assertEqual(positions, sorted(set(positions)), "the oldest records first (6.1)")
        self.assertTrue(is_int(obj["remaining"]) and obj["remaining"] >= 0)
        return items

    def check_read_page(self, obj: dict, since: int | None = None) -> list:
        """The reply of ``read --exchange`` and ``read --since`` (section 6.1)."""
        items = obj["items"]
        self.assertIsInstance(items, list)
        self.assertLessEqual(len(items), READ_MAX)
        for item in items:
            self.check_item(item)
        positions = [item["position"] for item in items]
        self.assertEqual(positions, sorted(set(positions)), "admission order (6.1)")
        self.assertTrue(is_int(obj["next"]))
        self.assertIsInstance(obj["more"], bool)
        if since is not None:
            for p in positions:
                self.assertGreater(p, since, "--since returns records admitted after the position")
            # Appendix A: next is the last returned position, or POSITION when none is.
            self.assertEqual(obj["next"], positions[-1] if positions else since)
        return items

    def check_read_record(self, obj: dict) -> dict:
        """``read RECORD``: the record with its label, corrections and receipt (section 6.1)."""
        self.check_record(obj["record"])
        self.assertRegex(obj["label"], LABEL_RE)
        self.assertTrue(obj["label"].startswith(obj["record"]["author"] + "-"))
        self.check_labels(obj["corrected_by"], obj["record"]["author"])
        self.check_receipt(obj["receipt"])
        self.assertEqual(obj["receipt"]["record"]["id"], obj["record"]["id"])
        self.assertEqual(obj["receipt"]["record"]["label"], obj["label"])
        return obj

    def check_whoami(self, obj: dict, commons: Commons, name: str, others=None) -> dict:
        """The whoami reply of section 6.1."""
        self.assertEqual(obj["participant"], name)
        self.assertEqual(obj["commons"]["id"], commons.id)
        self.assertEqual(obj["commons"]["name"], commons.name)
        self.assertIsInstance(obj["others"], list)
        for other in obj["others"]:
            self.assertIsInstance(other, str)
        self.assertNotIn(name, obj["others"])
        if others is not None:
            self.assertEqual(sorted(obj["others"]), sorted(others))
        for member in ("worklist", "owed_by_me", "owed_to_me", "drafts"):
            self.assertTrue(is_int(obj[member]) and obj[member] >= 0, member)
        self.check_path(obj["folders"]["outgoing"], commons.work(name, "outgoing"))
        self.check_path(obj["folders"]["incoming"], commons.work(name, "incoming"))
        self.assertTrue(is_int(obj["axs"]) and obj["axs"] == 1)
        self.assertIsInstance(obj["version"], str)
        return obj

    def check_drafts(self, obj: dict) -> list:
        drafts = obj["drafts"]
        self.assertIsInstance(drafts, list)
        for draft in drafts:
            self.assertRegex(draft["id"], UUID_RE)
            self.assertIn(draft["kind"], KINDS)
            self.assertIsInstance(draft["recipients"], list)
            for name in draft["recipients"]:
                self.assertIsInstance(name, str)
            # Section 6.1: the size of the record's canonical bytes.
            self.assertTrue(is_int(draft["bytes"]) and draft["bytes"] >= 1)
        return drafts

    def check_received(self, obj: dict) -> list:
        received = obj["received"]
        self.assertIsInstance(received, list)
        for entry in received:
            self.assertRegex(entry["id"], UUID_RE)
            self.assertRegex(entry["label"], LABEL_RE)
            self.assertIsInstance(entry["duplicate"], bool)
        return received

    def check_pending(self, obj: dict) -> dict:
        for entry in obj["owed_by_me"]:
            self.assertRegex(entry["id"], UUID_RE)
            self.assertRegex(entry["label"], LABEL_RE)
            self.assertIn(entry["kind"], ASKS)
            self.assertIsInstance(entry["author"], str)
            self.assertTrue(entry["label"].startswith(entry["author"] + "-"))
            self.assertTrue(is_int(entry["admitted_at_ms"]))
        for entry in obj["owed_to_me"]:
            self.assertRegex(entry["id"], UUID_RE)
            self.assertRegex(entry["label"], LABEL_RE)
            self.assertIn(entry["kind"], ASKS)
            self.assertIsInstance(entry["waiting_on"], list)
            self.assertTrue(entry["waiting_on"], "a record owed to me waits on somebody")
            self.assertTrue(is_int(entry["admitted_at_ms"]))
        return obj

    def check_status(self, obj: dict, commons: Commons) -> dict:
        """The status reply of section 6.2."""
        self.assertEqual((obj["commons"]["id"], obj["commons"]["name"]), (commons.id, commons.name))
        journal = obj["journal"]
        self.assertTrue(is_int(journal["position"]) and journal["position"] >= 1)
        self.assertRegex(journal["hash"], HEX64_RE)
        self.assertTrue(is_int(obj["records"]) and obj["records"] >= 0)
        self.assertTrue(is_int(obj["artifacts"]) and obj["artifacts"] >= 0)
        self.assertIsInstance(obj["participants"], dict)
        for name, entry in obj["participants"].items():
            self.assertRegex(name, NAME_RE)
            self.assertIsInstance(entry["runtime"], str)
            self.assertIsInstance(entry["signals"], bool)
            self.assertTrue(is_int(entry["worklist"]) and entry["worklist"] >= 0)
            self.assertTrue(
                entry["oldest_unreceived_ms"] is None or is_int(entry["oldest_unreceived_ms"])
            )
            self.assertEqual(entry["oldest_unreceived_ms"] is None, entry["worklist"] == 0)
            self.assertTrue(is_int(entry["owed"]) and entry["owed"] >= 0)
            self.assertTrue(entry["last_wrote_ms"] is None or is_int(entry["last_wrote_ms"]))
            self.assertTrue(entry["last_read_ms"] is None or is_int(entry["last_read_ms"]))
        last = obj["refusals"]["last_24h"]
        self.assertIsInstance(last, dict)
        for code, count in last.items():
            self.assertIn(code, REFUSALS)
            self.assertTrue(is_int(count) and count >= 0)
        return obj

    def check_audit_pass(self, obj: dict) -> dict:
        self.assertEqual(obj["audit"], "pass")
        for member in ("events", "records", "position"):
            self.assertTrue(is_int(obj[member]) and obj[member] >= 0, member)
        self.assertRegex(obj["hash"], HEX64_RE)
        # Section 9: positions count events 1, 2, 3 ...
        self.assertEqual(obj["events"], obj["position"])
        return obj

    def check_artifact(self, artifact: dict, data: bytes | None = None) -> dict:
        self.assertRegex(artifact["sha256"], HEX64_RE)
        self.assertTrue(is_int(artifact["size"]) and 0 <= artifact["size"] <= ARTIFACT_MAX)
        if data is not None:
            self.assertEqual(artifact["sha256"], sha256_hex(data))
            self.assertEqual(artifact["size"], len(data))
        return artifact

    def check_signal(self, obj: dict, to: str) -> dict:
        signal = obj["signal"]
        self.assertEqual(signal["to"], to)
        self.assertRegex(signal["nonce"], NONCE_RE)
        self.assertIn(signal["outcome"], SIGNAL_OUTCOMES)
        return signal

    def check_await(self, obj: dict, satisfied: bool) -> dict:
        self.assertIs(obj["satisfied"], satisfied)
        self.check_receipt(obj["receipt"])
        return obj

    def check_watch(self, obj: dict) -> dict:
        # Section 6.1: "new" counts the unreceived records not yet presented, so new <= worklist.
        self.assertTrue(is_int(obj["new"]) and obj["new"] >= 0)
        self.assertTrue(is_int(obj["worklist"]) and obj["worklist"] >= 0)
        self.assertLessEqual(obj["new"], obj["worklist"])
        return obj
