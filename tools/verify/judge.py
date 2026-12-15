#!/usr/bin/env python3
"""Judge AXS-1's guarantees on the real axs command; exit 1 if a row fails or did not run."""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import functools
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
VOCABULARY: dict[str, Any] = json.loads((ROOT / "spec" / "vocabulary.json").read_text("utf-8"))
REFUSALS: frozenset[str] = frozenset(VOCABULARY["refusals"])
FAILURES: frozenset[str] = frozenset(VOCABULARY["failures"])
EXITS = frozenset({0, 1, 2, 3, 4, 64, 74})  # section 10
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
HEX64 = re.compile(r"[0-9a-f]{64}")
SIGNAL_TEXT = re.compile(r"AXS: worklist ([0-9a-f]{16})")
RECORD_MEMBERS = {"axs", "id", "author", "recipients", "exchange", "kind", "body", "causes", "refs"}

NOT_FROM_OUTSIDE: dict[str, str] = {
    "unsupported_platform": (
        "AXS-1 section 10: on a platform this release supports no command produces it,"
        " so no test reaches it from outside"
    ),
}


GUARANTEE = re.compile(r"^\| (G\d+) \| \*\*(.+?)\.\*\* ", re.MULTILINE)


def spec_titles() -> dict[str, str]:
    """Return each guarantee's title as section 11 of spec/AXS-1.md states it."""
    text = (ROOT / "spec" / "AXS-1.md").read_text("utf-8")
    section = text.split("## 11.", 1)[-1].split("\n## ", 1)[0]
    return dict(GUARANTEE.findall(section))


def shown_title(row: Row, titles: dict[str, str]) -> str:
    """A guarantee row shows section 11's title; any other row its own."""
    base = re.match(r"G\d+", row.name)
    if base is None:
        return row.title
    title = titles.get(base.group())
    if title is None:
        raise RowFailedError(f"section 11 of spec/AXS-1.md gives no title for {base.group()}")
    return title if row.name == base.group() else f"{title} ({row.title})"


class RowFailedError(Exception):
    """A row's expectation did not hold."""


class RowNotRunError(Exception):
    """A row could not reach what it checks; never a PASS and never a catch."""


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RowFailedError(message)


def canonical(value: Any) -> bytes:
    """RFC 8785 for the values a record holds: objects, arrays, strings and integers."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def fingerprint(record: dict[str, Any]) -> str:
    return hashlib.sha256(canonical(record)).hexdigest()


@dataclass
class Reply:
    argv: list[str]
    exit: int
    obj: dict[str, Any] | None
    out: str
    err: str

    @property
    def code(self) -> str | None:
        if self.obj is None:
            return None
        for member in ("refusal", "failure"):
            part = self.obj.get(member)
            if isinstance(part, dict):
                code = part.get("code")
                return code if isinstance(code, str) else None
        return None

    def brief(self) -> str:
        shown = " ".join(self.argv)
        return f"`axs {shown}` exit {self.exit} code {self.code} out {self.out.strip()[:160]!r}"


@dataclass
class Ledger:
    calls: int = 0
    framing: list[str] = field(default_factory=list)
    codes: set[str] = field(default_factory=set)
    refusals_checked: int = 0
    refusals_moved: list[str] = field(default_factory=list)
    failures_checked: int = 0
    failures_moved: list[str] = field(default_factory=list)
    reads_checked: int = 0
    reads_moved: list[str] = field(default_factory=list)


class Axs:
    """Runs the real command and keeps the ledger every row adds to."""

    def __init__(self, src: Path, home: Path) -> None:
        self.src = src
        self.ledger = Ledger()
        self.partial = False
        self.env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "PYTHONPATH": str(src),
            "PYTHONDONTWRITEBYTECODE": "1",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "HOME": str(home),
            "TMPDIR": str(home),
        }

    def argv(self, args: Sequence[str], enrollment: str | None, commons: Path | None) -> list[str]:
        full = list(args)
        if enrollment is not None:
            full += ["--enrollment", enrollment]
        if commons is not None:
            full += ["--commons", str(commons)]
        return full

    def start(
        self,
        args: Sequence[str],
        enrollment: str | None = None,
        commons: Path | None = None,
        env_extra: dict[str, str] | None = None,
        program: Sequence[str] | None = None,
        bare_env: dict[str, str] | None = None,
    ) -> tuple[list[str], subprocess.Popen[bytes]]:
        """Start the command; ``program`` replaces ``python -m axs``, ``bare_env`` the env."""
        full = self.argv(args, enrollment, commons)
        env = dict(self.env) if bare_env is None else dict(bare_env)
        env.update(env_extra or {})
        command = [sys.executable, "-P", "-m", "axs"] if program is None else list(program)
        proc = subprocess.Popen(
            [*command, *full],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
        return full, proc

    def finish(
        self, full: list[str], proc: subprocess.Popen[bytes], stdin: str | None, timeout: float
    ) -> Reply:
        try:
            out_b, err_b = proc.communicate(
                None if stdin is None else stdin.encode("utf-8"), timeout=timeout
            )
        except subprocess.TimeoutExpired:
            kill_group(proc)
            proc.communicate()
            raise RowNotRunError(
                f"`axs {' '.join(full)}` did not end within {timeout:.0f} s"
            ) from None
        if proc.returncode < 0:
            raise RowNotRunError(f"`axs {' '.join(full)}` ended by signal {-proc.returncode}")
        return self.frame(full, proc.returncode, out_b, err_b)

    def run_many(
        self, args: Sequence[str], enrollment: str, count: int, timeout: float = 60.0
    ) -> list[Reply]:
        """Start COUNT copies at once; every started child is reaped, also when one fails."""
        started: list[tuple[list[str], subprocess.Popen[bytes]]] = []
        try:
            for _ in range(count):
                started.append(self.start(args, enrollment))
            return [self.finish(full, proc, None, timeout) for full, proc in started]
        finally:
            for _full, proc in started:
                if proc.returncode is None:
                    kill_group(proc)
                    proc.communicate()

    def run(
        self,
        args: Sequence[str],
        enrollment: str | None = None,
        commons: Path | None = None,
        stdin: str | None = None,
        timeout: float = 90.0,
        env_extra: dict[str, str] | None = None,
    ) -> Reply:
        full, proc = self.start(args, enrollment, commons, env_extra)
        return self.finish(full, proc, stdin, timeout)

    def frame(self, full: list[str], status: int, out_b: bytes, err_b: bytes) -> Reply:
        """Section 10 and Appendix A: one JSON object, the exit table, the body that matches it."""
        self.ledger.calls += 1
        out = out_b.decode("utf-8", "replace")
        err = err_b.decode("utf-8", "replace")
        obj: dict[str, Any] | None = None
        problems: list[str] = []
        if status == 0 and asks_body(full):
            return self.frame_body(full, out_b, out, err)
        if status == OUTPUT_LOST:
            return self.frame_lost(full, out, err)
        try:
            parsed = json.loads(out_b.decode("utf-8"), parse_constant=not_json)
        except (UnicodeDecodeError, ValueError) as error:
            problems.append(f"standard output is not one JSON object ({error})")
        else:
            if isinstance(parsed, dict):
                obj = parsed
            else:
                problems.append("standard output is JSON but not an object")
        if out and not out.endswith("\n"):
            problems.append("standard output does not end in a newline")
        if status not in EXITS:
            problems.append(f"exit status {status} is not in section 10's table")
        if obj is not None:
            problems += body_matches_status(status, obj, full)
            if layout(out) != layout(json.dumps(obj, indent=2) + "\n"):
                problems.append("standard output is not indented by two spaces (Appendix A)")
        reply = Reply(full, status, obj, out, err)
        code = reply.code
        if code is not None:
            self.ledger.codes.add(code)
        if problems:
            self.ledger.framing.append(f"`axs {' '.join(full)}`: " + "; ".join(problems))
        return reply

    def frame_body(self, full: list[str], out_b: bytes, out: str, err: str) -> Reply:
        """Sections 6.1 and 7: the one success that is not JSON. Its
        standard output is the body alone, well-formed UTF-8 of 1 to 65,536 bytes."""
        problems: list[str] = []
        try:
            text = out_b.decode("utf-8")
        except UnicodeDecodeError as error:
            problems.append(f"the body is not well-formed UTF-8 ({error})")
        else:
            if not 1 <= len(out_b) <= BODY_BYTES or "\x00" in text or not text.strip(BLANK):
                problems.append(f"the body of {len(out_b)} bytes is not a legal body")
        if problems:
            self.ledger.framing.append(f"`axs {' '.join(full)}`: " + "; ".join(problems))
        return Reply(full, 0, None, out, err)

    def frame_lost(self, full: list[str], out: str, err: str) -> Reply:
        """Section 10: at 74 standard output holds at most a part,
        which is not a reply, and standard error holds one line."""
        lines = err.splitlines()
        if len(lines) != 1 or not lines[0].strip():
            self.ledger.framing.append(
                f"`axs {' '.join(full)}`: exit 74 with {len(lines)} lines on standard error, "
                "not one"
            )
        return Reply(full, OUTPUT_LOST, None, out, err)

    def head(self, commons: Path) -> tuple[int, str]:
        reply = self.run(["status"], commons=commons)
        check(reply.exit == 0 and reply.obj is not None, f"status did not answer: {reply.brief()}")
        assert reply.obj is not None
        journal = reply.obj.get("journal", {})
        check(isinstance(journal, dict), f"status has no journal object: {reply.brief()}")
        position, digest = journal.get("position"), journal.get("hash")
        check(
            isinstance(position, int) and isinstance(digest, str),
            f"status journal head malformed: {journal}",
        )
        return position, digest


def kill_group(proc: subprocess.Popen[bytes]) -> None:
    """SIGKILL the command's process group; macOS answers EPERM for a group that already exited."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        with contextlib.suppress(ProcessLookupError):
            proc.kill()


STRING = re.compile(r'"(?:[^"\\]|\\.)*"')


def layout(text: str) -> list[tuple[int, str]]:
    """Each line's indentation and its tokens, strings emptied: escapes and spacing are free."""
    lines = STRING.sub('""', text).split("\n")
    return [(len(line) - len(line.lstrip(" ")), "".join(line.split())) for line in lines]


def is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def deadline_matches(command: str, obj: dict[str, Any]) -> bool:
    """Section 5: await's deadline is satisfied false with a receipt; watch's is new 0."""
    if obj.get("ok") is not True:
        return False
    if command == "await":
        return obj.get("satisfied") is False and isinstance(obj.get("receipt"), dict)
    if command == "watch":
        return obj.get("new") == 0 and is_int(obj.get("new")) and is_int(obj.get("worklist"))
    return False


def body_matches_status(status: int, obj: dict[str, Any], full: Sequence[str]) -> list[str]:
    problems: list[str] = []
    ok = obj.get("ok")
    command = full[0] if full else ""
    if status == 0 and ok is not True:
        problems.append('exit 0 without "ok": true')
    if status == 1 and not deadline_matches(command, obj):
        problems.append(f"exit 1 from {command} without its deadline reply (section 5)")
    if status == 2:
        refusal = obj.get("refusal")
        if ok is not False or not isinstance(refusal, dict):
            problems.append('exit 2 without "ok": false and a refusal object')
        elif not in_vocabulary(refusal.get("code"), REFUSALS) or not isinstance(
            refusal.get("detail"), str
        ):
            problems.append(
                f"exit 2 with a refusal code outside the vocabulary or no detail: {refusal}"
            )
    if status in (3, 4):
        problems += failure_matches_status(status, ok, obj.get("failure"))
        if status == 4:
            problems += resubmit_named(full, obj.get("failure"))
            problems += signal_next(full, obj.get("failure"))
    if status == 64 and not (ok is False and isinstance(obj.get("usage"), str)):
        problems.append('exit 64 without "ok": false and a usage text')
    return problems


BLANK = "\t\n\r\x0b\x0c "
OUTPUT_LOST = 74


def asks_body(full: Sequence[str]) -> bool:
    """`axs read RECORD --body`: the command whose success prints the body alone."""
    flags = full[: full.index("--")] if "--" in full else full
    return (
        bool(flags)
        and flags[0] == "read"
        and "--body" in flags
        and not {"-h", "--help"}.intersection(flags)
    )


def not_json(constant: str) -> None:
    """NaN and the infinities are not JSON (Appendix A); Python's decoder would accept them."""
    raise ValueError(f"{constant} is not a JSON value")


# Sections 8 and 10: status, axs receipt RECORD for the record the signal was about, and do
# not repeat the signal. The text on what status shows takes either form: an earlier build says
# it shows no signal; the current one that it shows the participant's signal totals, not this
# signal's outcome.
SIGNAL_NEXT = ("status", "do not repeat", "axs receipt")
SIGNAL_STATUS = (("no signal",), ("totals", "not the outcome"))


def signal_next(full: Sequence[str], failure: object) -> list[str]:
    """Sections 8 and 10: after exit 4, a signal's next says status shows no intent or outcome,
    names axs receipt for the record, and not to repeat the signal."""
    if not full or full[0] != "signal" or not isinstance(failure, dict):
        return []
    text = str(failure.get("next")).lower()
    said = any(all(words in text for words in form) for form in SIGNAL_STATUS)
    if all(word in text for word in SIGNAL_NEXT) and said:
        return []
    return [
        "exit 4 signal whose next does not say what status shows of signals, axs receipt, "
        f"do not repeat: {failure}"
    ]


def failure_matches_status(status: int, ok: object, failure: object) -> list[str]:
    """Exit 3 is a failure with nothing committed; exit 4 one whose commit is unknown."""
    if ok is not False or not isinstance(failure, dict):
        return [f'exit {status} without "ok": false and a failure object']
    problems: list[str] = []
    committed = "no" if status == 3 else "unknown"
    if not in_vocabulary(failure.get("code"), FAILURES):
        problems.append(f"exit {status} with a failure code outside the vocabulary: {failure}")
    if failure.get("committed") != committed:
        problems.append(f'exit {status} without "committed": "{committed}"')
    if not isinstance(failure.get("detail"), str):
        problems.append(f"exit {status} failure without a detail")
    if status == 4 and not isinstance(failure.get("next"), str):
        problems.append('exit 4 failure without "next"')
    return problems


def in_vocabulary(code: object, codes: frozenset[str] | set[str]) -> bool:
    return isinstance(code, str) and code in codes


