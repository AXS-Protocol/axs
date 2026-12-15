"""Judge AXS-1's guarantees from the evidence of a real run; exit 1 if one is broken."""

from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import itertools
import json
import re
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.verify.judge import EXITS, OUTPUT_LOST, ROOT, Axs, Ledger, asks_body, spec_titles

COMMANDS = frozenset(
    {
        "init",
        "setup",
        "demo",
        "check",
        "ask",
        "answer",
        "enroll",
        "whoami",
        "submit",
        "resubmit",
        "drafts",
        "discard",
        "worklist",
        "receive",
        "receipt",
        "await",
        "watch",
        "read",
        "pending",
        "artifact",
        "status",
        "audit",
        "set-signal",
        "signal",
        "version",
        "help",
    }
)
READS = frozenset(
    {
        "whoami",
        "drafts",
        "receipt",
        "await",
        "watch",
        "read",
        "pending",
        "status",
        "audit",
        "version",
        "help",
    }
)
# Section 9: discard removes only a draft file; it appends no
# event, like the reads.
APPENDS_NOTHING = READS | {"artifact get", "discard", "demo"}
# AXS-1 sections 4.1 and 12:
# a body is at most 65,536 bytes of UTF-8; a worklist or read page holds at most 262,144
# bytes of bodies, counted in UTF-8 and not in their JSON encoding, and at least one record.
BODY_LIMIT = 65_536
PAGE_LIMIT = 262_144
CAPACITY = 256
NONCE = re.compile(r"[0-9a-f]{16}")
GAP = -1
OPEN_END = 2**63 - 1  # a call whose file holds no entry yet: started, end unknown
CALL_NAME = re.compile(r"(\d+)-(.+)-([0-9a-f]+)\.json")
KEPT, BROKEN, NOT_EXERCISED = "kept", "broken", "not exercised"


@dataclass
class Call:
    """One recorded invocation, its reply parsed and framed as the judge frames its own."""

    path: str
    phase: str
    participant: str | None
    argv: list[str]
    start: int
    end: int
    exit: int
    stdout: str
    stderr: str
    full: list[str] = field(default_factory=list)
    obj: dict[str, Any] | None = None
    framing: list[str] = field(default_factory=list)
    gap: bool = False
    # A recorder that gives axs the reader's own pipe leaves a call file with the exit and
    # the stderr but none of the bytes that reached the reader.
    inherited: bool = False
    # What a counting reader (tools/verify/reader.py) got from such a call.
    reader: dict[str, Any] | None = None

    @property
    def killed(self) -> bool:
        """Ended by a signal (for example exit 137): no reply was written, so section 10's
        endings do not apply, and whatever it committed before dying is unknown."""
        return not self.gap and (self.exit >= 128 or self.exit < 0)

    @property
    def command(self) -> str | None:
        if not self.full:
            return None
        if asks_help(self.full):
            return "help"
        if self.full[0] == "artifact" and len(self.full) > 1:
            return f"artifact {self.full[1]}"
        # These shortcuts have the same admissions and presentation events as their long forms.
        return {"ask": "submit", "answer": "submit", "check": "worklist"}.get(
            self.full[0], self.full[0]
        )

    @property
    def code(self) -> str | None:
        obj = self.obj or {}
        for key in ("refusal", "failure"):
            part = obj.get(key)
            if isinstance(part, dict) and isinstance(part.get("code"), str):
                return str(part["code"])
        return None

    @property
    def head(self) -> tuple[int, str] | None:
        """The journal head a status or audit reply shows."""
        obj = self.obj or {}
        journal = obj.get("journal") if self.command == "status" else obj
        if (
            self.exit != 0
            or self.command not in ("status", "audit")
            or not isinstance(journal, dict)
        ):
            return None
        position, digest = journal.get("position"), journal.get("hash")
        if isinstance(position, int) and isinstance(digest, str):
            return position, digest
        return None

    def option(self, name: str) -> str | None:
        if self.full and self.full[0] in {"ask", "answer"}:
            args = positional(self.full[1:])
            if name == "--kind":
                return "question" if self.full[0] == "ask" else "result"
            if name == "--to" and self.full[0] == "ask" and args:
                return args[0]
            if name == "--body" and len(args) > 1:
                return args[1]
        found = option_values(self.full, name)
        return found[0] if found else None

    def ref(self) -> str:
        return f"{self.path} ({self.participant or 'operator'} axs {' '.join(self.full[:3])})"


@dataclass
class Verdict:
    verdict: str
    events: list[str] = field(default_factory=list)


def split_options(args: list[str]) -> tuple[list[str], list[str]]:
    """Only tokens before the first standalone -- can be options."""
    if "--" not in args:
        return args, []
    index = args.index("--")
    return args[:index], args[index + 1 :]


def option_values(full: list[str], name: str) -> list[str]:
    """Every value given to option NAME, as `NAME VALUE` or `NAME=VALUE`: argparse takes both,
    so `submit --to=@all` names everyone. The CLI turns abbreviations
    off (allow_abbrev=False), so no shorter spelling reaches it."""
    full, _ = split_options(full)
    out: list[str] = []
    for i, arg in enumerate(full):
        if arg == name and i + 1 < len(full):
            out.append(full[i + 1])
        elif arg.startswith(name + "="):
            out.append(arg[len(name) + 1 :])
    return out


def axs_part(argv: list[str]) -> list[str]:
    """The arguments from the axs command on, whatever program or wrapper ran it."""
    for index, arg in enumerate(argv):
        if arg == "--version":
            return ["version", *argv[index + 1 :]]
        if arg in COMMANDS or arg in ("-h", "--help"):
            return argv[index:]
    return []


def asks_help(full: list[str]) -> bool:
    """`axs help audit`, `axs audit --help` and `axs --help` are reads that print usage, not
    audits that failed."""
    full, _ = split_options(full)
    valued = bool(full) and full[0] != "read"  # read's --body is a flag; submit's takes a value
    flags = [
        i
        for i, t in enumerate(full)
        if t in ("-h", "--help") and (i == 0 or full[i - 1] != "--body" or not valued)
    ]
    return bool(full) and (full[0] == "help" or bool(flags))


def load_entry(path: Path) -> dict[str, Any]:
    """A call entry: one JSON object per call. A call file is empty while its call
    runs, and that must not make the whole evidence unusable: a file that is not one JSON object
    is an open call: its start and participant from
    its name (<start_ns>-<who>-<u>.json), its end unknown."""
    try:
        loaded = json.loads(path.read_text("utf-8"))
    except (UnicodeDecodeError, ValueError):
        loaded = None
    if isinstance(loaded, dict):
        return loaded
    named = CALL_NAME.fullmatch(path.name)
    entry: dict[str, Any] = {"open": f"{path.stat().st_size} bytes, not one JSON object"}
    if named:
        entry |= {"start_ns": int(named.group(1)), "participant": named.group(2)}
    return entry


MANIFEST = "reports/SHA256SUMS"
LISTED_CALL = re.compile(r"[0-9]+-[a-z0-9-]+\.json")


def manifest(folder: Path) -> dict[str, str] | None:
    """The closing manifest of a round, call file name to SHA-256, or None if the round has
    none. A session left open after the close can keep adding calls; the closing manifest is
    the round's boundary."""
    path = folder / MANIFEST
    if not path.exists():
        return None
    listed: dict[str, str] = {}
    for line in path.read_text("utf-8").splitlines():
        digest, _, name = line.partition("  ")
        if LISTED_CALL.fullmatch(name):
            listed[name] = digest
    return listed


def inside(evidence: Path, relative: str, bounds: dict[Path, dict[str, str] | None]) -> bool:
    """Whether a call file is within its round's closing manifest, its bytes unchanged."""
    path = evidence / relative
    folder = path.parent
    if folder not in bounds:
        bounds[folder] = manifest(folder)
    listed = bounds[folder]
    if listed is None:
        return True
    if path.name not in listed:
        return False
    if hashlib.sha256(path.read_bytes()).hexdigest() != listed[path.name]:
        raise ValueError(f"{relative} differs from its closing manifest")
    return True


def outside(evidence: Path, phase_name: str | None = None) -> dict[str, list[str]]:
    """Per round with a closing manifest: the call files present but not listed in it."""
    out: dict[str, list[str]] = {}
    for folder in sorted(p for p in (evidence / "rounds").iterdir() if p.is_dir()):
        listed = manifest(folder)
        if listed is None or phase_name not in (None, folder.name):
            continue
        out[folder.name] = sorted(
            str(path.relative_to(evidence))
            for path in folder.glob("*.json")
            if path.name not in listed
        )
    return out