ANY_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
READ_HINT = re.compile(
    r"(?<![\w-])axs read ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?![\w-])"
)
RESUBMIT = re.compile(
    r"(?<![\w-])axs resubmit ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
    r"(?![\w-])"
)


def resubmit_named(full: Sequence[str], failure: object) -> list[str]:
    """Section 10: after exit 4, a submission's next names axs resubmit or axs read, its id only."""
    if (
        not full
        or full[0] not in ("submit", "resubmit", "ask", "answer")
        or not isinstance(failure, dict)
    ):
        return []
    text = str(failure.get("next"))
    hints = RESUBMIT.findall(text) + READ_HINT.findall(text)
    named = set(hints) if len(hints) == 1 else set(hints) | {""}
    given = submitted_id(full)
    ids = {m.lower() for m in ANY_ID.findall(text)}
    if len(named) != 1 or ids != named or (given is not None and named != {given}):
        return [
            f"exit 4 submission whose next is not one axs resubmit or axs read {given or 'ID'}: "
            f"{failure}"
        ]
    return []


VALUED = frozenset(
    {
        "--enrollment",
        "--commons",
        "--to",
        "--kind",
        "--body",
        "--body-file",
        "--cause",
        "--ref",
        "--id",
    }
)


def submitted_id(full: Sequence[str]) -> str | None:
    """The id a submit gave with --id ID or --id=ID, or resubmit's positional ID."""
    positional: list[str] = []
    index = 1
    while index < len(full):
        arg = full[index]
        if arg == "--":
            positional.extend(full[index + 1 :])
            break
        if arg.startswith("--id="):  # the store keeps and names an id in lower case
            return arg.split("=", 1)[1].lower()
        if arg == "--id" and index + 1 < len(full):
            return full[index + 1].lower()
        if arg in VALUED:
            index += 2
            continue
        if not arg.startswith("--"):
            positional.append(arg)
        index += 1
    return positional[0].lower() if full[0] == "resubmit" and positional else None


class World:
    """One fresh commons with enrolled participants."""

    def __init__(self, x: Axs, base: Path, names: Iterable[str], name: str = "judge") -> None:
        self.x = x
        self.base = base
        self.dir = base / "commons"
        self.enrollment: dict[str, str] = {}
        reply = self.ok(["init", "--name", name], commons=self.dir)
        assert reply.obj is not None
        self.init_reply = reply.obj
        for participant in names:
            self.enroll(participant)

    def ok(
        self,
        args: Sequence[str],
        who: str | None = None,
        commons: Path | None = None,
        stdin: str | None = None,
    ) -> Reply:
        reply = self.run(args, who, commons, stdin)
        check(reply.exit == 0, f"expected success: {reply.brief()}")
        return reply

    def run(
        self,
        args: Sequence[str],
        who: str | None = None,
        commons: Path | None = None,
        stdin: str | None = None,
    ) -> Reply:
        enrollment = self.enrollment[who] if who is not None else None
        return self.x.run(args, enrollment=enrollment, commons=commons, stdin=stdin)

    def enroll(self, participant: str, *extra: str) -> Reply:
        reply = self.ok(["enroll", participant, *extra], commons=self.dir)
        assert reply.obj is not None
        self.enrollment[participant] = str(reply.obj["enrollment"])
        return reply

    def head(self) -> tuple[int, str]:
        return self.x.head(self.dir)

    def outgoing(self, participant: str) -> Path:
        return self.dir / "work" / participant / "outgoing"

    def drafts(self, participant: str) -> Path:
        return self.dir / "work" / participant / "drafts"

    def refused(
        self,
        code: str,
        args: Sequence[str],
        who: str | None = None,
        commons: Path | None = None,
        stdin: str | None = None,
    ) -> Reply:
        """Exit 2 with CODE, and the journal head where it was (G8)."""
        before = self.head()
        reply = self.run(args, who, commons, stdin)
        after = self.head()
        self.x.ledger.refusals_checked += 1
        if reply.exit == 2 and before != after:
            self.x.ledger.refusals_moved.append(f"{reply.brief()}: head {before} -> {after}")
        check(reply.exit == 2 and reply.code == code, f"expected refusal {code}: {reply.brief()}")
        check(before == after, f"refusal {code} moved the journal head {before} -> {after}")
        return reply

    def failed(
        self, code: str, args: Sequence[str], who: str | None = None, commons: Path | None = None
    ) -> Reply:
        """Exit 3 with CODE, and nothing committed: the head where it was (section 10)."""
        before = self.head()
        reply = self.run(args, who, commons)
        after = self.head()
        self.x.ledger.failures_checked += 1
        if reply.exit == 3 and before != after:
            self.x.ledger.failures_moved.append(f"{reply.brief()}: head {before} -> {after}")
        check(
            reply.exit == 3 and reply.code == code,
            f"expected failure {code} with exit 3: {reply.brief()}",
        )
        check(
            before == after,
            f"failure {code} with nothing committed moved the head {before} -> {after}",
        )
        return reply

    def reads(
        self,
        args: Sequence[str],
        who: str | None = None,
        commons: Path | None = None,
        exits: Iterable[int] = (0,),
    ) -> Reply:
        """A command that writes nothing (G9): the head where it was."""
        before = self.head()
        reply = self.run(args, who, commons)
        after = self.head()
        self.x.ledger.reads_checked += 1
        if before != after:
            self.x.ledger.reads_moved.append(f"{reply.brief()}: head {before} -> {after}")
        check(reply.exit in set(exits), f"read ended unexpectedly: {reply.brief()}")
        check(before == after, f"`axs {' '.join(args)}` wrote: head {before} -> {after}")
        return reply

    def submit(
        self,
        author: str,
        to: Sequence[str],
        kind: str = "note",
        body: str | None = "judge body",
        causes: Sequence[str] = (),
        refs: Sequence[str] = (),
        rid: str | None = None,
        stdin: str | None = None,
    ) -> list[str]:
        args = ["submit", "--to", ",".join(to), "--kind", kind]
        if stdin is not None:
            args += ["--body-stdin"]
        elif body is not None:
            args += ["--body", body]
        for cause in causes:
            args += ["--cause", cause]
        for ref in refs:
            args += ["--ref", ref]
        if rid is not None:
            args += ["--id", rid]
        return args

    def post(self, author: str, to: Sequence[str], kind: str = "note", **kw: Any) -> dict[str, Any]:
        stdin = kw.get("stdin")
        reply = self.ok(self.submit(author, to, kind, **kw), author, stdin=stdin)
        assert reply.obj is not None
        record = reply.obj.get("record")
        check(isinstance(record, dict), f"submit success without a record: {reply.brief()}")
        assert isinstance(record, dict)
        check(reply.obj.get("state") == "admitted", f"submit success not admitted: {reply.brief()}")
        return record

    def worklist(self, who: str, limit: int | None = None) -> dict[str, Any]:
        args = ["worklist"] + ([] if limit is None else ["--limit", str(limit)])
        reply = self.ok(args, who)
        assert reply.obj is not None
        return reply.obj

    def receipt(self, who: str, record: str) -> dict[str, Any]:
        reply = self.reads(["receipt", record], who)
        assert reply.obj is not None
        return reply.obj

    def audit(self, commons: Path | None = None, artifacts: bool = False) -> Reply:
        return self.run(
            ["audit"] + (["--artifacts"] if artifacts else []), commons=commons or self.dir
        )


@dataclass
class Row:
    name: str
    title: str
    defends: str
    fn: Callable[[Axs, Path], str]
    slow: bool = False


ROWS: list[Row] = []


def row(
    name: str, title: str, defends: str, slow: bool = False
) -> Callable[[Callable[[Axs, Path], str]], Callable[[Axs, Path], str]]:
    def wrap(fn: Callable[[Axs, Path], str]) -> Callable[[Axs, Path], str]:
        ROWS.append(Row(name, title, defends, fn, slow))
        return fn

    return wrap


@row(
    "A1",
    "conventions: replies of version, init, enroll, whoami; layout and modes",
    "Appendix A; 3.2; 3.4; 6.1 whoami",
)
def a1(x: Axs, base: Path) -> str:
    version = x.run(["version"])
    check(
        version.exit == 0 and version.obj is not None and version.obj.get("axs") == 1,
        f"version: {version.brief()}",
    )
    assert version.obj is not None
    w = World(x, base, ["alpha"], name="conventions")
    init = w.init_reply
    check(
        UUID_RE.fullmatch(str(init.get("commons", {}).get("id", ""))) is not None,
        f"init id: {init}",
    )
    check(init.get("commons", {}).get("name") == "conventions", f"init name: {init}")
    check(Path(str(init.get("folder", ""))).is_absolute(), f"init folder not absolute: {init}")
    mode = stat.S_IMODE(w.dir.stat().st_mode)
    check(mode == 0o700, f"commons folder mode {oct(mode)}, not 0700 (3.2)")
    identity = json.loads((w.dir / "commons.json").read_text("utf-8"))
    check(
        set(identity) == {"axs", "id", "name", "created_at_ms"} and identity["axs"] == 1,
        f"commons.json: {identity}",
    )
    check(identity["id"] == init["commons"]["id"], "commons.json id differs from init's reply")
    enroll = w.enroll("beta", "--runtime", "human")
    assert enroll.obj is not None
    check(enroll.obj.get("participant") == "beta", f"enroll reply: {enroll.obj}")
    enrollment = Path(str(enroll.obj.get("enrollment")))
    command = Path(str(enroll.obj.get("command")))
    check(
        enrollment.is_absolute() and command.is_absolute(),
        f"enroll paths not absolute: {enroll.obj}",
    )
    check(
        enrollment == w.dir / "enrollments" / "beta.json",
        f"enrollment not at enrollments/beta.json: {enrollment}",
    )
    check(command == w.dir / "bin" / "beta", f"wrapper not at bin/beta: {command}")
    emode = stat.S_IMODE(enrollment.stat().st_mode)
    check(emode == 0o600, f"enrollment mode {oct(emode)}, not 0600 (3.2)")
    held = json.loads(enrollment.read_text("utf-8"))
    check(set(held) == {"axs", "commons_id", "name", "key"}, f"enrollment members: {sorted(held)}")
    check(
        held["commons_id"] == init["commons"]["id"] and held["name"] == "beta",
        f"enrollment content: {held}",
    )
    check(HEX64.fullmatch(str(held["key"])) is not None, "enrollment key is not 64 lower-case hex")
    for folder in ("drafts", "outgoing", "incoming"):
        check((w.dir / "work" / "beta" / folder).is_dir(), f"work/beta/{folder} missing (3.2)")
    full, proc = x.start(["whoami"], program=[str(command)], bare_env={"PATH": "/usr/bin:/bin"})
    reply = x.finish(full, proc, None, 60)
    check(
        reply.exit == 0 and reply.obj is not None and reply.obj.get("participant") == "beta",
        f"wrapper: {reply.brief()}",
    )
    assert reply.obj is not None
    who = reply.obj
    for member in (
        "participant",
        "commons",
        "others",
        "worklist",
        "owed_by_me",
        "owed_to_me",
        "drafts",
        "folders",
        "axs",
        "version",
    ):
        check(member in who, f"whoami lacks {member}: {sorted(who)}")
    check(who["others"] == ["alpha"], f"whoami others: {who['others']}")
    check(who["version"] == version.obj.get("version"), "whoami version differs from axs version")
    check(
        who["folders"].get("outgoing") == str(w.outgoing("beta")),
        f"whoami outgoing folder: {who['folders']}",
    )
    before = w.head()
    env_reply = x.run(["whoami"], env_extra={"AXS_ENROLLMENT": w.enrollment["alpha"]})
    x.ledger.reads_checked += 1
    check(w.head() == before, "whoami by AXS_ENROLLMENT moved the journal head")
    check(
        env_reply.exit == 0 and (env_reply.obj or {}).get("participant") == "alpha",
        f"AXS_ENROLLMENT: {env_reply.brief()}",
    )
    return (
        f"version {version.obj.get('version')}; layout, modes 0700/0600, wrapper with a bare "
        "environment, AXS_ENROLLMENT"
    )