def entries(
    evidence: Path, phase_name: str | None = None
) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Each call as (relative path, phase, entry): the monitor's record first, then any call file
    in rounds/<phase>/ it does not list, so a call that ended after the monitor was written is
    not skipped. A round with a closing manifest gives only the calls it lists."""
    seen: set[str] = set()
    bounds: dict[Path, dict[str, str] | None] = {}
    for folder in sorted(p for p in (evidence / "rounds").iterdir() if p.is_dir()):
        listed = manifest(folder) if phase_name in (None, folder.name) else None
        # A listed call missing from disk is reported, so a round is never judged on fewer calls
        # than it closed with.
        missing = sorted(name for name in listed or {} if not (folder / name).is_file())
        if missing:
            raise ValueError(f"{folder.name}: {missing[0]} is in the closing manifest but missing")
    monitor = evidence / "monitor" / "monitor.jsonl"
    if monitor.exists():
        for line in monitor.read_text("utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                relative, phase = str(record["call"]), str(record.get("phase", ""))
                seen.add(relative)
                if phase_name in (None, phase) and inside(evidence, relative, bounds):
                    yield relative, phase, load_entry(evidence / relative)
    for folder in sorted(p for p in (evidence / "rounds").iterdir() if p.is_dir()):
        if phase_name not in (None, folder.name):
            continue
        for path in sorted(folder.glob("*.json")):
            relative = str(path.relative_to(evidence))
            if relative not in seen and inside(evidence, relative, bounds):
                yield relative, folder.name, load_entry(path)


def nanoseconds(entry: dict[str, Any], edge: str) -> int:
    """Use nanoseconds for ordering and overlap; milliseconds alone also do."""
    if isinstance(entry.get(f"{edge}_ns"), int):
        return int(entry[f"{edge}_ns"])
    return int(entry[f"{edge}_ms"]) * 1_000_000


def read_calls(evidence: Path, phase: str | None = None) -> list[Call]:
    x = Axs(ROOT / "src", ROOT)
    calls: list[Call] = []
    untimed: list[Call] = []
    for relative, folder, entry in entries(evidence, phase):
        argv = [str(a) for a in entry.get("argv") or []]
        timed = all(
            isinstance(entry.get(f"{e}_ns") or entry.get(f"{e}_ms"), int) for e in ("start", "end")
        )
        if not isinstance(entry.get("exit"), int) or not timed:
            gap = Call(relative, folder, entry.get("participant"), argv, 0, 0, GAP, "", "")
            gap.full, gap.gap = axs_part(argv), True
            if "open" in entry and isinstance(entry.get("start_ns"), int):
                gap.start, gap.end = entry["start_ns"], OPEN_END
                calls.append(gap)
            elif timed:
                gap.start, gap.end = nanoseconds(entry, "start"), nanoseconds(entry, "end")
                calls.append(gap)
            else:
                untimed.append(gap)
            continue
        call = Call(
            path=relative,
            phase=folder,
            participant=entry.get("participant"),
            argv=argv,
            start=nanoseconds(entry, "start"),
            end=nanoseconds(entry, "end"),
            exit=int(entry["exit"]),
            stdout=str(entry.get("stdout", "")),
            stderr=str(entry.get("stderr", "")),
            full=axs_part(argv),
            inherited=entry.get("stdout_inherited") is True,
            reader=entry["reader"] if isinstance(entry.get("reader"), dict) else None,
        )
        if call.inherited and call.exit == OUTPUT_LOST and not call.killed:
            x.ledger = Ledger()
            x.frame(call.full, call.exit, b"", call.stderr.encode("utf-8"))
            call.framing = list(x.ledger.framing)  # only the one stderr line can be judged
        elif not call.killed and not call.inherited:
            x.ledger = Ledger()
            out, err = call.stdout.encode("utf-8"), call.stderr.encode("utf-8")
            reply = x.frame(call.full, call.exit, out, err)  # 74 is framed by its stderr line
            call.obj, call.framing = reply.obj, list(x.ledger.framing)
            listed = (call.obj or {}).get("items")
            odd = isinstance(listed, list) and any(not isinstance(i, dict) for i in listed)
            if call.command == "worklist" and odd:
                call.framing.append("a worklist item is not an object")
        calls.append(call)
    calls.sort(key=lambda c: (c.start, c.path))
    return calls + untimed


def is_read(call: Call) -> bool:
    """A read that ended: success, or `not yet` (exit 1) from a deadline of watch or await.
    A watch that reaches its deadline is a read, not an unexpected ending, and so is a
    read --body success."""
    done = call.exit == 0 and (call.command in READS or call.command == "artifact get")
    return deadline(call) or done or body_read(call)


def deadline(call: Call) -> bool:
    """`not yet` (exit 1) from watch or await: a read, not a failure."""
    return call.exit == 1 and call.command in ("watch", "await")


def quiet(call: Call) -> bool:
    """A call the text says appends nothing: a refusal, a usage error, or a read."""
    return call.exit in (2, 64) or is_read(call)


def windows(calls: list[Call]) -> Iterator[tuple[Call, Call, list[Call]]]:
    """Consecutive journal heads with only quiet calls wholly between them."""
    heads = [c for c in calls if c.head is not None]
    for before, after in itertools.pairwise(heads):
        if before.end > after.start:
            continue
        inside = [c for c in calls if c.start < after.start and c.end > before.end]
        inner = [c for c in inside if c not in (before, after)]
        whole = all(c.start >= before.end and c.end <= after.start for c in inner)
        if inner and whole and all(quiet(c) for c in inner):
            yield before, after, inner


def head_unchanged(calls: list[Call], wanted: Callable[[Call], bool]) -> Verdict:
    kept: list[str] = []
    broken: list[str] = []
    mixed: list[str] = []
    candidates = [c for c in calls if wanted(c)]
    for before, after, inner in windows(calls):
        targets = [c for c in inner if wanted(c)]
        moved = before.head != after.head
        for target in targets:
            line = f"{target.ref()}: head {before.head} -> {after.head}"
            if not moved:
                kept.append(line)
            elif len(targets) == len(inner):
                broken.append(line)
            else:
                mixed.append(line + " (the window also holds calls of another class)")
    untimed = [c.path for c in calls if c.gap and c.start == 0]
    if (kept or broken or mixed) and untimed:
        return Verdict(NOT_EXERCISED, [f"calls without times could fall in any window: {untimed}"])
    if broken:
        return Verdict(BROKEN, broken)
    if mixed:
        return Verdict(NOT_EXERCISED, ["head moved, not attributable to one class", *mixed])
    if kept:
        return Verdict(KEPT, kept)
    reason = f"{len(candidates)} candidate calls, none between two heads with only reads between"
    return Verdict(NOT_EXERCISED, [reason])


def outcome(kept: list[str], broken: list[str], none: str) -> Verdict:
    if broken:
        return Verdict(BROKEN, broken)
    if kept:
        return Verdict(KEPT, kept)
    return Verdict(NOT_EXERCISED, [none])


def items(call: Call) -> list[dict[str, Any]]:
    """A worklist reply's items that are objects; any other item is a framing problem."""
    listed = (call.obj or {}).get("items")
    return [i for i in listed if isinstance(i, dict)] if isinstance(listed, list) else []


def records_seen(calls: list[Call]) -> dict[str, dict[str, Any]]:
    """Every full record a reply showed, by id, with its admission position when shown."""
    seen: dict[str, dict[str, Any]] = {}
    for call in calls:
        obj = call.obj or {}
        shown: list[tuple[Any, Any]] = []
        if call.command in ("worklist", "read"):  # read listings too
            shown = [(i.get("record"), i.get("position")) for i in items(call)]
        if call.command == "read" and isinstance(obj.get("record"), dict):
            receipt = obj.get("receipt") or {}
            shown = [(obj["record"], (receipt.get("admitted") or {}).get("position"))]
        for record, position in shown:
            if isinstance(record, dict) and isinstance(record.get("id"), str):
                entry = seen.setdefault(record["id"], dict(record))
                if isinstance(position, int):
                    entry["position"] = position
    return seen


def positions(calls: list[Call]) -> dict[str, int]:
    """Admission positions by record id, from every reply that names one."""
    known: dict[str, int] = {}
    for call in calls:
        obj = call.obj or {}
        record = obj.get("record")
        submitted = call.command in ("submit", "resubmit")
        if submitted and isinstance(record, dict) and isinstance(record.get("position"), int):
            known[str(record["id"])] = record["position"]
        if call.command == "receipt" and isinstance(record, dict):
            admitted = obj.get("admitted") or {}
            if isinstance(admitted.get("position"), int):
                known[str(record["id"])] = admitted["position"]
    for rid, record in records_seen(calls).items():
        if isinstance(record.get("position"), int):
            known.setdefault(rid, record["position"])
    return known


def label_ids(calls: list[Call]) -> dict[str, str]:
    """Record ids by label, from every reply that shows both."""
    known: dict[str, str] = {}
    for call in calls:
        obj = call.obj or {}
        shown = [obj.get("record")] + [
            {**(i.get("record") or {}), "label": i.get("label")} for i in items(call)
        ]
        for record in shown:
            if (
                isinstance(record, dict)
                and isinstance(record.get("label"), str)
                and isinstance(record.get("id"), str)
            ):
                known[record["label"]] = record["id"]
    return known


def cited(call: Call) -> list[str]:
    """The causes a submit names, as given (ids or labels)."""
    if call.full[:1] == ["answer"]:
        return positional(call.full[1:])[:1]
    return option_values(call.full, "--cause")


def fresh_replies(calls: list[Call]) -> list[Call]:
    return [
        c
        for c in calls
        if c.command in ("submit", "resubmit") and c.exit == 0 and not c.inherited and c.obj
    ]


def skipped_lines(calls: list[Call]) -> Lines:
    """An @all reply's skipped names, in ascending order,
    participants left out, never a recipient nor the author; absent unless --to @all, and in a
    duplicate's or resubmit's reply."""
    kept: list[str] = []
    broken: list[str] = []
    for c in fresh_replies(calls):
        obj = c.obj or {}
        skipped = obj.get("skipped")
        if skipped is None:
            continue
        recipients = obj.get("recipients") or []
        ok = (
            c.command == "submit"
            and c.option("--to") == "@all"
            and not obj.get("duplicate")
            and isinstance(skipped, list)
            and bool(skipped)
            and skipped == sorted(skipped)
            and not set(skipped) & set(recipients)
            and c.participant not in skipped
        )
        (kept if ok else broken).append(f"{c.ref()}: skipped {skipped}, recipients {recipients}")
    return kept, broken


def g1(calls: list[Call]) -> Verdict:
    kept, broken = skipped_lines(calls)
    for call in calls:
        if call.command != "worklist" or call.exit != 0 or call.participant is None:
            continue
        for item in items(call):
            record = item.get("record") or {}
            line = f"{call.ref()}: {record.get('id')} to {record.get('recipients')}"
            named = call.participant in (record.get("recipients") or [])
            (kept if named else broken).append(line)
    return outcome(kept, broken, "no worklist presented a record")


def g2(calls: list[Call]) -> Verdict:
    admissions: dict[str, list[tuple[Call, Any, Any]]] = {}
    kept: list[str] = []
    broken: list[str] = []
    for call in calls:
        record = (call.obj or {}).get("record")
        if call.command in ("submit", "resubmit") and call.exit == 0 and isinstance(record, dict):
            admissions.setdefault(str(record.get("id")), []).append(
                (call, record.get("fingerprint"), record.get("position"))
            )
        if call.command == "receipt" and call.exit == 0 and isinstance(record, dict):
            admitted = (call.obj or {}).get("admitted") or {}
            if "fingerprint" in record:
                admissions.setdefault(str(record.get("id")), []).append(
                    (call, record.get("fingerprint"), admitted.get("position"))
                )
        if call.exit == 2 and call.code == "id_conflict":
            kept.append(f"{call.ref()}: id_conflict")
    for line, whole in raw_bodies(calls):
        (kept if whole else broken).append(line)
    for rid, seen in admissions.items():
        if len(seen) < 2:
            continue
        same = {(f, p) for _c, f, p in seen}
        line = f"{rid}: {len(seen)} replies, fingerprint and position {sorted(map(str, same))}"
        (kept if len(same) == 1 else broken).append(line)
    return outcome(kept, broken, "no id was submitted twice and no id_conflict was returned")


def raw_bodies(calls: list[Call]) -> Iterator[tuple[str, bool]]:
    """Each read --body success whose record a JSON reply also showed, and whether the bytes it
    printed are that body exactly: a reader cannot tell a long body is whole by looking, and a
    closed pipe can lose a body at exit 0."""
    seen = records_seen(calls)
    labels: dict[str, str] = {}
    for call in calls:
        obj = call.obj or {}
        shown = [*items(call), obj] if call.command in ("worklist", "read") else []
        for item in shown:
            record = item.get("record")
            if isinstance(item.get("label"), str) and isinstance(record, dict):
                labels[item["label"]] = str(record.get("id"))
    for call in calls:
        name = read_target(call.full)
        if not body_read(call) or name is None or call.inherited:  # no bytes recorded
            continue
        record = seen.get(labels.get(name, name.lower()))
        body = (record or {}).get("body")
        if isinstance(body, str):
            got, want = len(call.stdout.encode()), len(body.encode())
            yield f"{call.ref()}: {got} of {want} bytes of {name}'s body", call.stdout == body
    for call in calls:
        name = read_target(call.full)
        if not (call.inherited and call.reader and asks_body(call.full)) or name is None:
            continue
        record = seen.get(labels.get(name, name.lower()))
        body = (record or {}).get("body")
        if isinstance(body, str) and call.exit in (0, OUTPUT_LOST):
            yield counted(call, name, body.encode("utf-8"))


READ_VALUED = frozenset(
    {"--enrollment", "--commons", "--exchange", "--since", "--limit", "--author", "--kind"}
    | {"--subject-contains", "--text"}
)


def read_target(full: Sequence[str]) -> str | None:
    """The RECORD of `axs read RECORD`, wherever the options stand (including read --body LABEL)."""
    index = 1
    while index < len(full):
        arg = full[index]
        if arg in READ_VALUED:
            index += 2
        elif arg.startswith("-"):
            index += 1
        else:
            return arg
    return None


def counted(call: Call, name: str, body: bytes) -> tuple[str, bool]:
    """A counting reader's record against the body. A reader that read to the
    end of an exit-0 call must have the whole body; one that stopped early, or a call that
    ended at 74, must have a true prefix of it."""
    reader = call.reader or {}
    got, digest, end = reader.get("bytes"), reader.get("sha256"), reader.get("end")
    if not isinstance(got, int) or not isinstance(digest, str) or end not in ("eof", "stopped"):
        return f"{call.ref()}: the reader's record is not a count, a digest and an end", False
    whole = call.exit == 0 and end == "eof"
    want = body if whole else body[:got]
    ok = got == len(want) and hashlib.sha256(want).hexdigest() == digest
    shape = "the whole body" if whole else "a prefix of the body"
    return f"{call.ref()}: the reader got {got} of {len(body)} bytes, {shape}, exit {call.exit}", ok