@row("A2", "usage: a wrong command line ends with exit status 64", "Appendix A; section 10")
def a2(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    cases = [
        (["whoami"], None, None),
        (["worklist"], None, None),
        (["enroll", "gamma"], None, None),
        (["submit", "--kind", "note", "--body", "x"], "alpha", None),
        (
            ["submit", "--to", "beta", "--kind", "note", "--body", "x", "--body-stdin"],
            "alpha",
            None,
        ),
        (["receive"], "alpha", None),
        (["no-such-command"], "alpha", None),
    ]
    seen = []
    for args, who, commons in cases:
        reply = w.run(args, who, commons)
        check(reply.exit == 64, f"expected exit 64: {reply.brief()}")
        seen.append(args[0])
    return f"{len(cases)} wrong command lines ended 64: {', '.join(seen)}"


@row(
    "A3",
    "operator commands: refusals of init, enroll, set-signal; arguments out of range",
    "6.2; 3.3; Appendix A",
)
def a3(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha"])
    w.refused("commons_exists", ["init", "--name", "again"], commons=w.dir)
    other = base / "full"
    other.mkdir()
    (other / "something").write_text("x")
    reply = x.run(["init", "--name", "full"], commons=other)
    check(
        reply.exit == 2 and reply.code == "commons_exists",
        f"init into a non-empty folder: {reply.brief()}",
    )
    bad = x.run(["init", "--name", "Bad_Name"], commons=base / "bad")
    check(
        bad.exit == 2 and bad.code == "invalid_argument",
        f"init with a name outside 3.3: {bad.brief()}",
    )
    for name in ("Upper", "9digit", "operator", "commons", "a" * 33, "has_underscore"):
        w.refused("invalid_argument", ["enroll", name], commons=w.dir)
    w.refused("name_taken", ["enroll", "alpha"], commons=w.dir)
    w.refused("unknown_participant", ["set-signal", "ghost", "--none"], commons=w.dir)
    w.refused("invalid_argument", ["set-signal", "alpha", "--signal-command", "[]"], commons=w.dir)
    w.refused(
        "invalid_argument",
        ["set-signal", "alpha", "--signal-command", '"not-an-array"'],
        commons=w.dir,
    )
    w.refused(
        "invalid_argument",
        ["set-signal", "alpha", "--signal-command", json.dumps(["x"] * 17)],
        commons=w.dir,
    )
    return (
        "commons_exists x2, invalid_argument for six names outside 3.3 and three signal "
        "commands, name_taken, unknown_participant"
    )


@row(
    "G1", "exact recipients", "11 G1; 4.1 recipients; 6.1 worklist, whoami, read; 3.4 not_enrolled"
)
def g1(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta", "gamma", "delta"])
    record = w.post("alpha", ["gamma", "beta"], body="to beta and gamma")
    rid = record["id"]
    check(record.get("label") == "alpha-1", f"first label of alpha is not alpha-1: {record}")
    read = w.reads(["read", rid], "delta")
    assert read.obj is not None
    stored = read.obj["record"]
    check(
        stored["recipients"] == ["beta", "gamma"],
        f"recipients not in ascending order: {stored['recipients']}",
    )
    for who, expected in (("beta", 1), ("gamma", 1), ("alpha", 0), ("delta", 0)):
        items = w.worklist(who)["items"]
        ids = [item["record"]["id"] for item in items]
        check(
            ids.count(rid) == expected,
            f"{who}'s worklist holds the record {ids.count(rid)} times, expected {expected}",
        )
    for who in ("beta", "gamma"):
        whoami = w.reads(["whoami"], who).obj or {}
        check(whoami.get("worklist") == 1, f"{who}'s whoami worklist is {whoami.get('worklist')}")
    receipt = w.receipt("alpha", rid)
    check(
        set(receipt["recipients"]) == {"beta", "gamma"},
        f"receipt recipients: {sorted(receipt['recipients'])}",
    )
    status = w.reads(["status"], commons=w.dir).obj or {}
    counts = {name: part.get("worklist") for name, part in status.get("participants", {}).items()}
    check(
        counts == {"alpha": 0, "beta": 1, "gamma": 1, "delta": 0},
        f"status worklist counts: {counts}",
    )
    mine = w.reads(["read", "--since", "0"], "delta").obj or {}
    check(
        all(item["record"]["id"] != rid for item in mine.get("items", [])),
        "read --since 0 shows delta a record not sent to it",
    )
    every = w.reads(["read", "--since", "0", "--all"], "delta").obj or {}
    check(
        any(item["record"]["id"] == rid for item in every.get("items", [])),
        "read --since 0 --all hides a record",
    )
    w.refused("unknown_recipient", w.submit("alpha", ["beta", "ghost"]), "alpha")
    w.refused("unknown_recipient", w.submit("alpha", ["ghost", "alpha"]), "alpha")
    w.refused("self_addressed", w.submit("alpha", ["alpha", "beta"]), "alpha")
    w.refused("invalid_record", w.submit("alpha", ["beta", "beta"]), "alpha")
    forged = base / "forged.json"
    held = json.loads(Path(w.enrollment["beta"]).read_text("utf-8"))
    held["key"] = "0" * 64
    forged.write_text(json.dumps(held))
    shutil.copy(forged, w.dir / "enrollments" / "forged-beta.json")
    before = w.head()
    reply = x.run(["worklist"], enrollment=str(w.dir / "enrollments" / "forged-beta.json"))
    check(reply.exit == 2 and reply.code == "not_enrolled", f"forged key: {reply.brief()}")
    (w.dir / "enrollments" / "broken.json").write_text("{not json")
    reply = x.run(["whoami"], enrollment=str(w.dir / "enrollments" / "broken.json"))
    check(
        reply.exit == 2 and reply.code == "not_enrolled", f"unreadable enrollment: {reply.brief()}"
    )
    check(w.head() == before, "a not_enrolled refusal moved the head")
    x.ledger.refusals_checked += 2
    audit = w.audit()
    check(audit.exit == 0, f"audit after G1: {audit.brief()}")
    return (
        "record in exactly beta's and gamma's worklists; read scoped; unknown_recipient before "
        "self_addressed; not_enrolled x2"
    )


@row(
    "G2",
    "immutable records: same id and bytes is a duplicate, other bytes id_conflict",
    "11 G2; 4.2; 6.1 submit",
)
def g2(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    rid = str(uuid.uuid4())
    first = w.post("alpha", ["beta"], body="the original", rid=rid)
    before = w.head()
    again = w.ok(w.submit("alpha", ["beta"], body="the original", rid=rid), "alpha").obj or {}
    check(again.get("duplicate") is True, f"same id and bytes not a duplicate: {again}")
    check(
        again.get("record") == first,
        f"duplicate reply differs from the original admission: {again.get('record')} vs {first}",
    )
    check(w.head() == before, "a duplicate submission appended an event")
    w.refused("id_conflict", w.submit("alpha", ["beta"], body="other bytes", rid=rid), "alpha")
    stored = (w.reads(["read", rid], "beta").obj or {})["record"]
    check(set(stored) == RECORD_MEMBERS, f"record members: {sorted(stored)}")
    check(
        stored["body"] == "the original" and stored["id"] == rid, f"stored record changed: {stored}"
    )
    check(
        fingerprint(stored) == first["fingerprint"],
        "fingerprint is not the SHA-256 of the canonical bytes (4.2)",
    )
    mixed = '\u00e9 \u65e5\u672c \U0001f600 \u2028 \x7f \x01 \t " \\ end'
    wide = w.post("alpha", ["beta"], stdin=mixed)
    wide_stored = (w.reads(["read", wide["id"]], "beta").obj or {})["record"]
    check(wide_stored["body"] == mixed, f"body changed on the way: {wide_stored['body']!r}")
    check(
        fingerprint(wide_stored) == wide["fingerprint"],
        "fingerprint of a non-ASCII, control-character body is not RFC 8785's (4.2)",
    )
    check(
        stored["exchange"] == rid and stored["causes"] == [] and stored["refs"] == [],
        f"opening record members: {stored}",
    )
    rid2 = str(uuid.uuid4())
    args = w.submit("alpha", ["beta"], body="raced", rid=rid2)
    replies = x.run_many(args, w.enrollment["alpha"], 2)
    dup = sorted(bool((r.obj or {}).get("duplicate")) for r in replies)
    check(
        all(r.exit == 0 for r in replies) and dup == [False, True],
        f"two racing submissions: {[r.brief() for r in replies]}",
    )
    positions = {(r.obj or {}).get("record", {}).get("position") for r in replies}
    check(len(positions) == 1, f"racing submissions report different admissions: {positions}")
    labels = [w.post("alpha", ["beta"], body=f"n{n}")["label"] for n in range(2)]
    check(labels == ["alpha-4", "alpha-5"], f"labels do not count alpha's admissions: {labels}")
    by_label = w.reads(["read", "alpha-1"], "beta").obj or {}
    check(by_label.get("record", {}).get("id") == rid, "a label does not name its record")
    w.refused("unknown_record", ["read", "alpha-99"], "beta")
    w.refused("unknown_record", ["read", str(uuid.uuid4())], "beta")
    audit = w.audit()
    check(audit.exit == 0, f"audit after G2: {audit.brief()}")
    return (
        "duplicate returns the original admission and appends nothing; id_conflict; fingerprint "
        "recomputed; a race of two gives one admission"
    )


@row(
    "G3",
    "durable before success: a blocked commit never reports admitted; killed submissions stay "
    "consistent",
    "11 G3; 3.2 storage_busy; 6.1 submit; 10",
    slow=True,
)
def g3(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    w.post("alpha", ["beta"], body="warm")
    locks = {
        "shared, so the commit waits": "BEGIN",
        "exclusive, so the reading waits": "BEGIN EXCLUSIVE",
    }
    for label, begin in locks.items():
        rid = str(uuid.uuid4())
        store = sqlite3.connect(str(w.dir / "commons.sqlite"), timeout=0, isolation_level=None)
        try:
            store.execute(begin)
            store.execute("SELECT count(*) FROM sqlite_master").fetchall()
            reply = x.run(
                w.submit("alpha", ["beta"], body=f"blocked, {label}", rid=rid),
                enrollment=w.enrollment["alpha"],
                timeout=60,
            )
        finally:
            store.execute("ROLLBACK")
            store.close()
        check(
            reply.exit == 3 and reply.code == "storage_busy",
            f"a lock held {label}: 3.2 says storage_busy, nothing committed: {reply.brief()}",
        )
        w.refused("unknown_record", ["receipt", rid], "alpha")
        drafts = (w.reads(["drafts"], "alpha").obj or {}).get("drafts", [])
        check([d.get("id") for d in drafts] == [rid], f"the draft did not survive: {drafts}")
        resubmitted = w.ok(["resubmit", rid], "alpha").obj or {}
        check(resubmitted.get("record", {}).get("id") == rid, f"resubmit: {resubmitted}")
    outcomes = kill_submissions(x, w)
    every = w.reads(["read", "--since", "0", "--all", "--limit", "64"], "beta").obj or {}
    ids = [item["record"]["id"] for item in every.get("items", [])]
    check(len(ids) == len(set(ids)), "a record id was admitted twice")
    print(f"     kills: {outcomes}")
    landed = sum(n for key, n in outcomes.items() if key.startswith("killed+"))
    if not landed:
        raise RowNotRunError(f"no kill landed in the store work in {KILL_TRIES} tries: {outcomes}")
    return (
        "storage_busy with exit 3 behind a shared and an exclusive lock, nothing committed, "
        f"draft kept and resubmitted once; kills: {outcomes}"
    )


@row(
    "G4",
    "safe resubmission: drafts survive, resubmit any number of times, one admission",
    "11 G4; 6.1 resubmit, drafts; 4.2; Appendix A drafts",
)
def g4(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    rid = str(uuid.uuid4())
    record = {
        "axs": 1,
        "id": rid,
        "author": "alpha",
        "recipients": ["beta"],
        "exchange": rid,
        "kind": "note",
        "body": "kept by hand",
        "causes": [],
        "refs": [],
    }
    w.drafts("alpha").joinpath(f"{rid}.json").write_bytes(canonical(record))
    listed = (w.reads(["drafts"], "alpha").obj or {}).get("drafts", [])
    check(
        listed
        == [{"id": rid, "kind": "note", "recipients": ["beta"], "bytes": len(canonical(record))}],
        f"drafts lists: {listed}",
    )
    replies = [w.ok(["resubmit", rid], "alpha").obj or {}]
    check(replies[0].get("duplicate") is False, f"first resubmission: {replies[0]}")
    check(
        replies[0]["record"]["fingerprint"] == fingerprint(record),
        "admitted fingerprint differs from the draft's bytes",
    )
    check(
        (w.reads(["drafts"], "alpha").obj or {}).get("drafts") == [],
        "draft listed after its admission is known (Appendix A)",
    )
    w.refused("unknown_draft", ["resubmit", rid], "alpha")
    for _ in range(3):
        w.drafts("alpha").joinpath(f"{rid}.json").write_bytes(canonical(record))
        replies.append(w.ok(["resubmit", rid], "alpha").obj or {})
    check(
        [r.get("duplicate") for r in replies] == [False, True, True, True],
        f"duplicates: {[r.get('duplicate') for r in replies]}",
    )
    check(
        len({json.dumps(r.get("record"), sort_keys=True) for r in replies}) == 1,
        "resubmissions report different admissions",
    )
    w.refused("unknown_draft", ["resubmit", str(uuid.uuid4())], "alpha")
    defects: dict[str, Callable[[dict[str, Any]], bytes]] = {
        "not canonical": lambda r: json.dumps(r, sort_keys=True).encode(),
        "duplicate member": lambda r: canonical(r)[:-1] + b',"axs":1}',
        "another author": lambda r: canonical({**r, "author": "beta", "recipients": ["alpha"]}),
        "another id": lambda r: canonical({**r, "id": str(uuid.uuid4())}),
        "a float": lambda r: canonical(r).replace(b'"axs":1', b'"axs":1.0'),
    }
    for label, make in defects.items():
        did = str(uuid.uuid4())
        bad = {**record, "id": did, "exchange": did}
        w.drafts("alpha").joinpath(f"{did}.json").write_bytes(make(bad))
        reply = w.refused("invalid_record", ["resubmit", did], "alpha")
        check(
            not w.drafts("alpha").joinpath(f"{did}.json").exists(),
            f"draft with {label} kept after its refusal ({reply.brief()})",
        )
    w.refused("unknown_recipient", w.submit("alpha", ["ghost"]), "alpha")
    check(
        (w.reads(["drafts"], "alpha").obj or {}).get("drafts") == [],
        "a refused submission left a draft (Appendix A)",
    )
    (w.outgoing("alpha") / "sized.bin").write_bytes(b"twelve bytes")
    stored = (w.ok(["artifact", "put", "sized.bin"], "alpha").obj or {})["artifact"]
    for size, expected in ((stored["size"] + 1, "unknown_artifact"), (stored["size"], None)):
        rid2 = str(uuid.uuid4())
        ref = {"sha256": stored["sha256"], "size": size}
        sized = {**record, "id": rid2, "exchange": rid2, "refs": [ref]}
        w.drafts("alpha").joinpath(f"{rid2}.json").write_bytes(canonical(sized))
        if expected is None:
            w.ok(["resubmit", rid2], "alpha")
        else:
            w.refused(expected, ["resubmit", rid2], "alpha")
        check(not w.drafts("alpha").joinpath(f"{rid2}.json").exists(), f"draft {rid2} kept")
    audit = w.audit()
    check(audit.exit == 0, f"audit after G4: {audit.brief()}")
    return (
        "hand-kept canonical draft admitted once over four resubmits; unknown_draft once its "
        "admission is known; five malformed drafts refused and removed; a ref whose stated size "
        "differs from the stored size refused unknown_artifact, the true size admitted"
    )


INTERRUPT = """
import os, re, sys
mode = sys.argv[1]
draft = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}[.]json")
done = []
def hook(event, eargs):
    if event == "os.remove" and not done and draft.fullmatch(str(eargs[0])):
        done.append(event)
        if mode == "after":
            os.unlink(eargs[0], dir_fd=eargs[1])
        raise KeyboardInterrupt
sys.addaudithook(hook)
from axs.cli import main
sys.exit(main(sys.argv[2:]))
"""
HINT = re.compile(
    r"axs (resubmit|read) ([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)


def records(w: World) -> int:
    count = (w.reads(["status"], commons=w.dir).obj or {}).get("records")
    check(is_int(count), f"status has no record count: {count}")
    assert isinstance(count, int)
    return count


@row(
    "U1",
    "an interruption at the kept draft's removal: following next once reaches the one record",
    "10 failure next; 6.1 submit, resubmit, drafts; 11 G3, G4",
)
def u1(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    seen = []
    for command, explicit in (("submit", False), ("submit", True), ("resubmit", True)):
        for mode in ("before", "after"):
            rid = str(uuid.uuid4())
            body = f"held {command} {mode}"
            args = w.submit("alpha", ["beta"], body=body, rid=rid if explicit else None)
            if command == "resubmit":
                record = {"axs": 1, "id": rid, "author": "alpha", "recipients": ["beta"]}
                record |= {"exchange": rid, "kind": "note", "body": body, "causes": [], "refs": []}
                w.drafts("alpha").joinpath(f"{rid}.json").write_bytes(canonical(record))
                args = ["resubmit", rid]
            start = records(w)
            program = [sys.executable, "-P", "-c", INTERRUPT, mode]
            full, proc = x.start(args, w.enrollment["alpha"], program=program)
            reply = x.finish(full, proc, None, 60)
            if reply.exit == 0:
                raise RowNotRunError(f"the kept draft's removal was not reached: {reply.brief()}")
            failure = (reply.obj or {}).get("failure") or {}
            check(
                reply.exit == 4 and failure.get("committed") == "unknown",
                f"{command} {mode} the draft's removal: exit 4, committed unknown: {reply.brief()}",
            )
            hint = HINT.fullmatch(str(failure.get("next")))
            check(hint is not None, f"next names no axs resubmit or axs read ID: {reply.brief()}")
            assert hint is not None
            action, named = hint.groups()
            check(not explicit or named == rid, f"next names {named}, the submission was {rid}")
            followed = w.run([action, named], "alpha")
            got = (followed.obj or {}).get("record") or {}
            check(
                followed.exit == 0 and got.get("id") == named,
                f"{command} {mode}: following `{hint.group(0)}` once did not reach the record: "
                f"{followed.brief()}",
            )
            if action == "resubmit":
                check(
                    (followed.obj or {}).get("duplicate") is True,
                    f"the record was admitted before the interruption: {followed.brief()}",
                )
            read = (w.reads(["read", named], "beta").obj or {}).get("record") or {}
            check(read.get("body") == body, f"the recipient reads {read}, not the body sent")
            check(records(w) == start + 1, f"{command} {mode}: not exactly one admission")
            seen.append(f"{command}{' --id' if explicit else ''} {mode}: {action}")
    return "exit 4 at the kept draft's removal, next followed once to one record; " + "; ".join(
        seen
    )


@row(
    "G5",
    "causes come first: admitted causes, one exchange, the exchange of the first cause",
    "11 G5; 4.1 exchange, causes; 6.1 submit",
)
def g5(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    one = w.post("alpha", ["beta"], "request", body="exchange one")
    two = w.post("beta", ["alpha"], "note", body="exchange two")
    follow = w.post("beta", ["alpha"], "note", body="further", causes=[one["label"]])
    stored = (w.reads(["read", follow["id"]], "alpha").obj or {})["record"]
    check(
        stored["exchange"] == one["id"] and stored["causes"] == [one["id"]],
        f"a cause given by label: {stored}",
    )
    w.refused("unknown_cause", w.submit("alpha", ["beta"], causes=[str(uuid.uuid4())]), "alpha")
    w.refused("unknown_cause", w.submit("alpha", ["beta"], causes=["beta-99"]), "alpha")
    w.refused(
        "exchange_mismatch", w.submit("alpha", ["beta"], causes=[one["id"], two["id"]]), "alpha"
    )
    w.refused("invalid_record", w.submit("alpha", ["beta"], causes=[one["id"], one["id"]]), "alpha")
    w.refused(
        "unknown_recipient", w.submit("alpha", ["ghost"], causes=[str(uuid.uuid4())]), "alpha"
    )
    deep = w.post("alpha", ["beta"], "note", body="deeper", causes=[follow["id"], one["id"]])
    check(
        (w.reads(["read", deep["id"]], "beta").obj or {})["record"]["exchange"] == one["id"],
        "two causes of one exchange",
    )
    exchange = w.reads(["read", "--exchange", deep["label"]], "beta").obj or {}
    check(
        [i["record"]["id"] for i in exchange.get("items", [])]
        == [one["id"], follow["id"], deep["id"]],
        f"read --exchange: {exchange}",
    )
    audit = w.audit()
    check(audit.exit == 0, f"audit after G5: {audit.brief()}")
    return (
        "exchange taken from the first cause; unknown_cause x2; exchange_mismatch; recipients "
        "checked before causes"
    )


@row(
    "G6",
    "answers answer: result and correction rules, open and answered, corrected_by",
    "11 G6; 4.3; 6.1 receipt, pending, worklist",
)
def g6(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta", "gamma"])
    req = w.post("alpha", ["beta", "gamma"], "request", body="please do")
    note = w.post("alpha", ["beta"], "note", body="fyi")
    other = w.post("alpha", ["gamma"], "question", body="only gamma")
    w.refused(
        "nothing_to_answer", w.submit("beta", ["alpha"], "result", causes=[note["id"]]), "beta"
    )
    w.refused(
        "nothing_to_answer", w.submit("beta", ["alpha"], "result", causes=[other["id"]]), "beta"
    )
    w.refused("nothing_to_answer", w.submit("beta", ["alpha"], "result"), "beta")
    w.refused(
        "nothing_to_correct", w.submit("beta", ["alpha"], "correction", causes=[req["id"]]), "beta"
    )
    w.refused("nothing_to_correct", w.submit("beta", ["alpha"], "correction"), "beta")
    owed = (w.reads(["pending"], "beta").obj or {}).get("owed_by_me", [])
    check([o["id"] for o in owed] == [req["id"]], f"beta owes: {owed}")
    waiting = (w.reads(["pending"], "alpha").obj or {}).get("owed_to_me", [])
    req_wait = [o for o in waiting if o["id"] == req["id"]]
    check(
        bool(req_wait) and sorted(req_wait[0]["waiting_on"]) == ["beta", "gamma"],
        f"alpha is owed: {waiting}",
    )
    answer = w.post("beta", ["alpha"], "result", body="done", causes=[req["id"]])
    receipt = w.receipt("alpha", req["id"])
    check(
        receipt.get("answer") == "open", f"answer after one of two results: {receipt.get('answer')}"
    )
    check(
        receipt["recipients"]["beta"]["answered_by"] == [answer["label"]],
        f"answered_by: {receipt['recipients']['beta']}",
    )
    w.post("gamma", ["alpha"], "result", body="done too", causes=[req["id"]])
    check(w.receipt("alpha", req["id"]).get("answer") == "answered", "answer after both results")
    check("answer" not in w.receipt("alpha", note["id"]), "a note's receipt carries an answer")
    check(
        w.ok(["await", req["id"], "--until", "answered", "--seconds", "0"], "alpha").exit == 0,
        "await answered on an answered request",
    )
    w.refused(
        "invalid_argument", ["await", note["id"], "--until", "answered", "--seconds", "0"], "alpha"
    )
    fix = w.post("alpha", ["beta"], "correction", body="I meant", causes=[note["id"]])
    items = w.worklist("beta")["items"]
    corrected = [i for i in items if i["record"]["id"] == note["id"]]
    check(
        bool(corrected) and corrected[0]["corrected_by"] == [fix["label"]],
        f"corrected_by in beta's worklist: {corrected}",
    )
    read = w.reads(["read", note["id"]], "beta").obj or {}
    check(
        read.get("corrected_by") == [fix["label"]],
        f"corrected_by in read: {read.get('corrected_by')}",
    )
    w.refused(
        "nothing_to_correct",
        w.submit("gamma", ["beta"], "correction", causes=[note["id"]]),
        "gamma",
    )
    audit = w.audit()
    check(audit.exit == 0, f"audit after G6: {audit.brief()}")
    released = release_cases(x, base) if "nothing_to_release" in REFUSALS else ""
    return (
        "nothing_to_answer x3, nothing_to_correct x3, open until every recipient answers, "
        f"pending both ways, corrected_by{released}"
    )


def release_cases(x: Axs, base: Path) -> str:
    """Section 4.3: a release frees named recipients of the
    author's request; the others still owe; a released one may answer anyway; a request whose
    every recipient was released reads released, not answered."""
    (base / "release").mkdir()
    w = World(x, base / "release", ["alpha", "beta", "gamma", "delta"])
    req = w.post("alpha", ["beta", "delta", "gamma"], "request", body="for three")
    note = w.post("alpha", ["beta"], "note", body="fyi")
    other = w.post("alpha", ["gamma"], "question", body="only gamma")
    for author, to, causes in (
        ("beta", ["gamma"], [req["id"]]),  # not the request's author
        ("alpha", ["beta"], [note["id"]]),  # a note is owed nothing
        ("alpha", ["beta"], []),  # nothing cited
        ("alpha", ["beta"], [other["id"]]),  # beta is not a recipient of it
    ):
        w.refused("nothing_to_release", w.submit(author, to, "release", causes=causes), author)
    rel = w.post("alpha", ["beta", "gamma"], "release", body="not yours", causes=[req["id"]])
    for who in ("beta", "gamma"):
        owed = (w.reads(["pending"], who).obj or {}).get("owed_by_me", [])
        check(req["id"] not in [o["id"] for o in owed], f"{who} still owes after release: {owed}")
    owed = (w.reads(["pending"], "delta").obj or {}).get("owed_by_me", [])
    check([o["id"] for o in owed] == [req["id"]], f"delta, not released, owes: {owed}")
    waiting = (w.reads(["pending"], "alpha").obj or {}).get("owed_to_me", [])
    on_req = [o.get("waiting_on") for o in waiting if o["id"] == req["id"]]
    check(on_req == [["delta"]], f"alpha waits on: {waiting}")
    whoami = w.reads(["whoami"], "beta").obj or {}
    check(whoami.get("owed_by_me") == 0, f"beta's whoami after release: {whoami}")
    receipt = w.receipt("alpha", req["id"])
    beta = receipt["recipients"]["beta"]
    check(
        beta.get("answer") == "released" and beta.get("released_by") == [rel["label"]],
        f"beta in the receipt: {beta}",
    )
    check(receipt.get("answer") == "open", f"record answer with delta open: {receipt}")
    w.refused(
        "nothing_to_answer", w.submit("beta", ["alpha"], "result", causes=[rel["id"]]), "beta"
    )
    w.post("beta", ["alpha"], "result", body="anyway", causes=[req["id"]])
    beta = w.receipt("alpha", req["id"])["recipients"]["beta"]
    check(beta.get("answer") == "answered", f"beta answered after its release: {beta}")
    w.post("delta", ["alpha"], "result", body="done", causes=[req["id"]])
    check(w.receipt("alpha", req["id"]).get("answer") == "answered", "answer after delta's result")
    only = w.post("alpha", ["gamma"], "request", body="for one")
    w.post("alpha", ["gamma"], "release", body="not yours either", causes=[only["id"]])
    receipt = w.receipt("alpha", only["id"])
    check(receipt.get("answer") == "released", f"every recipient released: {receipt}")
    awaited = w.ok(["await", only["id"], "--until", "answered", "--seconds", "0"], "alpha")
    check(awaited.exit == 0, f"await answered once every recipient was released: {awaited.brief()}")
    audit = w.audit()
    check(audit.exit == 0, f"audit after the releases: {audit.brief()}")
    return (
        "; release: nothing_to_release x4, released recipients owe nothing (pending, whoami), "
        "the third still owes, a released one answers anyway, released when all were"
    )


@row(
    "G7",
    "presentation needs admission; reception needs presentation, per recipient",
    "11 G7; 5; 6.1 worklist, receive, receipt, await, watch",
)
def g7(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta", "gamma"])
    rec = w.post("alpha", ["beta", "gamma"], body="present me")
    w.refused("not_presented", ["receive", rec["id"]], "beta")
    w.refused("not_a_recipient", ["receive", rec["id"]], "alpha")
    w.refused("unknown_record", ["receive", str(uuid.uuid4())], "beta")
    check(w.receipt("alpha", rec["id"])["state"] == "admitted", "state before any presentation")
    watch = w.ok(["watch", "--seconds", "0"], "beta").obj or {}
    check(
        watch.get("new") == 1 and watch.get("worklist") == 1, f"watch before presentation: {watch}"
    )
    before = w.head()
    items = w.worklist("beta")["items"]
    check([i["record"]["id"] for i in items] == [rec["id"]], f"beta's worklist: {items}")
    check(w.head()[0] == before[0] + 1, "a first presentation did not append exactly one event")
    receipt = w.receipt("alpha", rec["id"])
    check(
        receipt["recipients"]["beta"]["state"] == "presented"
        and receipt["recipients"]["gamma"]["state"] == "admitted",
        f"per-recipient states: {receipt['recipients']}",
    )
    check(
        receipt["state"] == "admitted",
        f"overall state is not the least advanced: {receipt['state']}",
    )
    w.reads(["worklist"], "beta")
    w.reads(["watch", "--seconds", "0"], "beta", exits=(1,))
    w.reads(["await", rec["id"], "--until", "presented", "--seconds", "0"], "alpha", exits=(1,))
    later = w.post("alpha", ["beta"], body="second")
    w.refused("not_presented", ["receive", rec["id"], later["id"]], "beta")
    check(
        w.receipt("alpha", rec["id"])["recipients"]["beta"]["state"] == "presented",
        "a refused receive accepted part of its records",
    )
    received = w.ok(["receive", rec["label"]], "beta").obj or {}
    check(
        received.get("received") == [{"id": rec["id"], "label": rec["label"], "duplicate": False}],
        f"receive reply: {received}",
    )
    again = w.reads(["receive", rec["id"]], "beta").obj or {}
    check(again.get("received", [{}])[0].get("duplicate") is True, f"receiving again: {again}")
    w.worklist("gamma")
    w.ok(["receive", rec["id"]], "gamma")
    final = w.receipt("alpha", rec["id"])
    check(final["state"] == "received", f"state after both receptions: {final['state']}")
    for who in ("beta", "gamma"):
        part = final["recipients"][who]
        check(
            part["presented"]["position"] < part["received"]["position"],
            f"{who}: received before presented {part}",
        )
        check(
            final["admitted"]["position"] < part["presented"]["position"],
            f"{who}: presented before admitted",
        )
    check(
        w.ok(["await", rec["id"], "--until", "received", "--seconds", "0"], "alpha").exit == 0,
        "await received",
    )
    rounds = 6
    for n in range(rounds):
        w.post("alpha", ["beta"], body=f"raced presentation {n}")
        before_race = w.head()[0]
        raced = x.run_many(["worklist"], w.enrollment["beta"], 6)
        check(all(r.exit == 0 for r in raced), f"concurrent worklists: {raced[0].brief()}")
        check(
            w.head()[0] == before_race + 1,
            f"six concurrent worklists appended {w.head()[0] - before_race} events for one "
            "first presentation, not 1",
        )
    audit = w.audit()
    check(audit.exit == 0, f"audit after G7: {audit.brief()}")
    return (
        "not_presented, not_a_recipient, unknown_record; one event per first presentation, also "
        f"for six concurrent worklists in {rounds} rounds; all-or-none receive; positions ordered"
    )


@row(
    "G7b",
    "receipts are true: positions and states are those the journal gave",
    "5; 6.1 receipt (observed_position)",
)
def g7b(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta", "gamma"])
    record = w.post("alpha", ["beta", "gamma"], "request", body="track me")
    admitted = record["position"]
    check(w.head()[0] == admitted, f"submit's position {admitted} is not the head {w.head()}")
    first = w.receipt("alpha", record["id"])
    check(first["admitted"]["position"] == admitted, f"admitted position: {first['admitted']}")
    check(first["observed_position"] == w.head()[0], "observed_position is not the head")
    w.worklist("beta")
    presented_beta = w.head()[0]
    w.post("alpha", ["gamma"], body="moves the head")
    w.worklist("gamma")
    presented_gamma = w.head()[0]
    w.ok(["receive", record["id"]], "beta")
    received_beta = w.head()[0]
    mid = w.receipt("alpha", record["id"])
    beta, gamma = mid["recipients"]["beta"], mid["recipients"]["gamma"]
    check(beta["presented"]["position"] == presented_beta, f"beta presented: {beta}")
    check(gamma["presented"]["position"] == presented_gamma, f"gamma presented: {gamma}")
    check(beta["received"]["position"] == received_beta, f"beta received: {beta}")
    check(gamma["received"] is None, f"gamma received without a receive: {gamma}")
    check(
        (beta["state"], gamma["state"], mid["state"]) == ("received", "presented", "presented"),
        f"states at {mid['observed_position']}: {beta['state']}, {gamma['state']}, {mid['state']}",
    )
    check(mid["observed_position"] == received_beta, "observed_position is not the head")
    check(
        first["admitted"]["at_ms"] <= beta["presented"]["at_ms"] <= beta["received"]["at_ms"],
        f"times out of order: {first['admitted']}, {beta}",
    )
    answer = w.post("beta", ["alpha"], "result", body="done", causes=[record["id"]])
    last = w.receipt("alpha", record["id"])
    check(
        last["recipients"]["beta"]["answered_by"] == [answer["label"]]
        and last["recipients"]["gamma"]["answered_by"] == []
        and last["answer"] == "open",
        f"answers at {last['observed_position']}: {last['recipients']}, {last.get('answer')}",
    )
    check(last["observed_position"] == answer["position"], "observed_position after the result")
    as_recipient = w.receipt("gamma", record["id"])
    check(
        as_recipient.get("observed_position") == answer["position"],
        f"the recipient's observed_position is not the head: {as_recipient}",
    )
    as_recipient.pop("observed_position", None)
    last.pop("observed_position", None)
    check(as_recipient == last, "a recipient's receipt differs from the author's")
    return (
        f"admitted {admitted}, presented {presented_beta}/{presented_gamma}, received "
        f"{received_beta}: each receipt position is the head the judge saw after that step"
    )


@row("G9", "reading appends nothing", "11 G9; 9 'Reading appends nothing'; 6.1 artifact get")
def g9(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    rec = w.post("alpha", ["beta"], "question", body="read me")
    (w.outgoing("alpha") / "blob.bin").write_bytes(b"artifact bytes")
    art = (w.ok(["artifact", "put", "blob.bin"], "alpha").obj or {})["artifact"]
    w.worklist("beta")
    w.ok(["receive", rec["id"]], "beta")
    reads = [
        (["whoami"], "beta", (0,)),
        (["drafts"], "beta", (0,)),
        (["receipt", rec["id"]], "alpha", (0,)),
        (["await", rec["id"], "--until", "received", "--seconds", "0"], "alpha", (0,)),
        (["await", rec["id"], "--until", "answered", "--seconds", "0"], "alpha", (1,)),
        (["watch", "--seconds", "0"], "beta", (1,)),
        (["read", rec["id"]], "beta", (0,)),
        (["read", "--since", "0", "--all"], "beta", (0,)),
        (["read", "--exchange", rec["id"]], "beta", (0,)),
        (["pending"], "beta", (0,)),
        (["artifact", "get", art["sha256"]], "beta", (0,)),
        (["worklist"], "beta", (0,)),
        (["receive", rec["id"]], "beta", (0,)),
        (["artifact", "put", "blob.bin"], "alpha", (0,)),
        (["status"], "beta", (0,)),
        (["audit"], "beta", (0,)),
    ]
    for args, who, exits in reads:
        w.reads(args, who, exits=exits)
    w.reads(["status"], commons=w.dir)
    w.reads(["audit"], commons=w.dir)
    fetched = w.dir / "work" / "beta" / "incoming" / art["sha256"]
    check(
        fetched.read_bytes() == b"artifact bytes",
        "artifact get did not place the bytes in incoming",
    )
    dup = (w.ok(["artifact", "put", "blob.bin"], "alpha").obj or {}).get("duplicate")
    check(dup is True, "storing the same bytes again is not a duplicate")
    return f"{len(reads) + 2} reads and changes-nothing commands left the head where it was"


@row(
    "G10",
    "one journal: the audit passes on real work and fails on each damaged derived table",
    "11 G10; 9; 6.2 audit; the chain recomputation is bound to this implementation's journal "
    "table (columns position, at_ms, type, payload, previous, hash)",
)
def g10(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta", "gamma"])
    recorder = base / "recorder.txt"
    w.ok(
        ["set-signal", "beta", "--signal-command", json.dumps(recording_command(recorder))],
        commons=w.dir,
    )
    (w.outgoing("alpha") / "doc.txt").write_bytes(b"a document")
    art = (w.ok(["artifact", "put", "doc.txt"], "alpha").obj or {})["artifact"]
    # Section 8: an admission signals a recipient with a signal command, and a
    # manual signal within the minute after is signal_too_soon. Signalling first keeps the
    # journal's signal events on either text; the admission then finds a cue outstanding.
    w.ok(["signal", "beta"], "alpha")
    req = w.post("alpha", ["beta", "gamma"], "request", body="with a ref", refs=[art["sha256"]])
    w.worklist("beta")
    w.ok(["receive", req["id"]], "beta")
    w.post("beta", ["alpha"], "result", body="answered", causes=[req["id"]])
    clean = w.audit(artifacts=True)
    check(
        clean.exit == 0 and (clean.obj or {}).get("audit") == "pass",
        f"audit on clean work: {clean.brief()}",
    )
    assert clean.obj is not None
    head = w.head()
    check(
        clean.obj.get("position") == head[0] and clean.obj.get("hash") == head[1],
        f"audit head {clean.obj} differs from status {head}",
    )
    chained = journal_chain(w.dir / "commons.sqlite")
    check(
        chained == head,
        f"section 9: the hashes recomputed from the stored events end at {chained}, status says "
        f"{head}",
    )
    caught: list[str] = []
    missed: list[str] = []
    side: list[str] = []
    untouched = audit_damages(x, w, base, caught, missed, side)
    tampered = base / "tampered"
    shutil.copytree(w.dir, tampered, symlinks=True)
    target = tampered / "artifacts" / art["sha256"]
    target.chmod(0o600)
    target.write_bytes(b"A document")
    reply = x.run(["audit", "--artifacts"], commons=tampered)
    if reply.exit == 3 and reply.code == "audit_failed":
        caught.append("artifact file re-hashed")
    else:
        missed.append(f"artifact file changed: {reply.brief()}")
    check(not untouched, f"no damage could be applied to the tables {untouched}")
    check(len(caught) >= 4, f"too few damages applied ({len(caught)} caught); tables not found?")
    check(not missed, f"damage the audit did not see: {missed}")
    return (
        f"hash chain recomputed per section 9; audit pass with artifacts; {len(caught)} damages "
        f"caught; beside the journal (not required): {side or 'none'}"
    )


def audit_damages(
    x: Axs, w: World, base: Path, caught: list[str], missed: list[str], side: list[str]
) -> list[str]:
    """Audit one copy per damage; return the journal tables no damage could be applied to."""
    copy_n = 0
    applied: dict[str, int] = {}
    for table, damage, label in damages(w.dir / "commons.sqlite"):
        copy_n += 1
        damaged = base / f"damaged-{copy_n}"
        shutil.copytree(w.dir, damaged, symlinks=True)
        applied.setdefault(table, 0)
        if not damage(damaged / "commons.sqlite"):
            make_writable(damaged)
            shutil.rmtree(damaged)
            continue
        applied[table] += 1
        reply = x.run(["audit", "--artifacts"], commons=damaged)
        if reply.exit == 3 and reply.code == "audit_failed":
            caught.append(label)
        elif SIDE_TABLE.search(table):
            side.append(label)
        else:
            missed.append(f"{label}: {reply.brief()}")
        make_writable(damaged)
        shutil.rmtree(damaged)
    return sorted(t for t, n in applied.items() if n == 0 and not SIDE_TABLE.search(t))


# Kept beside the journal (section 9), so the audit does not rebuild them: refusals and the latest
# reads, the session markers and @all's skips.
SIDE_TABLE = re.compile(r"refus|last_read|read_at|activity|seen|marker|skip", re.IGNORECASE)


IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def sql_with(template: str, **names: str) -> str:
    """Fill identifiers into SQL; each must be a plain identifier, and is double-quoted."""
    for name in names.values():
        if IDENTIFIER.fullmatch(name) is None:
            raise RowFailedError(
                f"the store holds an identifier the judge will not quote: {name!r}"
            )
    return template.format(**{key: f'"{name}"' for key, name in names.items()})


def damages(path: Path) -> list[tuple[str, Callable[[Path], bool], str]]:
    """For every table with rows: delete its newest row; change its newest row's last column."""
    con = sqlite3.connect(str(path))
    try:
        tables = [
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name"
            )
        ]
        out: list[tuple[str, Callable[[Path], bool], str]] = []
        for table in tables:
            if con.execute(sql_with("SELECT count(*) FROM {t}", t=table)).fetchone()[0] == 0:
                continue
            columns = [r[1] for r in con.execute(sql_with("PRAGMA table_info({t})", t=table))]
            out.append(
                (
                    table,
                    functools.partial(damage_delete, table=table, column=columns[0]),
                    f"{table}: newest row deleted",
                )
            )
            if columns:
                column = columns[-1]
                out.append(
                    (
                        table,
                        functools.partial(damage_change, table=table, column=column),
                        f"{table}.{column}: newest value changed",
                    )
                )
        for table in tables:
            names = {r[1] for r in con.execute(sql_with("PRAGMA table_info({t})", t=table))}
            if names >= EVENT_MEMBERS:
                out.append(
                    (
                        table,
                        functools.partial(damage_forged_link, table=table),
                        f"{table}: newest event names another predecessor, its hash recomputed",
                    )
                )
            for column in sorted(names):
                out.append(
                    (
                        table,
                        functools.partial(damage_body, table=table, column=column),
                        f"{table}.{column}: a stored body changed, still canonical",
                    )
                )
        return out
    finally:
        con.close()


KILL_TRIES = 48


def kill_submissions(x: Axs, w: World) -> dict[str, int]:
    """Kill submissions at staggered moments; only a child that ended by the kill is a kill."""
    outcomes: dict[str, int] = {}
    first = [0.0, 0.03, 0.06, 0.09, 0.12, 0.15, 0.2, 0.25, 0.3, 0.4, 0.55, 0.8]
    for n, delay in enumerate(first + [0.04 + 0.02 * k for k in range(KILL_TRIES - len(first))]):
        if n >= len(first) and any(key.startswith("killed+") for key in outcomes):
            break
        kid = str(uuid.uuid4())
        full, proc = x.start(
            w.submit("alpha", ["beta"], body=f"killed {n}", rid=kid),
            enrollment=w.enrollment["alpha"],
        )
        time.sleep(delay)
        kill_group(proc)
        out_b, err_b = proc.communicate()
        killed = proc.returncode == -signal.SIGKILL
        finished = proc.returncode == 0
        if not killed:
            x.frame(full, proc.returncode, out_b, err_b)
        admitted = w.reads(["receipt", kid], "alpha", exits=(0, 2)).exit == 0
        kept = kid in [
            d.get("id") for d in (w.reads(["drafts"], "alpha").obj or {}).get("drafts", [])
        ]
        check(
            not (finished and not admitted), f"submit {kid} ended 0 but the record is not admitted"
        )
        check(
            not (proc.returncode == 3 and admitted),
            f"submit {kid} ended 3, nothing committed, but the record is admitted",
        )
        key = (
            ("killed" if killed else "finished" if finished else f"ended {proc.returncode}")
            + ("+admitted" if admitted else "")
            + ("+draft" if kept else "")
        )
        outcomes[key] = outcomes.get(key, 0) + 1
        if kept:
            again = w.ok(["resubmit", kid], "alpha").obj or {}
            check(
                again.get("duplicate") is admitted,
                f"resubmit of {kid}: duplicate {again.get('duplicate')}, admitted before "
                f"{admitted}",
            )
            w.reads(["receipt", kid], "alpha")
        check(
            kid
            not in [
                d.get("id") for d in (w.reads(["drafts"], "alpha").obj or {}).get("drafts", [])
            ],
            f"draft {kid} still listed after its admission is known",
        )
        audit = w.audit()
        check(audit.exit == 0, f"audit after killing submit at {delay}s: {audit.brief()}")
    return outcomes


EVENT_MEMBERS = {"position", "at_ms", "type", "payload", "previous", "hash"}


def journal_chain(path: Path) -> tuple[int, str]:
    """Recompute each event's hash as section 9 states and return the head; a mismatch fails."""
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        journals = [
            t
            for t in tables
            if {r[1] for r in con.execute(sql_with("PRAGMA table_info({t})", t=t))} >= EVENT_MEMBERS
        ]
        check(
            len(journals) == 1,
            "layout not recognised: the chain recomputation is bound to this implementation's "
            f"journal table, one table with columns {sorted(EVENT_MEMBERS)}; found {journals}",
        )
        rows = con.execute(
            sql_with(
                "SELECT position, at_ms, type, payload, previous, hash FROM {t} ORDER BY position",
                t=journals[0],
            )
        ).fetchall()
    finally:
        con.close()
    previous = "0" * 64
    for n, (position, at_ms, kind, payload, stored_previous, stored_hash) in enumerate(rows, 1):
        check(position == n, f"chain broken: positions are not 1, 2, 3, ...: {position} at {n}")
        check(stored_previous == previous, f"chain broken: event {position} names another previous")
        member = {
            "position": position,
            "at_ms": at_ms,
            "type": kind,
            "payload": json.loads(payload),
            "previous": previous,
        }
        previous = hashlib.sha256(canonical(member)).hexdigest()
        check(stored_hash == previous, f"chain broken: event {position}'s hash is not section 9's")
    return len(rows), previous


def damage_forged_link(path: Path, table: str) -> bool:
    """Give the newest event another predecessor and the hash section 9 computes for it."""
    con = open_for_damage(path)
    try:
        newest = con.execute(
            sql_with(
                "SELECT position, at_ms, type, payload FROM {t} ORDER BY position DESC LIMIT 1",
                t=table,
            )
        ).fetchone()
        if newest is None:
            return False
        position, at_ms, kind, payload = newest
        forged = hashlib.sha256(b"a predecessor that never was").hexdigest()
        digest = hashlib.sha256(
            canonical(
                {
                    "position": position,
                    "at_ms": at_ms,
                    "type": kind,
                    "payload": json.loads(payload),
                    "previous": forged,
                }
            )
        ).hexdigest()
        cur = con.execute(
            sql_with("UPDATE {t} SET previous = ?, hash = ? WHERE position = ?", t=table),
            (forged, digest, position),
        )
        return cur.rowcount == 1
    except (sqlite3.Error, ValueError):
        return False
    finally:
        con.close()


def damage_body(path: Path, table: str, column: str) -> bool:
    """Change the body of the newest stored record in COLUMN, keeping its bytes canonical."""
    con = open_for_damage(path)
    try:
        found = newest_row(con, table, column)
        if found is None or not isinstance(found[1][0], (bytes, str)):
            return False
        where, (value, *key) = found
        raw = value if isinstance(value, bytes) else value.encode("utf-8")
        try:
            record = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
        if not isinstance(record, dict) or not {"axs", "id", "body"} <= set(record):
            return False
        changed = canonical({**record, "body": str(record["body"]) + "!"})
        stored: bytes | str = changed if isinstance(value, bytes) else changed.decode("utf-8")
        cur = con.execute(
            sql_with("UPDATE {t} SET {c} = ? WHERE ", t=table, c=column) + where, (stored, *key)
        )
        return cur.rowcount == 1
    except sqlite3.Error:
        return False
    finally:
        con.close()


def newest_row(con: sqlite3.Connection, table: str, column: str) -> tuple[str, list[Any]] | None:
    """The newest row's COLUMN and key, and a WHERE naming it: rowid, else the primary key."""
    info = con.execute(sql_with("PRAGMA table_info({t})", t=table)).fetchall()
    try:
        found = con.execute(
            sql_with("SELECT {c}, rowid FROM {t} ORDER BY rowid DESC LIMIT 1", t=table, c=column)
        ).fetchone()
    except sqlite3.OperationalError:
        keys = [(r[0], r[1]) for r in sorted(info, key=lambda r: r[5]) if r[5] > 0]
        if not keys:
            return None
        row_ = con.execute(
            sql_with(
                "SELECT {c}, * FROM {t} ORDER BY {k} DESC LIMIT 1", t=table, c=column, k=keys[0][1]
            )
        ).fetchone()
        if row_ is None:
            return None
        where = " AND ".join(sql_with("{k} IS ?", k=name) for _cid, name in keys)
        return where, [row_[0], *(row_[1 + cid] for cid, _name in keys)]
    return None if found is None else ("rowid IS ?", list(found))


def open_for_damage(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), isolation_level=None)
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
        con.execute(sql_with("DROP TRIGGER {t}", t=name))
    return con


def damage_delete(path: Path, table: str, column: str) -> bool:
    con = open_for_damage(path)
    try:
        found = newest_row(con, table, column)
        if found is None:
            return False
        where, values = found
        cur = con.execute(sql_with("DELETE FROM {t} WHERE ", t=table) + where, values[1:])
        return cur.rowcount == 1
    except sqlite3.Error:
        return False
    finally:
        con.close()


def damage_change(path: Path, table: str, column: str) -> bool:
    con = open_for_damage(path)
    try:
        found = newest_row(con, table, column)
        if found is None:
            return False
        where, (value, *key) = found
        if isinstance(value, int):
            changed: Any = value + 1
        elif isinstance(value, str):
            changed = value[:-1] + ("0" if value[-1:] != "0" else "1") if value else "x"
        elif isinstance(value, bytes):
            changed = value[:-1] + bytes([(value[-1] ^ 1) if value else 1]) if value else b"x"
        elif value is None:
            changed = 1
        else:
            changed = value * 2 if value else 1.5
        cur = con.execute(
            sql_with("UPDATE {t} SET {c} = ? WHERE ", t=table, c=column) + where, (changed, *key)
        )
        return cur.rowcount == 1
    except sqlite3.Error:
        return False
    finally:
        con.close()


def make_writable(folder: Path) -> None:
    for dirpath, _dirnames, filenames in os.walk(folder):
        os.chmod(dirpath, 0o700)
        for name in filenames:
            p = os.path.join(dirpath, name)
            if not os.path.islink(p):
                os.chmod(p, 0o600)


@row(
    "G11",
    "bounded: body, recipients, causes, refs, capacity, artifact size, ranges",
    "11 G11; 12; 4.1; 3.3 file names; Appendix A ranges",
)
def g11(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    w.post("alpha", ["beta"], stdin="x" * BODY_BYTES)
    w.post("alpha", ["beta"], stdin="é" * (BODY_BYTES // 2))
    w.post("alpha", ["beta"], stdin="\x01 control kept")
    over = "x" * (BODY_BYTES + 1)
    w.refused("invalid_record", w.submit("alpha", ["beta"], stdin=over), "alpha", stdin=over)
    over = "é" * (BODY_BYTES // 2) + "x"
    w.refused("invalid_record", w.submit("alpha", ["beta"], stdin=over), "alpha", stdin=over)
    w.refused(
        "invalid_record",
        w.submit("alpha", ["beta"], stdin=" \t\n\r\x0b\x0c "),
        "alpha",
        stdin=" \t\n\r\x0b\x0c ",
    )
    w.refused(
        "invalid_record", w.submit("alpha", ["beta"], stdin="a\x00b"), "alpha", stdin="a\x00b"
    )
    w.refused("invalid_record", w.submit("alpha", [f"p{n:02d}" for n in range(17)]), "alpha")
    w.refused(
        "invalid_record",
        w.submit("alpha", ["beta"], causes=[str(uuid.uuid4()) for _ in range(17)]),
        "alpha",
    )
    w.refused(
        "invalid_record",
        w.submit(
            "alpha", ["beta"], refs=[hashlib.sha256(bytes([n])).hexdigest() for n in range(9)]
        ),
        "alpha",
    )
    w.refused("invalid_record", w.submit("alpha", ["beta"], "verdict"), "alpha")
    w.refused("invalid_record", w.submit("alpha", ["beta"], rid="NOT-A-UUID"), "alpha")
    w.refused(
        "unknown_artifact",
        w.submit("alpha", ["beta"], refs=[hashlib.sha256(b"never stored").hexdigest()]),
        "alpha",
    )
    for args in (
        ["worklist", "--limit", "0"],
        ["worklist", "--limit", "65"],
        ["watch", "--seconds", "601"],
        ["read", "--since", "0", "--limit", "65"],
    ):
        w.refused("invalid_argument", args, "beta")
    w.refused(
        "invalid_argument",
        ["await", "alpha-1", "--until", "presented", "--seconds", "601"],
        "alpha",
    )
    out = w.outgoing("alpha")
    (out / "folder").mkdir()
    (out / "link").symlink_to(out / "real.txt")
    (out / "real.txt").write_text("real")
    for name in ("../escape", ".hidden", "a/b", "x" * 129):
        w.refused("invalid_argument", ["artifact", "put", name], "alpha")
        w.refused(
            "invalid_argument",
            ["submit", "--to", "beta", "--kind", "note", "--body-file", name],
            "alpha",
        )
    for name in ("absent.txt", "folder", "link"):
        w.refused("unknown_file", ["artifact", "put", name], "alpha")
        w.refused(
            "unknown_file",
            ["submit", "--to", "beta", "--kind", "note", "--body-file", name],
            "alpha",
        )
    filed = (
        w.ok(["submit", "--to", "beta", "--kind", "note", "--body-file", "real.txt"], "alpha").obj
        or {}
    )
    check(
        (w.reads(["read", filed["record"]["id"]], "beta").obj or {})["record"]["body"] == "real",
        "body-file body",
    )
    (out / "max.bin").write_bytes(b"\0" * 8388608)
    (out / "over.bin").write_bytes(b"\0" * 8388609)
    stored = (w.ok(["artifact", "put", "max.bin"], "alpha").obj or {})["artifact"]
    check(stored["size"] == 8388608, f"stored size: {stored}")
    w.refused("artifact_too_large", ["artifact", "put", "over.bin"], "alpha")
    (base / "capacity").mkdir()
    c = World(x, base / "capacity", ["alpha", "beta"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        replies = list(
            pool.map(
                lambda n: x.run(
                    c.submit("alpha", ["beta"], body=f"fill {n}"), enrollment=c.enrollment["alpha"]
                ),
                range(256),
            )
        )
    bad = [r.brief() for r in replies if r.exit != 0]
    admitted = sorted(replies, key=lambda r: (r.obj or {}).get("record", {}).get("position", 0))
    oldest = [(r.obj or {}).get("record", {}).get("id") for r in admitted[:64]]
    check(not bad, f"filling to 256: {bad[:3]}")
    c.refused("capacity_exhausted", c.submit("alpha", ["beta"], body="one too many"), "alpha")
    listing = c.worklist("beta", 64)
    check(
        len(listing["items"]) == 64 and listing["remaining"] == 192,
        f"worklist --limit 64: {len(listing['items'])} items, remaining {listing['remaining']}",
    )
    check(
        [item["record"]["id"] for item in listing["items"]] == oldest,
        "worklist --limit 64 is not the 64 oldest records in admission order (6.1 worklist)",
    )
    c.ok(["receive", listing["items"][0]["record"]["id"]], "beta")
    c.post("alpha", ["beta"], body="room again")
    pages, raw = (check_in(x, base / name) for name in ("pages", "raw"))
    return (
        f"body {BODY_BYTES:,} bytes (one and two-byte), 17 recipients/causes, 9 refs, kinds, "
        f"file names, 8 MiB, 256 unreceived; {pages}; {raw}"
    )


# AXS-1 sections 4.1 and 12: a body holds 1 to 65,536 bytes of UTF-8; a worklist
# or read reply stops before the record that would take its bodies past 262,144 bytes, counted in
# UTF-8 and not in their JSON encoding, and always holds at least one record.
BODY_BYTES = 65_536
PAGE_BYTES = 262_144


def page_sizes(reply: dict[str, Any]) -> list[int]:
    return [len(i["record"]["body"].encode("utf-8")) for i in reply.get("items", [])]


def check_in(x: Axs, folder: Path) -> str:
    """Run one body check in a fresh commons of its own: pages or raw bodies."""
    folder.mkdir()
    w = World(x, folder, ["alpha", "beta"])
    return paged_bodies(w) if folder.name == "pages" else raw_bodies(w)


def raw_bodies(w: World) -> str:
    """`axs read RECORD --body` (6.1): the body's bytes alone, nothing
    added; a refusal stays JSON; --body with --exchange or --since is exit 64."""
    bodies = ("ends in a newline\n", "\x01" * BODY_BYTES, "é" * (BODY_BYTES // 2), "{}")
    for body in bodies:
        record = w.post("alpha", ["beta"], stdin=body)
        for who, name in (("beta", record["id"]), ("alpha", record["label"])):
            reply = w.reads(["read", name, "--body"], who)
            check(
                reply.obj is None and reply.out == body,
                f"read {name} --body by {who}: {len(reply.out)} characters, not the body's "
                f"{len(body)} exactly",
            )
    w.refused("unknown_record", ["read", str(uuid.uuid4()), "--body"], "beta")
    for extra in (["--since", "0"], ["--exchange", record["id"]]):
        reply = w.run(["read", record["id"], "--body", *extra], "beta")
        check(reply.exit == 64, f"read --body {extra[0]}: expected exit 64: {reply.brief()}")
    return f"read --body gave {len(bodies)} bodies exactly, to recipient and author"


def paged_bodies(w: World) -> str:
    """Five full bodies page as four and one; four bodies of U+0001, whose JSON escapes are six
    times their UTF-8, still come back as one page of four."""
    full = PAGE_BYTES // BODY_BYTES
    for n in range(full + 1):
        w.post("alpha", ["beta"], body=str(n % 10) * BODY_BYTES)
    first = w.worklist("beta")
    sizes = page_sizes(first)
    check(
        sizes == [BODY_BYTES] * full and first.get("remaining") == 1,
        f"worklist of {full + 1} full bodies: sizes {sizes}, remaining {first.get('remaining')}",
    )
    listed = w.reads(["read", "--since", "0"], "beta").obj or {}
    check(
        page_sizes(listed) == [BODY_BYTES] * full and listed.get("more") is True,
        f"read of {full + 1} full bodies: sizes {page_sizes(listed)}, more {listed.get('more')}",
    )
    w.ok(["receive", *[i["record"]["id"] for i in first["items"]]], "beta")
    check(page_sizes(w.worklist("beta")) == [BODY_BYTES], "the fifth full body on its own page")
    w.ok(["receive", w.worklist("beta")["items"][0]["record"]["id"]], "beta")
    for _ in range(full):
        w.post("alpha", ["beta"], stdin="\x01" * BODY_BYTES)
    escaped = w.worklist("beta")
    check(
        page_sizes(escaped) == [BODY_BYTES] * full
        and all(i["record"]["body"] == "\x01" * BODY_BYTES for i in escaped["items"]),
        f"four U+0001 bodies: sizes {page_sizes(escaped)}",
    )
    return (
        f"pages of {PAGE_BYTES:,} body bytes: {full}+1 full bodies, {full} U+0001 bodies in one "
        "page"
    )


def head_recording_command(target: Path, src: Path, commons: Path) -> list[str]:
    """A signal command that records the journal head it sees and the text it was given."""
    code = (
        "import json, subprocess, sys; out, src, commons, text = sys.argv[1:5]; "
        "reply = subprocess.run([sys.executable, '-P', '-m', 'axs', 'status', "
        "'--commons', commons], "
        "capture_output=True, env={'PYTHONPATH': src}, check=False); "
        "head = json.loads(reply.stdout)['journal']['position']; "
        "open(out, 'a', encoding='utf-8').write(f'{head} {text}\\n')"
    )
    return [sys.executable, "-I", "-c", code, str(target), str(src), str(commons)]


def recording_command(target: Path) -> list[str]:
    code = "import sys; open(sys.argv[1], 'a', encoding='utf-8').write(sys.argv[-1] + '\\n')"
    return [sys.executable, "-I", "-c", code, str(target)]


@row(
    "G12",
    "a signal is only a signal: fixed text, journalled before and after, changes no record",
    "11 G12; 8; 6.2 set-signal",
)
def g12(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta", "gamma", "delta"])
    recorder = base / "recorded.txt"
    rec = w.post("alpha", ["beta"], body="waiting")
    w.refused("signal_unsupported", ["signal", "beta"], "alpha")
    w.refused("unknown_participant", ["signal", "ghost"], "alpha")
    before = w.head()
    w.reads(["set-signal", "gamma", "--none"], commons=w.dir)
    set_reply = (
        w.ok(
            [
                "set-signal",
                "beta",
                "--signal-command",
                json.dumps(head_recording_command(recorder, x.src, w.dir)),
            ],
            commons=w.dir,
        ).obj
        or {}
    )
    check(
        set_reply.get("participant") == "beta" and set_reply.get("signals") is True,
        f"set-signal reply: {set_reply}",
    )
    check(w.head()[0] == before[0] + 1, "set-signal did not append exactly one event")
    receipt_before = w.receipt("alpha", rec["id"])
    head_before = w.head()
    sig = (w.ok(["signal", "beta"], "alpha").obj or {}).get("signal", {})
    check(
        sig.get("to") == "beta"
        and sig.get("outcome") == "queued"
        and re.fullmatch(r"[0-9a-f]{16}", str(sig.get("nonce", ""))) is not None,
        f"signal reply: {sig}",
    )
    lines = recorder.read_text("utf-8").splitlines()
    intent = head_before[0] + 1
    check(
        lines == [f"{intent} AXS: worklist {sig['nonce']}"],
        f"the command saw {lines}; expected the intent journalled at {intent} before it ran",
    )
    check(
        w.head()[0] == head_before[0] + 2,
        f"a signal appended {w.head()[0] - head_before[0]} events, not 2 (intent and outcome)",
    )
    receipt_after = w.receipt("alpha", rec["id"])
    receipt_before.pop("observed_position", None)
    receipt_after.pop("observed_position", None)
    check(receipt_before == receipt_after, "a signal changed a record's receipt")
    w.refused("signal_too_soon", ["signal", "beta"], "alpha")
    w.ok(
        [
            "set-signal",
            "gamma",
            "--signal-command",
            json.dumps([sys.executable, "-I", "-c", "raise SystemExit(3)"]),
        ],
        commons=w.dir,
    )
    failed = (w.ok(["signal", "gamma"], "alpha").obj or {}).get("signal", {})
    check(failed.get("outcome") == "failed", f"a command ending 3: {failed}")
    w.ok(
        ["set-signal", "delta", "--signal-command", json.dumps([str(base / "no-such-program")])],
        commons=w.dir,
    )
    missing = (w.ok(["signal", "delta"], "alpha").obj or {}).get("signal", {})
    check(missing.get("outcome") == "failed", f"a command that cannot start: {missing}")
    off = w.ok(["set-signal", "beta", "--none"], commons=w.dir).obj or {}
    check(off.get("signals") is False, f"set-signal --none: {off}")
    w.refused("signal_unsupported", ["signal", "beta"], "alpha")
    status = w.reads(["status"], commons=w.dir).obj or {}
    signals = {n: p.get("signals") for n, p in status.get("participants", {}).items()}
    check(
        signals == {"alpha": False, "beta": False, "gamma": True, "delta": True},
        f"status signals: {signals}",
    )
    return (
        "fixed text recorded once, intent journalled before the command ran, outcome after, "
        "receipt unchanged, too_soon, failed x2, --none "
        "appends only when set"
    )


@row(
    "G12b",
    "a signal whose command outlives the 30-second limit ends unknown",
    "8 outcomes; 12 limits",
    slow=True,
)
def g12b(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    w.ok(
        [
            "set-signal",
            "beta",
            "--signal-command",
            json.dumps([sys.executable, "-I", "-c", "import time; time.sleep(45)"]),
        ],
        commons=w.dir,
    )
    started = time.monotonic()
    sig = (w.ok(["signal", "beta"], "alpha").obj or {}).get("signal", {})
    took = time.monotonic() - started
    check(sig.get("outcome") == "unknown", f"outcome after the limit: {sig}")
    check(25 <= took <= 45, f"the signal returned after {took:.1f} s, not about 30")
    return f"unknown after {took:.1f} s"


def keep_draft(w: World, author: str, to: list[str], body: str, rid: str | None = None) -> str:
    """A kept draft written by hand, as G4 does: the canonical bytes of a note by AUTHOR."""
    rid = rid or str(uuid.uuid4())
    record = {
        "axs": 1,
        "id": rid,
        "author": author,
        "recipients": to,
        "exchange": rid,
        "kind": "note",
        "body": body,
        "causes": [],
        "refs": [],
    }
    w.drafts(author).joinpath(f"{rid}.json").write_bytes(canonical(record))
    return rid


def drafts_of(w: World, who: str) -> list[str]:
    return [str(d.get("id")) for d in (w.reads(["drafts"], who).obj or {}).get("drafts", [])]


@row(
    "O9",
    "a kept draft is never replaced; discard removes it, appends nothing, frees its id",
    "6.1 submit order of checks, kept draft, discard; 9; 10 id_conflict",
)
def o9(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    kept = keep_draft(w, "alpha", ["beta"], "the kept bytes")
    path = w.drafts("alpha") / f"{kept}.json"
    before = path.read_bytes()
    clashes = {
        "other bytes": w.submit("alpha", ["beta"], body="other bytes", rid=kept),
        "an unresolved cause": w.submit(
            "alpha", ["beta"], body="the kept bytes", causes=[str(uuid.uuid4())], rid=kept
        ),
    }
    for label, args in clashes.items():
        refusal = (w.refused("id_conflict", args, "alpha").obj or {}).get("refusal") or {}
        hint = str(refusal.get("next"))
        check(
            f"axs resubmit {kept}" in hint and f"axs discard {kept}" in hint,
            f"id_conflict against a kept draft ({label}): next is {hint!r}",
        )
        check(path.read_bytes() == before, f"the kept draft was replaced ({label})")
    same = w.ok(w.submit("alpha", ["beta"], body="the kept bytes", rid=kept), "alpha").obj or {}
    check(
        (same.get("record") or {}).get("id") == kept and same.get("duplicate") is False,
        f"the same bytes did not go on as resubmit would: {same}",
    )
    check(kept not in drafts_of(w, "alpha"), "the draft stayed after its admission")
    loose = keep_draft(w, "alpha", ["beta"], "never sent")
    held = w.drafts("alpha") / f"{loose}.json"
    w.refused("unknown_draft", ["discard", loose.upper()], "alpha")  # while it is kept
    check(held.exists(), "discard of the upper-case id removed the lower-case draft")
    head = w.head()
    gone = w.ok(["discard", loose], "alpha").obj or {}
    check(gone.get("discarded") == loose and gone.get("admitted") is False, f"discard: {gone}")
    check(w.head() == head, f"discard appended to the journal: {head} then {w.head()}")
    check(loose not in drafts_of(w, "alpha"), "the discarded draft is still listed")
    w.refused("unknown_record", ["receipt", loose], "alpha")
    w.refused("unknown_draft", ["discard", loose], "alpha")
    freed = w.ok(w.submit("alpha", ["beta"], body="other bytes, now free", rid=loose), "alpha")
    check((freed.obj or {}).get("duplicate") is False, f"the freed id: {freed.brief()}")
    keep_draft(w, "alpha", ["beta"], "the kept bytes", rid=kept)  # admitted, its draft back
    head = w.head()
    late = w.ok(["discard", kept], "alpha").obj or {}
    check(late.get("admitted") is True, f"discard of an admitted record's draft: {late}")
    check(w.head() == head, "discard of an admitted record's draft appended")
    shown = (w.reads(["read", kept], "alpha").obj or {}).get("record") or {}
    check(shown.get("body") == "the kept bytes", "discard withdrew or changed the record")
    malformed = str(uuid.uuid4())
    w.drafts("alpha").joinpath(f"{malformed}.json").write_bytes(b"not a record")
    torn = w.ok(["discard", malformed], "alpha").obj or {}
    check(torn.get("discarded") == malformed, f"discard of a malformed draft: {torn}")
    check(drafts_of(w, "alpha") == [], f"drafts left: {drafts_of(w, 'alpha')}")
    audit = w.audit()
    check(audit.exit == 0, f"audit after O9: {audit.brief()}")
    return (
        "other bytes and an unresolved cause refused id_conflict naming resubmit and discard, "
        "the draft unchanged; the same bytes admitted; an upper-case id unknown_draft with the "
        "draft kept; discard of a kept, an admitted and a malformed draft by name, admitted "
        "false/true, the journal unchanged; a repeat unknown_draft; the freed id admitted with "
        "other bytes"
    )


BUFFERING = {
    "default": ([], {}),
    "-u": (["-u"], {}),
    "PYTHONUNBUFFERED=1": ([], {"PYTHONUNBUFFERED": "1"}),
}
ROOM = 16_384


def into_sink(
    x: Axs,
    args: Sequence[str],
    enrollment: str | None,
    buffering: str,
    sink: str,
    commons: Path | None = None,
) -> tuple[Reply, bytes]:
    """Run `axs ARGS` with standard output on a pipe whose reader is gone ("closed") or that
    has up to ROOM bytes free and does not block ("full"). Returns the framed reply and the
    bytes the command got into the pipe."""
    flags, extra = BUFFERING[buffering]
    reader, writer = os.pipe()
    filler = 0
    try:
        if sink == "closed":
            os.close(reader)
        else:
            os.set_blocking(writer, False)
            os.set_blocking(reader, False)
            with contextlib.suppress(BlockingIOError):
                while True:
                    filler += os.write(writer, b"\0" * 4096)
            # A pipe that holds less than ROOM is emptied whole, not read past.
            room, freed = min(filler, ROOM), 0
            while freed < room:
                freed += len(os.read(reader, room - freed))
            filler -= freed
    except OSError:
        for fd in (reader, writer):
            with contextlib.suppress(OSError):
                os.close(fd)
        raise
    full = x.argv(args, enrollment, commons)
    env = dict(x.env) | extra
    try:
        proc = subprocess.Popen(
            [sys.executable, *flags, "-P", "-m", "axs", *full],
            stdin=subprocess.DEVNULL,
            stdout=writer,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
    finally:
        os.close(writer)
    try:
        _out, err_b = proc.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        kill_group(proc)
        proc.communicate()
        raise RowNotRunError(f"`axs {' '.join(full)}` into a {sink} pipe did not end") from None
    got = b""
    if sink != "closed":
        chunks = []
        with contextlib.suppress(BlockingIOError):
            while chunk := os.read(reader, 65_536):
                chunks.append(chunk)
        os.close(reader)
        got = b"".join(chunks)[filler:]
    if proc.returncode < 0:
        raise RowNotRunError(f"`axs {' '.join(full)}` ended by signal {-proc.returncode}")
    return x.frame(full, proc.returncode, got, err_b), got


@row(
    "P10",
    "an output that cannot be written whole ends at 74, never 0; a lost worklist page comes again",
    "10 exit 74; 6.1 read --body; 7",
)
def p10(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    body = "".join(f"{n:05d} " for n in range(10_000))  # 60,000 bytes, every prefix distinct
    record = w.post("alpha", ["beta"], body=body)
    problems: list[str] = []
    seen = []
    for buffering in BUFFERING:
        for sink in ("closed", "full"):
            reply, got = into_sink(
                x, ["read", record["label"], "--body"], w.enrollment["beta"], buffering, sink
            )
            seen.append(f"{sink}/{buffering}: exit {reply.exit}, {len(got)} bytes")
            if reply.exit != OUTPUT_LOST:
                problems.append(f"read --body into a {sink} pipe, {buffering}: {seen[-1]}")
            if not body.encode().startswith(got):
                problems.append(f"{sink}, {buffering}: the bytes delivered are not a prefix")
    late = w.post("alpha", ["beta"], body="a page lost to a closed pipe")
    reply, _got = into_sink(x, ["worklist"], w.enrollment["beta"], "PYTHONUNBUFFERED=1", "closed")
    if reply.exit != OUTPUT_LOST:
        problems.append(f"worklist into a closed pipe: exit {reply.exit}")
    again = [i["record"]["id"] for i in w.worklist("beta")["items"]]
    if late["id"] not in again:
        problems.append(f"the lost page's record did not come again: {again}")
    rid = str(uuid.uuid4())
    reply, _got = into_sink(
        x,
        ["submit", "--id", rid, "--to", "beta", "--kind", "note", "--body", "lost reply"],
        w.enrollment["alpha"],
        "PYTHONUNBUFFERED=1",
        "closed",
    )
    if reply.exit != OUTPUT_LOST or rid not in reply.err:
        problems.append(f"submit into a closed pipe: exit {reply.exit}, stderr {reply.err!r}")
    w.reads(["read", rid], "alpha")
    # Section 10: signal and init have done their work at 74 and are not run again
    recorder = base / "recorder.txt"
    w.ok(
        ["set-signal", "beta", "--signal-command", json.dumps(recording_command(recorder))],
        commons=w.dir,
    )
    before = w.head()[0]
    reply, _got = into_sink(x, ["signal", "beta"], w.enrollment["alpha"], "default", "closed")
    ran = recorder.read_text("utf-8").splitlines() if recorder.exists() else []
    if reply.exit != OUTPUT_LOST or len(ran) != 1 or w.head()[0] != before + 2:
        problems.append(
            f"signal into a closed pipe: exit {reply.exit}, the command ran {len(ran)} times, "
            f"{w.head()[0] - before} events appended (74, once, intent and outcome expected)"
        )
    made = base / "made"
    reply, _got = into_sink(x, ["init", "--name", "made"], None, "default", "closed", made)
    shown = x.run(["status"], commons=made)
    reinit = x.run(["init", "--name", "made"], commons=made)
    if reply.exit != OUTPUT_LOST or shown.exit != 0 or reinit.code != "commons_exists":
        problems.append(
            f"init into a closed pipe: exit {reply.exit}; then status {shown.brief()}, "
            f"init again {reinit.brief()}"
        )
    check(not problems, "; ".join(problems))
    return (
        f"read --body ({'; '.join(seen)}); the lost worklist page came again; submit named; "
        "signal ran once; init made its commons"
    )


LOCKER = (
    "import sqlite3, sys, time; store = sqlite3.connect(sys.argv[1], timeout=0, "
    "isolation_level=None); store.execute('BEGIN EXCLUSIVE'); "
    "store.execute('SELECT count(*) FROM sqlite_master').fetchall(); "
    "open(sys.argv[2], 'w').close(); time.sleep(float(sys.argv[3])); store.execute('ROLLBACK')"
)
SIGNAL_THEN_LOCK = (
    "import os, subprocess, sys, time; db, flag, hold, locker = sys.argv[1:5]; "
    "subprocess.Popen([sys.executable, '-I', '-c', locker, db, flag, hold], "
    "start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, "
    "stderr=subprocess.DEVNULL); "
    "deadline = time.monotonic() + 5\n"
    "while not os.path.exists(flag) and time.monotonic() < deadline: time.sleep(0.05)"
)
LOCK_HOLD_SECONDS = 15.0


@row(
    "G12c",
    "a signal whose outcome cannot be journalled: exit 4, and next names status, the receipt, "
    "and not to repeat",
    "8 outcomes; 10 committed unknown",
    slow=True,
)
def g12c(x: Axs, base: Path) -> str:
    """The signal command leaves the store locked past the store's wait, so the outcome meets
    storage_busy after the intent was journalled (section 8)."""
    w = World(x, base, ["alpha", "beta"])
    flag = base / "locked"
    command = [
        sys.executable,
        "-I",
        "-c",
        SIGNAL_THEN_LOCK,
        str(w.dir / "commons.sqlite"),
        str(flag),
        str(LOCK_HOLD_SECONDS),
        LOCKER,
    ]
    w.ok(["set-signal", "beta", "--signal-command", json.dumps(command)], commons=w.dir)
    started = time.monotonic()
    reply = w.run(["signal", "beta"], "alpha")
    if not flag.exists():
        raise RowNotRunError(f"the lock was not taken after the signal command: {reply.brief()}")
    time.sleep(max(0.0, LOCK_HOLD_SECONDS + 1 - (time.monotonic() - started)))
    failure = (reply.obj or {}).get("failure") or {}
    check(
        reply.exit == 4 and failure.get("committed") == "unknown",
        f"the outcome met a locked store: exit 4, committed unknown: {reply.brief()}",
    )
    problems = signal_next(["signal", "beta"], failure)
    check(not problems, "; ".join(problems))
    return f"exit 4 {failure.get('code')}; next names status, axs receipt, do not repeat"


@row(
    "F1",
    "failures reached from outside: commons_unavailable, draft_error, file_error, storage_error",
    "10 failure codes; 3.4; 6.1 artifact get",
)
def f1(x: Axs, base: Path) -> str:
    w = World(x, base, ["alpha", "beta"])
    stray = base / "stray"
    stray.mkdir()
    shutil.copy(w.enrollment["alpha"], stray / "alpha.json")
    reply = x.run(["whoami"], enrollment=str(stray / "alpha.json"))
    check(
        reply.exit == 3 and reply.code == "commons_unavailable",
        f"an enrollment in no commons: {reply.brief()}",
    )
    reply = x.run(["status"], commons=base / "nowhere")
    check(
        reply.exit == 3 and reply.code == "commons_unavailable",
        f"status of a missing commons: {reply.brief()}",
    )
    drafts = w.drafts("alpha")
    aside = drafts.with_name(drafts.name + "-aside")
    drafts.rename(aside)
    drafts.write_bytes(b"")
    try:
        w.failed("draft_error", w.submit("alpha", ["beta"], body="cannot keep"), "alpha")
    finally:
        drafts.unlink()
        aside.rename(drafts)
    (w.outgoing("alpha") / "a.bin").write_bytes(b"original bytes")
    art = (w.ok(["artifact", "put", "a.bin"], "alpha").obj or {})["artifact"]
    target = w.dir / "artifacts" / art["sha256"]
    target.chmod(0o600)
    target.write_bytes(b"Original bytes")
    w.failed("file_error", ["artifact", "get", art["sha256"]], "beta")
    check(
        not (w.dir / "work" / "beta" / "incoming" / art["sha256"]).exists(),
        "file_error left a file behind",
    )
    corrupt = base / "corrupt"
    shutil.copytree(w.dir, corrupt, symlinks=True)
    db = corrupt / "commons.sqlite"
    size = db.stat().st_size
    with db.open("r+b") as handle:
        handle.seek(min(size // 2, 4096))
        handle.write(b"\xff" * 2048)
    reply = x.run(
        ["submit", "--to", "beta", "--kind", "note", "--body", "x", "--id", str(uuid.uuid4())],
        enrollment=str(corrupt / "enrollments" / "alpha.json"),
    )
    check(
        reply.exit in (3, 4) and reply.code == "storage_error",
        f"a damaged store: 10 gives storage_error: {reply.brief()}",
    )
    make_writable(corrupt)
    hints = kept_draft_hints(x, base) if R30 in spec_text() else ""
    return (
        "commons_unavailable x2, draft_error, file_error (no file left), damaged store ended "
        f"{reply.code}{hints}"
    )


R30 = (
    "when the draft of a `submit` given `--id` could not be written, `next` names `axs receipt ID`"
)


@functools.cache
def spec_text() -> str:
    return (ROOT / "spec" / "AXS-1.md").read_text("utf-8")


def kept_draft_hints(x: Axs, base: Path) -> str:
    """Draft recovery. A submit repeated with the id of a
    draft it kept, while the store cannot be opened, ends commons_unavailable with next naming
    axs resubmit ID, as the first attempt did. R30: a submit given --id whose draft cannot be
    written ends draft_error with next naming axs receipt ID."""
    (base / "hints").mkdir()
    w = World(x, base / "hints", ["alpha", "beta"])
    rid = str(uuid.uuid4())
    store = [p for p in w.dir.iterdir() if p.name.startswith("commons.sqlite")]
    for p in store:
        p.rename(p.with_name(p.name + "-aside"))
    try:
        args = w.submit("alpha", ["beta"], body="while the store is away", rid=rid)
        for attempt in ("first", "repeated"):
            reply = w.run(args, "alpha")
            text = str(((reply.obj or {}).get("failure") or {}).get("next"))
            check(
                reply.exit == 3
                and reply.code == "commons_unavailable"
                and f"axs resubmit {rid}" in text,
                f"{attempt} submit of a kept draft with the store away: {reply.brief()}",
            )
    finally:
        for p in store:
            p.with_name(p.name + "-aside").rename(p)
    admitted = w.ok(["resubmit", rid], "alpha").obj or {}
    check(admitted.get("state") == "admitted", f"the kept draft once the store is back: {admitted}")
    drafts = w.drafts("alpha")
    drafts.chmod(0o500)  # the draft cannot be written; a folder replaced by a file is a read
    other = str(uuid.uuid4())
    try:
        reply = w.run(w.submit("alpha", ["beta"], body="cannot keep", rid=other), "alpha")
    finally:
        drafts.chmod(0o700)
    check(
        reply.exit == 3
        and reply.code == "draft_error"
        and f"axs receipt {other}" in str(((reply.obj or {}).get("failure") or {}).get("next")),
        f"R30: a draft given --id that cannot be written: {reply.brief()}",
    )
    return "; kept draft with the store away: next axs resubmit ID twice; R30 receipt"


@row(
    "G8",
    "a refusal changes nothing: the journal head on every refusal of this run",
    "11 G8; 10 exit 2 and exit 3",
)
def g8(x: Axs, base: Path) -> str:
    led = x.ledger
    check(
        led.refusals_checked >= (1 if x.partial else 40),
        f"only {led.refusals_checked} refusals were compared; the rows did not run",
    )
    check(not led.refusals_moved, f"refusals moved the head: {led.refusals_moved[:3]}")
    check(
        not led.failures_moved,
        f"failures with nothing committed moved the head: {led.failures_moved[:3]}",
    )
    return (
        f"{led.refusals_checked} refusals and {led.failures_checked} failures compared, head "
        "unchanged"
    )


@row(
    "G13",
    "three endings: every invocation of this run framed as section 10 says",
    "11 G13; 10; Appendix A output",
)
def g13(x: Axs, base: Path) -> str:
    led = x.ledger
    enough = led.calls >= (1 if x.partial else 300)
    check(enough, f"only {led.calls} invocations; the rows did not run")
    check(not led.framing, f"{len(led.framing)} framing violations, first: {led.framing[:3]}")
    return (
        f"{led.calls} invocations, each one JSON object with a matching exit status (a read "
        "--body success: the body alone)"
    )


@row(
    "R",
    "vocabulary reach: every refusal and failure code produced by some row",
    "spec/vocabulary.json",
)
def reach(x: Axs, base: Path) -> str:
    wanted = REFUSALS | FAILURES
    unreached = sorted(wanted - x.ledger.codes)
    unexcused = [c for c in unreached if c not in NOT_FROM_OUTSIDE]
    print(
        f"     reach: {len(wanted) - len(unreached)} of {len(wanted)} codes; unreached: "
        f"{unreached or 'none'}"
    )
    check(x.partial or not unexcused, f"unreached codes: {unexcused}")
    if x.partial:
        return f"partial run, not judged: {len(wanted) - len(unreached)} of {len(wanted)} reached"
    return (
        f"{len(wanted) - len(unreached)} of {len(wanted)} reached; excused: "
        f"{[c for c in unreached if c in NOT_FROM_OUTSIDE]}"
    )


def run_row(r: Row, title: str, x: Axs, folder: Path) -> bool:
    """Run one row and print its line; a crash or a row that could not reach its subject fails."""
    started = time.monotonic()
    try:
        observed = r.fn(x, folder)
    except RowFailedError as failure:
        print(f"FAIL {r.name:5} {title}: {failure}", flush=True)
    except RowNotRunError as missing:
        print(f"FAIL {r.name:5} {title}: did not run: {missing}", flush=True)
    except Exception as error:
        print(f"FAIL {r.name:5} {title}: did not run: {type(error).__name__}: {error}", flush=True)
    else:
        print(
            f"PASS {r.name:5} {title}: {observed} ({time.monotonic() - started:.1f} s)", flush=True
        )
        return True
    return False


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Rows A1-A3, G1-G13, G12b, F1 and R were first written from spec/AXS-1.md "
        "before src/axs or tests/ were read. Written or widened after src/axs was opened, each "
        "against a plant the table showed missed, a judge's finding or a review thread: G7b, "
        "with the recipient's observed_position; G12's head seen from inside the signal "
        "command; G2's body with every escape; G3's shared lock and its rule that a kill must "
        "land; G4's ref size; G7's concurrent rounds; G10's chain recomputation, forged link, "
        "changed body and damage of tables without rowid; G11's 64 oldest and its multibyte "
        "body one byte over; F1's storage_error and its draft folder replaced by a file; the "
        "framing of every run: two-space output, each command's deadline reply, an exit-4 "
        "submission's next naming its own id. A timeout or a signal death is a row that did "
        "not run, not a failed check. "
        "Each row prints the sections it defends with --list. Every invocation is checked "
        "against section 10. The journal head is compared on every refusal, every failure with "
        "nothing committed and every read in the judged commons; it is not compared for usage "
        "endings (A2), init refusals where no commons exists (A3), version, and commands "
        "against a stray, missing, damaged or tampered store (F1, G10), whose status cannot "
        "be relied on.",
    )
    parser.add_argument("--src", type=Path, default=ROOT / "src", help="folder holding axs")
    parser.add_argument("--only", default="", help="comma-separated row names")
    parser.add_argument("--list", action="store_true", help="print the rows and what they defend")
    parser.add_argument("--fast", action="store_true", help="skip the rows marked slow")
    options = parser.parse_args(argv)
    if options.list:
        for r in ROWS:
            print(f"{r.name:5} {r.title}  [{r.defends}]{'  (slow)' if r.slow else ''}")
        return 0
    only = {n for n in options.only.split(",") if n}
    unknown = only - {r.name for r in ROWS}
    if unknown:
        print(f"no such rows: {sorted(unknown)}", file=sys.stderr)
        return 2
    src = options.src.resolve()
    if not (src / "axs").is_dir():
        print(f"no axs package under {src}", file=sys.stderr)
        return 2
    failed = 0
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="axs-judge-") as tmp:
        base = Path(tmp)
        x = Axs(src, base / "home")
        x.partial = bool(only) or options.fast
        (base / "home").mkdir()
        titles = spec_titles()
        for r in ROWS:
            if only and r.name not in only:
                continue
            try:
                title = shown_title(r, titles)
            except RowFailedError as failure:
                failed += 1
                print(f"FAIL {r.name:5} {r.title}: {failure}", flush=True)
                continue
            if options.fast and r.slow:
                print(f"SKIP {r.name:5} {title}: slow row, --fast")
                continue
            folder = base / r.name
            folder.mkdir()
            failed += 0 if run_row(r, title, x, folder) else 1
            make_writable(folder)
        if x.partial and x.ledger.framing:
            failed += 1
            print(
                f"FAIL FRAME section 10 and Appendix A over this partial run: "
                f"{len(x.ledger.framing)} violations, first: {x.ledger.framing[:3]}",
                flush=True,
            )
    total = time.monotonic() - started
    print(
        f"{'FAIL' if failed else 'PASS'}: {failed} row(s) failed; {x.ledger.calls} invocations in "
        f"{total:.0f} s{'; partial run, aggregate counts not judged' if x.partial else ''}"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