def rates(calls: list[Call]) -> dict[str, dict[str, Any]]:
    """Calls per minute by participant, so a monitor calling in a tight loop or a session that
    polls receipts instead of waiting shows. A closing manifest bounds the calls included in
    these counts."""
    timed = [c for c in calls if not c.gap and c.start > 0]
    out: dict[str, dict[str, Any]] = {}
    for who in sorted({c.participant or "operator" for c in timed}):
        mine = [c for c in timed if (c.participant or "operator") == who]
        minutes = collections.Counter(c.start // 60_000_000_000 for c in mine)
        at, peak = max(minutes.items(), key=lambda item: (item[1], -item[0]))
        command, often = collections.Counter(c.command or "?" for c in mine).most_common(1)[0]
        out[who] = {
            "calls": len(mine),
            "minutes": len(minutes),
            "peak": peak,
            "peak_at": datetime.datetime.fromtimestamp(at * 60, datetime.UTC).strftime("%H:%MZ"),
            "most": f"{command} {often}",
        }
    return out


def g4(calls: list[Call]) -> Verdict:
    fresh: dict[str, list[Call]] = {}
    for call in calls:
        obj = call.obj or {}
        record = obj.get("record")
        took = call.command in ("submit", "resubmit") and call.exit == 0
        if took and isinstance(record, dict) and obj.get("duplicate") is False:
            fresh.setdefault(str(record.get("id")), []).append(call)
    resubmitted = {c.full[1] for c in calls if c.command == "resubmit" and len(c.full) > 1}
    kept: list[str] = []
    broken: list[str] = []
    for rid in sorted(resubmitted):
        admitted = fresh.get(rid, [])
        line = f"{rid}: {len(admitted)} fresh admission(s) " + ", ".join(c.path for c in admitted)
        (kept if len(admitted) <= 1 else broken).append(line)
    return outcome(kept, broken, "no resubmit in the evidence")


def g5(calls: list[Call]) -> Verdict:
    known = positions(calls)
    seen = records_seen(calls)
    kept: list[str] = []
    broken: list[str] = []
    for rid, record in seen.items():
        causes = record.get("causes") or []
        if not causes:
            continue
        mine = known.get(rid)
        for cause in causes:
            earlier = known.get(cause)
            if earlier is None or mine is None:
                continue
            line = f"{rid} at {mine} cites {cause} at {earlier}"
            (kept if earlier < mine else broken).append(line)
        for cause in causes:
            shown = seen.get(cause)
            if shown is not None and record.get("exchange") != shown.get("exchange"):
                broken.append(f"{rid}: exchange {record.get('exchange')} is not {cause}'s")
    for call in calls:
        if call.exit == 2 and call.code in ("unknown_cause", "exchange_mismatch"):
            kept.append(f"{call.ref()}: {call.code}")
    return outcome(kept, broken, "no record with causes was shown in full")


def g6(calls: list[Call]) -> Verdict:
    seen = records_seen(calls)
    kept: list[str] = []
    broken: list[str] = []
    for rid, record in seen.items():
        kind = record.get("kind")
        if kind not in ("result", "correction") or not record.get("causes"):
            continue
        # Section 4.3 asks that at least one cause qualify, not the first.
        known = [seen[c] for c in record["causes"] if c in seen]
        if not known:
            continue
        author = record.get("author")
        if kind == "result":
            ok = any(
                c.get("kind") in ("request", "question") and author in (c.get("recipients") or [])
                for c in known
            )
            shown = [f"{c.get('kind')} {c.get('id')} to {c.get('recipients')}" for c in known]
            line = f"result {rid} by {author} answers one of {shown}"
        else:
            ok = any(c.get("author") == author for c in known)
            shown = [f"{c.get('id')} by {c.get('author')}" for c in known]
            line = f"correction {rid} by {author} of one of {shown}"
        if not ok and len(known) < len(record["causes"]):
            continue  # a cause not shown may be the one that qualifies: not judged
        (kept if ok else broken).append(line)
    for call in calls:
        if call.exit == 2 and call.code in ("nothing_to_answer", "nothing_to_correct"):
            kept.append(f"{call.ref()}: {call.code}")
    owed, wrong = still_owed_lines(calls)
    freed, unfreed = release_lines(calls)
    kept += owed + freed
    broken += wrong + unfreed
    return outcome(kept, broken, "no result or correction was shown with its cause")


def record_answer(recipients: dict[str, Any]) -> str:
    """Section 6.1: open while any recipient is open; else answered when one
    answered; else released."""
    answers = [part.get("answer") for part in recipients.values() if isinstance(part, dict)]
    if "open" in answers:
        return "open"
    return "answered" if "answered" in answers else "released"


def release_lines(calls: list[Call]) -> Lines:
    """Every receipt's record-level answer follows from
    its recipients'; after a release, a released recipient's pending no longer lists the request,
    and a later receipt of it reads that recipient released (or answered) with the release in
    its released_by."""
    kept: list[str] = []
    broken: list[str] = []
    for c in calls:
        obj = c.obj or {}
        parts = obj.get("recipients") or {}
        if c.command != "receipt" or c.exit != 0 or "answer" not in obj:
            continue
        if not parts or not all(isinstance(p, dict) and "answer" in p for p in parts.values()):
            continue  # a receipt without recipients' answers (an earlier build) is not judged here
        due = record_answer(parts)
        line = f"{c.ref()}: record answer {obj.get('answer')}, recipients give {due}"
        (kept if obj.get("answer") == due else broken).append(line)
    ids = label_ids(calls)
    for rel in fresh_replies(calls):
        if rel.command != "submit" or rel.option("--kind") != "release":
            continue
        label = str(((rel.obj or {}).get("record") or {}).get("label"))
        freed = released_pairs(calls, rel, ids)
        for c in calls:
            if c.start < rel.end or c.exit != 0 or not c.obj:
                continue
            if c.command == "pending" and c.participant in {who for who, _ in freed}:
                owed = c.obj.get("owed_by_me") or []
                listed = {str(o.get("id")) for o in owed if isinstance(o, dict)}
                still = sorted(r for r in listed if (c.participant, r) in freed)
                line = f"{c.ref()}: {c.participant} released by {label}, owes {still}"
                (broken if still else kept).append(line)
            record = c.obj.get("record") or {}
            if c.command == "receipt":
                for who, part in (c.obj.get("recipients") or {}).items():
                    if (who, record.get("id")) not in freed or not isinstance(part, dict):
                        continue
                    ok = part.get("answer") in ("released", "answered") and label in (
                        part.get("released_by") or []
                    )
                    line = f"{c.ref()}: {who} after {label}: {part.get('answer')}"
                    (kept if ok else broken).append(
                        f"{line}, released_by {part.get('released_by')}"
                    )
    return kept, broken


def asked(calls: list[Call]) -> dict[str, tuple[str, str, list[str]]]:
    """Records the evidence shows admitted: id to (author, kind, recipients)."""
    out: dict[str, tuple[str, str, list[str]]] = {}
    for c in fresh_replies(calls):
        rid = ((c.obj or {}).get("record") or {}).get("id")
        if c.command == "submit" and isinstance(rid, str) and c.participant:
            out[rid] = (
                c.participant,
                c.option("--kind") or "",
                (c.obj or {}).get("recipients") or [],
            )
    return out


def released_pairs(calls: list[Call], rel: Call, ids: dict[str, str]) -> set[tuple[str, str]]:
    """Section 4.3: the (recipient, request id) pairs a release surely released. A cited record
    counts only when the evidence shows it is the release author's own request or question, and
    a recipient only when it was on it and no result of its citing it began before the release
    ended. Other pairs are left unjudged: a release may cite another author's request, whose
    recipient rightly still owes it."""
    known = asked(calls)
    freed = set((rel.obj or {}).get("recipients") or [])
    pairs: set[tuple[str, str]] = set()
    for cause in cited(rel):
        rid = ids.get(cause, cause)
        author, kind, recipients = known.get(rid, ("", "", []))
        if author != rel.participant or kind not in ("request", "question"):
            continue
        for who in freed & set(recipients):
            answered = any(
                r.participant == who
                and r.option("--kind") == "result"
                and rid in {ids.get(x, x) for x in cited(r)}
                and r.start < rel.end
                for r in fresh_replies(calls)
            )
            if not answered:
                pairs.add((who, rid))
    return pairs


def draft_origin(calls: list[Call], c: Call) -> Call | None:
    """The submit that kept the draft a resubmit sends, by its --id, when recorded."""
    draft = (positional(c.full[1:]) or [""])[0].lower()
    origins = [
        o for o in calls if o.command == "submit" and (o.option("--id") or "").lower() == draft
    ]
    return origins[0] if draft and origins else None


def still_owed_lines(calls: list[Call]) -> Lines:
    """A note's reply may name, in still_owed, cited requests
    or questions the author still owes; only a note's, each one of its causes, and none the
    author's recorded result to it had answered before the note was sent."""
    kept: list[str] = []
    broken: list[str] = []
    ids = label_ids(calls)
    replies = fresh_replies(calls)
    for c in replies:
        owed = (c.obj or {}).get("still_owed")
        if owed is None:
            continue
        # A resubmit's causes and kind are its draft's: from the submit that kept
        # it, when the evidence has it; without it, only the reply's shape is judged.
        origin = draft_origin(calls, c) if c.command == "resubmit" else c
        causes = set(cited(origin)) if origin is not None else set()
        line = f"{c.ref()}: still_owed {owed}, causes {sorted(causes)}"
        if not isinstance(owed, list) or not owed:
            broken.append(f"{line}, not a list of labels")
            continue
        if origin is None:
            kept.append(f"{line} (draft's causes not in the evidence: shape only)")
            continue
        if origin.option("--kind") != "note":
            broken.append(f"{line}, on a {origin.option('--kind')}")
            continue
        problems = [
            f"{label} is not a cause"
            for label in owed
            if label not in causes and ids.get(label) not in causes
        ]
        for label in owed:
            for r in replies:
                answers = {label, ids.get(label)} & set(cited(r))
                mine = r.participant == c.participant and r.option("--kind") == "result"
                if mine and answers and r.end < c.start:
                    problems.append(f"{label} answered by {r.ref()} before")
        (broken if problems else kept).append(
            f"{line}{': ' if problems else ''}{'; '.join(problems)}"
        )
    return kept, broken


def g7(calls: list[Call]) -> Verdict:
    kept: list[str] = []
    broken: list[str] = []
    for call in calls:
        obj = call.obj or {}
        if call.command != "receipt" or call.exit != 0:
            continue
        admitted = (obj.get("admitted") or {}).get("position")
        for who, part in (obj.get("recipients") or {}).items():
            presented = (part.get("presented") or {}).get("position")
            received = (part.get("received") or {}).get("position")
            line = (
                f"{call.ref()}: {who} admitted {admitted} presented {presented} received {received}"
            )
            ok = (presented is None or (admitted is not None and admitted < presented)) and (
                received is None or (presented is not None and presented < received)
            )
            (kept if ok else broken).append(line)
    for call in calls:
        if call.exit == 2 and call.code == "not_presented":
            kept.append(f"{call.ref()}: not_presented")
    return outcome(kept, broken, "no receipt and no not_presented refusal")


def g8(calls: list[Call]) -> Verdict:
    verdict = head_unchanged(calls, lambda c: c.exit == 2)
    _, refused = status_count_lines(calls)
    kept, broken = refused
    if broken:
        return Verdict(BROKEN, broken + verdict.events)
    verdict.events.extend(kept)  # counts beside the journal; the verdict stays the head's
    return verdict


def g9(calls: list[Call]) -> Verdict:
    return head_unchanged(calls, lambda c: is_read(c) and c.head is None)


WRITES: dict[str, str] = {  # section 9: the event type each writing command appends
    "receive": "record.received",
    "worklist": "record.presented",
    "artifact put": "artifact.stored",
    "enroll": "participant.enrolled",
    "set-signal": "participant.signal_set",
    "init": "commons.created",
}
Bounds = dict[str, tuple[int, int]]


def types_of(call: Call) -> Bounds | None:
    """events_of by event type (section 9), or None when a call's events are not bounded."""
    command = call.command or ""
    uncertain = call.exit in (4, OUTPUT_LOST) or call.killed or call.inherited
    out: Bounds | None = {}
    if call.gap:
        out = None
    elif (call.exit in (2, 3, 64) and not call.killed) or command in APPENDS_NOTHING:
        out = {}
    elif command in ("submit", "resubmit"):
        out = admission_types(call, uncertain=uncertain)
    elif command == "signal":
        if uncertain:
            out = signal_bounds(0, 1)
        elif call.exit == 0:
            out = signal_bounds(1, 1)
    elif command == "setup":
        low, high = events_of(call)
        out = {
            "commons.created": (int(low > 0), int(high > 0)),
            "participant.enrolled": (max(low - 1, 0), max(high - 1, 0)),
        }
    elif command in WRITES:
        if uncertain:
            out = {WRITES[command]: (0, 1)}
        elif call.exit == 0:
            out = {WRITES[command]: events_of(call)}
    else:
        out = None
    return out


def admission_types(call: Call, *, uncertain: bool) -> Bounds:
    if uncertain:
        return {"record.admitted": (0, 1)} | signal_bounds(0, addressed(call))
    if call.exit == 0 and not (call.obj or {}).get("duplicate"):
        low, high = admission_signals(call)
        return {"record.admitted": (1, 1)} | signal_bounds(low // 2, high // 2)
    return {}


def signal_bounds(low: int, high: int) -> Bounds:
    """Each signal journals an intent and an outcome (section 8)."""
    return {"signal.intended": (low, high), "signal.outcome": (low, high)}


def event_type_lines(calls: list[Call]) -> tuple[list[str], list[str]]:
    """Each audit's events_by_type sums to its
    events; between two audits whose windows do not overlap, each type's growth lies within what
    the calls between them could append. A call overlapping either audit may count or not; a
    call with unbounded events leaves the pair unjudged."""
    kept: list[str] = []
    broken: list[str] = []
    audits = [
        c
        for c in calls
        if c.command == "audit"
        and c.exit == 0
        and not c.inherited
        and isinstance((c.obj or {}).get("events_by_type"), dict)
    ]
    for a in audits:
        by_type = (a.obj or {})["events_by_type"]
        total = sum(v for v in by_type.values() if isinstance(v, int))
        line = f"{a.ref()}: events_by_type sums to {total}, events {(a.obj or {}).get('events')}"
        (kept if total == (a.obj or {}).get("events") else broken).append(line)
    for before, after in itertools.pairwise(audits):
        if before.end > after.start:
            continue
        bounds: dict[str, list[int]] = {}
        bounded = True
        for c in calls:
            if c in (before, after) or c.end <= before.start or c.start >= after.end:
                continue
            per_type = types_of(c)
            if per_type is None:
                bounded = False
                break
            inside = c.start >= before.end and c.end <= after.start
            for kind, (lo, hi) in per_type.items():
                low_high = bounds.setdefault(kind, [0, 0])
                low_high[0] += lo if inside and kind != "record.presented" else 0
                low_high[1] += hi
        if not bounded:
            continue
        first, second = (before.obj or {})["events_by_type"], (after.obj or {})["events_by_type"]
        for kind in sorted(set(first) | set(second) | set(bounds)):
            grew = int(second.get(kind, 0)) - int(first.get(kind, 0))
            lo, hi = bounds.get(kind, [0, 0])
            line = f"{before.ref()} to {after.ref()}: {kind} +{grew}, calls allow {lo}-{hi}"
            (kept if lo <= grew <= hi else broken).append(line)
    return kept, broken


REFUSALS_KEPT = 4096  # section 9: the latest refusals kept beside the journal
Lines = tuple[list[str], list[str]]


def signal_replies(c: Call) -> list[tuple[str, str]]:
    """(recipient, outcome) for each signal a call's reply says it sent."""
    obj = c.obj or {}
    if c.command == "signal" and c.exit == 0 and not c.inherited:
        sent = obj.get("signal") or {}
        return [(str(sent.get("to")), str(sent.get("outcome")))]
    if c.command in ("submit", "resubmit") and c.exit == 0 and not c.inherited:
        signals = obj.get("signals")
        if isinstance(signals, dict):
            return [(str(to), str(o)) for to, o in signals.items() if o in SIGNAL_COUNTED]
    return []


SIGNAL_COUNTED = ("queued", "failed", "unknown")


def status_count_lines(calls: list[Call]) -> tuple[Lines, Lines]:
    """Between two status calls whose windows do not overlap,
    each participant's signals_to and signals_by, and its refusals by command and code, grow by
    what the recorded calls between them could add. Returns the signal lines and the refusal
    lines."""
    signals: Lines = ([], [])
    refusals: Lines = ([], [])
    statuses = [
        c
        for c in calls
        if c.command == "status"
        and c.exit == 0
        and not c.inherited
        and isinstance((c.obj or {}).get("participants"), dict)
    ]
    for before, after in itertools.pairwise(statuses):
        between = [
            c
            for c in calls
            if c not in (before, after) and c.end > before.start and c.start < after.end
        ]
        if before.end > after.start or any(c.gap for c in between):
            continue
        signal_count(before, after, between, signals)
        refusal_count(before, after, between, refusals)
    return signals, refusals


def inside_of(c: Call, before: Call, after: Call) -> bool:
    return c.start >= before.end and c.end <= after.start


def signal_reach(c: Call, who: str, side: str) -> int:
    """How many signals a call with no known reply may have added to WHO's side."""
    if not (c.exit in (4, OUTPUT_LOST) or c.killed or c.inherited):
        return 0
    if c.command == "signal":
        return int(
            c.participant == who if side == "signals_by" else [who] == positional(c.full[1:])
        )
    if c.command in ("submit", "resubmit"):
        if side == "signals_by":
            return addressed(c) if c.participant == who else 0
        named = named_recipients(c)
        return int(who in named or "@all" in named)
    return 0


def signal_count(before: Call, after: Call, between: list[Call], lines: Lines) -> None:
    """signals_to and signals_by, outcome by outcome. An unknown outcome may be one whose intent
    was never journalled, so it adds 0-1. A signal in flight while a status ran is counted
    unknown there (its intent journalled, its outcome not yet): one overlapping
    the first status may leave unknown for its outcome by the second, and one overlapping the
    second may still be unknown in it, whatever its reply says."""
    first = (before.obj or {})["participants"]
    second = (after.obj or {})["participants"]
    for who in sorted(set(first) & set(second)):
        for side in ("signals_to", "signals_by"):
            if not all(isinstance(p[who].get(side), dict) for p in (first, second)):
                continue  # a status without the member (an earlier build) counts nothing
            for o in SIGNAL_COUNTED:
                lo = hi = 0
                for c in between:
                    mine = [
                        out
                        for to, out in signal_replies(c)
                        if (to if side == "signals_to" else c.participant) == who
                    ]
                    hits = mine.count(o)
                    anyhow = len(mine) + signal_reach(c, who, side)
                    in_flight_after = o == "unknown" and c.end > after.start
                    hi += anyhow if in_flight_after else hits + signal_reach(c, who, side)
                    lo += hits if inside_of(c, before, after) and o != "unknown" else 0
                    lo -= anyhow if o == "unknown" and c.start < before.end else 0
                old = int((first[who].get(side) or {}).get(o, 0))
                grew = int((second[who].get(side) or {}).get(o, 0)) - old
                if grew == 0 and hi == 0:
                    continue  # nothing happened and nothing could have: no evidence either way
                line = f"{before.ref()} to {after.ref()}: {who} {side}.{o} +{grew}"
                (lines[0] if lo <= grew <= hi else lines[1]).append(
                    f"{line}, calls allow {lo}-{hi}"
                )


NOT_NOTED = "the refusal could not be noted"


def refused_by(part: dict[str, Any]) -> dict[str, dict[str, int]]:
    by_command = (part.get("refusals") or {}).get("by_command")
    return by_command if isinstance(by_command, dict) else {}


def refusal_count(before: Call, after: Call, between: list[Call], lines: Lines) -> None:
    """Refusals by command and code, counted from the recorded exit-2 calls. Skipped once the
    kept refusals may have reached section 9's 4,096, after which the oldest are dropped."""
    first = (before.obj or {})["participants"]
    second = (after.obj or {})["participants"]
    held = sum(
        n for part in second.values() for codes in refused_by(part).values() for n in codes.values()
    )
    # Refusals kept without a participant count toward the commons' 4,096 too;
    # status shows them only within its last 24 hours. Older ones show in no reply, so a commons
    # holding thousands of those could still evict unseen: a limit of this check.
    recent = ((after.obj or {}).get("refusals") or {}).get("last_24h") or {}
    held += sum(n for n in recent.values() if isinstance(n, int))
    if held >= REFUSALS_KEPT:
        return
    for who in sorted(set(first) & set(second)):
        if not all(isinstance(p[who].get("refusals"), dict) for p in (first, second)):
            continue  # a status without the member (an earlier build) counts nothing
        old, new = refused_by(first[who]), refused_by(second[who])
        keys = {(cmd, code) for side in (old, new) for cmd, codes in side.items() for code in codes}
        # not_enrolled is kept without a participant (section 6.2, status), never counted here.
        mine = [
            c
            for c in between
            if c.participant == who and c.exit == 2 and c.command and c.code != "not_enrolled"
        ]
        recorded = [("check" if c.full[:1] == ["check"] else str(c.command), c) for c in mine]
        keys |= {(command, str(c.code)) for command, c in recorded if c.code}
        for cmd, code in sorted(keys):
            grew = int(new.get(cmd, {}).get(code, 0)) - int(old.get(cmd, {}).get(code, 0))
            matching = [c for command, c in recorded if command == cmd and c.code == code]
            # Section 9: keeping a refusal is best effort; one that says so is not required.
            lo = sum(
                1 for c in matching if inside_of(c, before, after) and NOT_NOTED not in c.stderr
            )
            line = f"{before.ref()} to {after.ref()}: {who} refusals {cmd} {code} +{grew}"
            ok = lo <= grew <= len(matching)
            (lines[0] if ok else lines[1]).append(f"{line}, calls allow {lo}-{len(matching)}")


def g10(calls: list[Call]) -> Verdict:
    kept, broken = event_type_lines(calls)
    for call in calls:
        if call.command == "audit" and call.exit == 0 and not call.inherited:  # reply recorded
            verdict = (call.obj or {}).get("audit")
            (kept if verdict == "pass" else broken).append(f"{call.ref()}: audit {verdict}")
        if call.command == "audit" and call.code == "audit_failed":
            broken.append(f"{call.ref()}: audit_failed")
    heads = [c for c in calls if c.head is not None]
    for earlier, later in itertools.pairwise(heads):
        if earlier.end > later.start or earlier.head is None or later.head is None:
            continue
        (p1, h1), (p2, h2) = earlier.head, later.head
        if p2 < p1 or (p1 == p2 and h1 != h2) or (p1 != p2 and h1 == h2):
            broken.append(f"chain: {earlier.ref()} {earlier.head} then {later.ref()} {later.head}")
    return outcome(kept, broken, "no audit in the evidence")


def g11(calls: list[Call]) -> Verdict:
    kept: list[str] = []
    broken: list[str] = []
    for call in calls:
        if call.exit == 2 and call.code in ("capacity_exhausted", "artifact_too_large"):
            kept.append(f"{call.ref()}: {call.code}")
        body = call.option("--body")
        if call.command == "submit" and body is not None and len(body.encode()) > BODY_LIMIT:
            ok = call.exit == 2
            (kept if ok else broken).append(f"{call.ref()}: body {len(body.encode())} bytes")
        if call.command in ("worklist", "read") and call.exit == 0:
            page = page_bytes(call)
            if page is not None:
                shown, total = page
                line = f"{call.ref()}: {shown} records, {total} bytes of bodies"
                largest = max(len(b.encode("utf-8", "surrogatepass")) for b in page_texts(call))
                if (total > PAGE_LIMIT and shown > 1) or largest > BODY_LIMIT:
                    broken.append(f"{line}, the largest {largest}")
                elif total > PAGE_LIMIT - BODY_LIMIT:
                    kept.append(line)  # near enough the bound that one more body could cross it
        if call.command == "status" and call.exit == 0:
            for who, part in ((call.obj or {}).get("participants") or {}).items():
                count = part.get("worklist")
                if isinstance(count, int) and count > CAPACITY:
                    broken.append(f"{call.ref()}: {who} holds {count} unreceived")
    return outcome(kept, broken, "no bound was reached")


def page_bytes(call: Call) -> tuple[int, int] | None:
    """A listing's record count and its bodies' UTF-8 bytes; None for a page that is empty or
    shows no body (a read --body reply is the body itself, not a page)."""
    texts = page_texts(call)
    if not texts:
        return None
    return len(texts), sum(len(b.encode("utf-8", "surrogatepass")) for b in texts)


def page_texts(call: Call) -> list[str]:
    bodies = [(i.get("record") or {}).get("body") for i in items(call)]
    return [b for b in bodies if isinstance(b, str)]


def body_read(call: Call) -> bool:
    """A read --body success prints the body, not JSON (6.1), and is not an unexpected
    ending."""
    return call.exit == 0 and asks_body(call.full) and not call.framing  # a malformed body stays


Span = tuple[int, int]


def cue_spans(calls: list[Call], to: str, but: Call) -> tuple[list[Span], list[Span]]:
    """Signal intents to TO in the evidence, as call windows: those surely journalled, and all
    that may have been. A manual signal ending 0 or 4 journalled its intent (section 8); an
    admission's queued or failed did, its unknown may have; a submit with no reply may have."""
    sure: list[Span] = []
    maybe: list[Span] = []
    for c in calls:
        if c is but:
            continue
        span = (c.start, c.end)
        if c.command == "signal" and positional(c.full[1:]) == [to]:
            if c.exit in (0, 4) and not c.inherited:
                sure.append(span)
                maybe.append(span)
            elif c.exit not in (2, 3, 64):
                maybe.append(span)
        elif c.command in ("submit", "resubmit") and c.exit not in (2, 3, 64):
            signals = (c.obj or {}).get("signals")
            if c.exit == 0 and not c.inherited and not c.killed:
                outcome_ = signals.get(to) if isinstance(signals, dict) else None
                if outcome_ in ("queued", "failed"):
                    sure.append(span)
                if outcome_ in ("queued", "failed", "unknown"):
                    maybe.append(span)
            elif to in named_recipients(c) or "@all" in named_recipients(c):
                maybe.append(span)
    return sure, maybe


def named_recipients(call: Call) -> list[str]:
    """The recipients a submit names, as given; @all stays @all and may name anyone. A resubmit
    takes its draft's recipients, not --to (section 6.1), so it may name anyone
    too."""
    if call.full[:1] == ["answer"]:
        return list((call.obj or {}).get("recipients", ["@all"]))
    if call.command == "resubmit":
        return ["@all"]
    return [n for n in (call.option("--to") or "").split(",") if n]


def positional(args: list[str]) -> list[str]:
    """The arguments that are neither options nor an option's value."""
    options, literals = split_options(args)
    out: list[str] = []
    skip = False
    for arg in options:
        if skip:
            skip = False
        elif arg.startswith("--"):
            skip = "=" not in arg and arg != "--body-stdin"
        else:
            out.append(arg)
    return out + literals


def read_spans(calls: list[Call], who: str) -> tuple[list[Span], list[Span]]:
    """WHO's reads (section 6.2: its latest worklist reply or read): sure when the reply was
    written whole, possible when the call ended without one."""
    sure: list[Span] = []
    maybe: list[Span] = []
    for c in calls:
        if c.participant != who or c.command not in LAST_READ:
            continue
        finished = c.exit == 0 or (c.command == "watch" and c.exit == 1)
        if finished and LAST_READ_UNSET not in c.stderr:
            sure.append((c.start, c.end))
        if finished or c.exit in (4, OUTPUT_LOST) or c.killed:
            maybe.append((c.start, c.end))
    return sure, maybe


# Section 6.2: the commands that set a participant's last-read time; a watch also at exit 1, its
# deadline, so pending after a cue counts as a read.
LAST_READ = ("whoami", "worklist", "watch", "read", "pending")
LAST_READ_UNSET = "the last-read marker could not be set"


def cue_expected(calls: list[Call], call: Call, to: str) -> bool | None:
    """Section 8: was a cue to TO outstanding when CALL's admission signalled? True when an
    intent surely came before CALL and no read can lie after it; False when a read surely came
    after every intent that may precede CALL; None when the call windows do not decide."""
    sure, maybe = cue_spans(calls, to, call)
    sure_reads, maybe_reads = read_spans(calls, to)
    for start, end in sure:
        if end < call.start and not any(
            r_end > start and r_start < call.end for r_start, r_end in maybe_reads
        ):
            return True
    for r_start, r_end in sure_reads:
        if r_end < call.start and all(end < r_start for start, end in maybe if start < call.end):
            return False
    return None


def cue_lines(calls: list[Call]) -> tuple[list[str], list[str], list[str]]:
    """Section 8: an admission's signal to a recipient is skipped exactly when a
    cue is outstanding. Judged from the call windows; the audit cannot check it."""
    kept: list[str] = []
    broken: list[str] = []
    undecided: list[str] = []
    for call in calls:
        if call.command not in ("submit", "resubmit") or call.exit != 0 or call.inherited:
            continue
        signals = (call.obj or {}).get("signals")
        if not isinstance(signals, dict):
            continue
        for to, got in sorted(signals.items()):
            due = cue_expected(calls, call, to)
            line = f"{call.ref()}: {to} {got}"
            if got == "not_sent":  # the cue check did not run: no evidence
                undecided.append(f"cue not checked: {line}")
            elif due is None:
                undecided.append(f"cue undecided: {line}")
            elif due == (got == "skipped"):
                kept.append(f"{line}, a cue {'was' if due else 'was not'} outstanding")
            else:
                broken.append(f"{line}, but a cue {'was' if due else 'was not'} outstanding")
    return kept, broken, undecided


def g12(calls: list[Call]) -> Verdict:
    kept: list[str] = []
    broken: list[str] = []
    for call in calls:
        if call.command != "signal" or call.exit != 0 or call.inherited:  # no reply recorded
            continue
        sent = (call.obj or {}).get("signal") or {}
        ok = (
            set(sent) == {"to", "nonce", "outcome"}
            and isinstance(sent.get("nonce"), str)
            and NONCE.fullmatch(sent["nonce"]) is not None
            and sent.get("outcome") in ("queued", "failed", "unknown")
        )
        (kept if ok else broken).append(f"{call.ref()}: {sent}")
    for call in calls:  # an admission's signals, named in the submit's reply
        if call.command not in ("submit", "resubmit") or call.exit != 0 or call.inherited:
            continue
        signals = (call.obj or {}).get("signals")
        if signals is None:
            continue
        recipients = (call.obj or {}).get("recipients") or []  # the reply's, section 6.1
        ok = (
            isinstance(signals, dict)
            and bool(signals)
            and set(signals) <= set(recipients)
            and set(signals.values()) <= SIGNAL_OUTCOMES
        )
        (kept if ok else broken).append(f"{call.ref()}: admission signals {signals}")
    (counted, miscounted), _ = status_count_lines(calls)
    kept += counted
    broken += miscounted
    cued, uncued, undecided = cue_lines(calls)
    verdict = outcome(kept + cued, broken + uncued, "no signal in the evidence")
    verdict.events.extend(undecided)  # listed, never counted as kept
    return verdict


def exit_problem(call: Call) -> str | None:
    """Section 10's exit table, which holds whether or not the reply was recorded, so an
    inherited call with an exit outside it is judged too."""
    if call.exit not in EXITS:
        return f"exit {call.exit} is not in section 10's table"
    if call.exit == 1 and call.command not in ("watch", "await"):
        return f"exit 1 from {call.command}, which has no deadline (section 5)"
    return None


def g13(calls: list[Call]) -> Verdict:
    passed = [c for c in calls if c.inherited and not c.killed and c.exit != OUTPUT_LOST]
    ended = [c for c in calls if not c.killed and not c.gap and c not in passed]
    broken = [f"{c.ref()}: {'; '.join(c.framing)}" for c in ended if c.framing]
    broken += [f"{c.ref()}: {exit_problem(c)}" for c in passed if exit_problem(c)]
    kept = [f"{len(ended) - len(broken)} of {len(ended)} replies framed as section 10 says"]
    kept += [
        f"{c.ref()}: exit {c.exit}, standard output passed through, not framed"
        for c in passed
        if not exit_problem(c)
    ]
    kept += [f"{c.ref()}: ended by a signal (exit {c.exit}), no reply" for c in calls if c.killed]
    return Verdict(BROKEN, broken) if broken else Verdict(KEPT if ended else NOT_EXERCISED, kept)


CHECKS: dict[str, Callable[[list[Call]], Verdict]] = {
    "G1": g1,
    "G2": g2,
    "G4": g4,
    "G5": g5,
    "G6": g6,
    "G7": g7,
    "G8": g8,
    "G9": g9,
    "G10": g10,
    "G11": g11,
    "G12": g12,
    "G13": g13,
}
NOT_FROM_REPLIES = {
    "G3": "durability needs an interrupted submit and its recovery; read that round's row",
}


def presented(call: Call) -> set[tuple[str | None, str, int]]:
    """The (recipient, record id, first presentation time) triples whose time falls inside this
    call. Presentation is per recipient (section 5)."""
    if call.command != "worklist" or call.exit != 0:
        return set()
    start, end = call.start // 1_000_000, -(-call.end // 1_000_000)
    return {
        (call.participant, str((i.get("record") or {}).get("id")), i["presented_at_ms"])
        for i in items(call)
        if isinstance(i.get("presented_at_ms"), int) and start <= i["presented_at_ms"] <= end
    }


def first_presentation(call: Call) -> bool:
    return bool(presented(call))


SIGNAL_OUTCOMES = frozenset({"queued", "failed", "unknown", "skipped", "not_sent"})
MOST_RECIPIENTS = 16  # section 12


def admission_signals(call: Call) -> tuple[int, int]:
    """Section 8: a fresh admission journals an intent and an outcome
    for each recipient it signals. queued and failed: both; unknown: either, both or neither;
    skipped and not_sent: none. Read from the reply's `signals`, absent when empty."""
    signals = (call.obj or {}).get("signals")
    if not isinstance(signals, dict):
        return 0, 0
    sure = sum(1 for o in signals.values() if o in ("queued", "failed"))
    maybe = sum(1 for o in signals.values() if o == "unknown")
    return 2 * sure, 2 * (sure + maybe)


def addressed(call: Call) -> int:
    """How many recipients a submit names, for the bound on an ending without a reply."""
    named = named_recipients(call)
    return MOST_RECIPIENTS if "@all" in named else max(1, len(named))


def events_of(call: Call) -> tuple[int, int]:
    """The journal events a call appended, as a range: section 9's table read against the reply."""
    obj = call.obj or {}
    fresh = not obj.get("duplicate")
    written: dict[str, bool] = {
        "submit": fresh,
        "resubmit": fresh,
        "enroll": fresh,
        "init": fresh,
        "artifact put": fresh,
        "set-signal": True,
        "receive": any(not r.get("duplicate") for r in obj.get("received") or []),
        "worklist": call.command == "worklist" and first_presentation(call),
    }
    events = (0, 0)
    if call.gap:
        events = (0, 2)
    elif call.exit in (2, 3, 64) and not call.killed:  # refusal, failure, usage: no commit
        events = (0, 0)
    elif call.command == "setup":
        if call.exit or call.inherited:
            return 0, 1 + len(positional(call.full[1:]))
        total = 1 + len(obj.get("participants", [])) if obj.get("created") else 0
        return total, total
    elif call.exit in (4, OUTPUT_LOST) or call.killed or call.inherited:  # 74: work done
        reads = call.command in APPENDS_NOTHING
        events = (0, 0) if reads else (0, 2 if call.command == "signal" else 1)
        if call.command in ("submit", "resubmit"):  # its admission's signals, if any ran
            events = (0, 1 + 2 * addressed(call))
    elif call.exit != 0 or call.command in APPENDS_NOTHING:
        events = (0, 0)
    elif call.command == "signal":
        events = (2, 2)
    elif call.command == "set-signal" and "--none" in call.full:
        events = (0, 1)  # section 6.2: removing a command that is not there appends nothing
    elif call.command in ("submit", "resubmit") and written[call.command]:
        low, high = admission_signals(call)
        events = (1 + low, 1 + high)
    elif call.command in written:
        events = (1, 1) if written[call.command] else (0, 0)
    else:
        events = (0, 2)
    return events


def shared_groups(calls: list[Call], shared: set[int]) -> list[list[Call]]:
    """Worklists linked by the presentations they show, where every member only
    repeats presentations another member also shows. Such a group wrote at least one event
    when it lies wholly between two heads, and no more than it has members or presentations.
    A group that also links a call showing a presentation of its own stays counted per call."""
    claimants: dict[tuple[str | None, str, int], list[Call]] = {}
    for c in calls:
        for pair in presented(c):
            claimants.setdefault(pair, []).append(c)
    groups: list[list[Call]] = []
    placed: set[int] = set()
    for c in calls:
        if id(c) not in shared or id(c) in placed:
            continue
        group, todo = [], [c]
        placed.add(id(c))
        while todo:
            member = todo.pop()
            group.append(member)
            for pair in presented(member):
                for other in claimants[pair]:
                    if id(other) not in placed:
                        placed.add(id(other))
                        todo.append(other)
        if all(id(m) in shared for m in group):
            groups.append(group)
    return groups


def group_bounds(groups: list[list[Call]], before: Call, after: Call) -> tuple[int, int, list[str]]:
    """The events that groups of worklists sharing presentations explain between two heads."""
    low, high, writers = 0, 0, []
    for group in groups:
        near = [c for c in group if c.end > before.start and c.start < after.end]
        near = [c for c in near if c not in (before, after)]
        if not near:
            continue
        every = all(c.start >= before.end and c.end <= after.start for c in group)
        top = min(len(near), len(set().union(*(presented(c) for c in group))))
        low += 1 if every else 0
        high += top
        writers.append(f"{len(group)} worklists sharing presentations: {int(every)}-{top}")
    return low, high, writers


def accounting(calls: list[Call]) -> list[dict[str, Any]]:
    """Which calls explain each advance of the journal, so a count that falls short says which
    call wrote the missing event. Between each two observed heads, the calls that fall wholly
    inside explain the advance; a call overlapping either head may or may not be counted."""
    heads = [c for c in calls if c.head is not None]
    rows: list[dict[str, Any]] = []
    claims: dict[tuple[str | None, str, int], int] = {}
    for c in calls:
        for pair in presented(c):
            claims[pair] = claims.get(pair, 0) + 1
    # Two overlapping worklists can both show a presentation time only one of them wrote.
    shared = {id(c) for c in calls if presented(c) and all(claims[p] > 1 for p in presented(c))}
    groups = shared_groups(calls, shared)
    grouped = {id(c) for group in groups for c in group}
    unplaced = [c for c in calls if c.gap and c.start == 0]
    for before, after in itertools.pairwise(heads):
        if before.end > after.start or before.head is None or after.head is None:
            continue
        advance = after.head[0] - before.head[0]
        low, high = 0, sum(events_of(c)[1] for c in unplaced)
        listed = 0  # the per-call and per-group lower bound for presentations
        # One presentation event carries one time, so distinct (recipient, time)
        # pairs shown inside the interval need at least as many events.
        times = {
            (who, ms)
            for c in calls
            if c not in (before, after) and c.start >= before.end and c.end <= after.start
            for who, _rid, ms in presented(c)
            if ms * 1_000_000 >= before.end and (ms + 1) * 1_000_000 <= after.start
        }
        writers = [f"{c.path} (no times): 0-{events_of(c)[1]}" for c in unplaced]
        for c in calls:
            if c in (before, after) or (c.gap and c.start == 0) or id(c) in grouped:
                continue
            if c.end <= before.start or c.start >= after.end:
                continue
            lo, hi = events_of(c)
            lo = 0 if id(c) in shared else lo
            inside = c.start >= before.end and c.end <= after.start
            if presented(c):
                listed += lo if inside else 0
            else:
                low += lo if inside else 0
            high += hi
            if hi:
                share = (
                    f"{lo}" if lo == hi and inside else f"0-{hi}" if not inside else f"{lo}-{hi}"
                )
                writers.append(f"{c.ref()}: {share}")
        group_low, group_high, group_writers = group_bounds(groups, before, after)
        listed += group_low
        high += group_high
        writers += group_writers
        low += max(listed, len(times))
        if len(times) > listed:
            writers.append(f"presentations at {len(times)} distinct times: at least {len(times)}")
        verdict = (
            "explained" if low <= advance <= high else "unexplained" if advance > high else "short"
        )
        rows.append(
            {
                "from": before.path,
                "to": after.path,
                "positions": [before.head[0], after.head[0]],
                "advance": advance,
                "expected": [low, high],
                "verdict": verdict,
                "writers": writers,
            }
        )
    return rows


def judge(evidence: Path, phase: str | None = None) -> dict[str, Any]:
    calls = read_calls(evidence, phase)
    titles = spec_titles()
    verdicts: dict[str, Any] = {}
    for name in sorted(titles, key=lambda g: int(g[1:])):
        if name in CHECKS:
            verdict = CHECKS[name](calls)
        else:
            verdict = Verdict(NOT_EXERCISED, [NOT_FROM_REPLIES.get(name, "no check from replies")])
        verdicts[name] = {
            "title": titles[name],
            "verdict": verdict.verdict,
            "events": verdict.events,
        }
    return {
        "evidence": str(evidence),
        "phase": phase,
        "calls": len(calls),
        "codes": sorted({c.code for c in calls if c.code}),
        "guarantees": verdicts,
        "unexpected": [
            {"call": c.path, "exit": c.exit, "code": c.code, "stderr": c.stderr.splitlines()}
            for c in calls
            if not (c.gap or deadline(c) or body_read(c) or (c.inherited and c.exit == 0))
            and (c.exit != 0 or c.stderr or c.obj is None)
        ],
        "gaps": [c.path for c in calls if c.gap],
        "accounting": accounting(calls),
        "rates": rates(calls),
        "after_close": outside(evidence, phase),
        "by_participant": {
            who: sum(1 for c in calls if (c.participant or "operator") == who)
            for who in sorted({c.participant or "operator" for c in calls})
        },
    }


def text(path: Path) -> str | None:
    return path.read_text("utf-8").strip() if path.exists() else None


def report(evidence: Path, result: dict[str, Any]) -> str:
    """One page for the re-assessment: what the tools can say, and what a person fills in."""
    phase = result["phase"] or "all phases"
    lines = [
        f"# Round report: {phase}",
        "",
        f"- Evidence: `{evidence}`; build `{text(evidence / 'commit') or 'not recorded'}`.",
        f"- Calls: {result['calls']}; by participant: "
        + ", ".join(f"{k} {v}" for k, v in result["by_participant"].items()),
        f"- Refusal and failure codes seen: {', '.join(result['codes']) or 'none'}.",
    ]
    check = result["phase"] or "r1"
    check_exit = text(evidence / f"{check}-check.exit")
    if check_exit is not None:
        lines.append(
            f"- Field checker on {check}.jsonl: exit {check_exit}; "
            f"stdout `{text(evidence / f'{check}-check.stdout') or ''}`; "
            f"stderr `{text(evidence / f'{check}-check.stderr') or ''}`."
        )
    for round_name, left in result["after_close"].items():
        lines.append(
            f"- Boundary: rounds/{round_name}/{MANIFEST}, the closing manifest; "
            f"{len(left)} call file(s) after it left out."
        )
    monitor = evidence / "monitor" / "report.md"
    lines.append(
        f"- Monitor: {'see monitor/report.md' if monitor.exists() else 'no report found'}."
    )
    lines += [
        "",
        "## Guarantees, from the replies",
        "",
        "| # | Title | Verdict | First evidence |",
        "|---|---|---|---|",
    ]
    for name, row in result["guarantees"].items():
        first = (row["events"] or [""])[0].replace("|", "\\|")
        lines.append(f"| {name} | {row['title']} | {row['verdict']} | {first} |")
    lines += ["", "## Journal accounting between observed heads", ""]
    rows = result["accounting"]
    if rows:
        lines += [
            "| Positions | Advance | Calls explain | Verdict | Calls that wrote |",
            "|---|---|---|---|---|",
        ]
    for row in rows:
        low, high = row["expected"]
        span = f"{low}" if low == high else f"{low}-{high}"
        writers = "; ".join(row["writers"]).replace("|", "\\|") or "none"
        lines.append(
            f"| {row['positions'][0]} -> {row['positions'][1]} | {row['advance']} | {span} "
            f"| {row['verdict']} | {writers} |"
        )
    if not rows:
        lines.append("- fewer than two observed heads")
    lines += [
        "",
        "## Calls per minute, by participant",
        "",
        "| Participant | Calls | Minutes with calls | Busiest minute | Most frequent command |",
        "|---|---|---|---|---|",
    ]
    for who, rate in result["rates"].items():
        lines.append(
            f"| {who} | {rate['calls']} | {rate['minutes']} | {rate['peak']} at "
            f"{rate['peak_at']} | {rate['most']} |"
        )
    lines += ["", "## Calls that did not end in plain success", ""]
    for item in result["unexpected"] or []:
        err = "; ".join(item["stderr"])[:200]
        lines.append(f"- `{item['call']}`: exit {item['exit']} {item['code'] or ''} {err}".rstrip())
    if not result["unexpected"]:
        lines.append("- none")
    lines += ["", "## Gaps (no exit or no times recorded)", ""]
    lines += [f"- `{path}`" for path in result["gaps"]] or ["- none"]
    lines += ["", "## Worker reports", ""]
    reports = sorted((evidence / "rounds").glob("*/reports/*.md"))
    lines += [f"- `{p.relative_to(evidence)}`" for p in reports] or ["- none found"]
    lines += [
        "",
        HAND,
        "",
        "- What failed (product, environment, card, worker), each with its first evidence:",
        "- What a session misread or guessed:",
        "- What nobody could see or answer from the evidence:",
        "- For each: the instrument, rule or test that would have shown it:",
        "",
    ]
    return "\n".join(lines)


HAND = "## Filled by hand"


def hand_section(text: str) -> str | None:
    """The section from its heading line on: the generated heading or one with a suffix."""
    for index, line in enumerate(text.splitlines(keepends=True)):
        if line.rstrip("\n") == HAND or line.startswith(f"{HAND} ("):
            return "".join(text.splitlines(keepends=True)[index:])
    return None


def keep_hand(path: Path, page: str) -> str:
    """Keep the section filled by hand when the page is generated again, under the generated
    heading as well as a renamed one."""
    old = hand_section(path.read_text("utf-8")) if path.exists() else None
    new = hand_section(page)
    if old is not None and new is not None and old.strip() != new.strip():
        return page[: len(page) - len(new)] + old
    return page


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="the evidence folder")
    parser.add_argument("--phase", help="one folder of rounds/, such as r1")
    parser.add_argument("--write", action="store_true", help="write judge.json and report.md")
    args = parser.parse_args(argv)
    try:
        result = judge(args.evidence, args.phase)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"evidence unusable: {error}", file=sys.stderr)
        return 2
    for name, row in result["guarantees"].items():
        print(f"{name:4} {row['verdict']:14} {row['title']}")
        for event in row["events"][:3]:
            print(f"       {event}")
    if args.write:
        out = args.evidence / "judge" / (args.phase or "all")
        out.mkdir(parents=True, exist_ok=True)
        (out / "judge.json").write_text(json.dumps(result, indent=2) + "\n", "utf-8")
        page = keep_hand(out / "report.md", report(args.evidence, result))
        (out / "report.md").write_text(page, "utf-8")
    broken = [n for n, r in result["guarantees"].items() if r["verdict"] == BROKEN]
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
