"""Read a round's evidence folder and write evidence/monitor/monitor.jsonl and report.md."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Any

FORMAT = 1
COMMANDS = frozenset(
    {"audit", "await", "discard", "drafts", "enroll", "init", "pending", "read", "receipt"}
    | {"receive", "resubmit", "set-signal", "signal", "status", "submit", "version", "watch"}
    | {"whoami", "worklist", "artifact", "demo", "setup", "ask", "answer", "check", "help"}
)
SOURCES = frozenset({"worker", "observer", "check", "operator"})
REQUIRED = ("participant", "argv", "start_ms", "end_ms")
TIMES = (
    ("start_ms", False),
    ("end_ms", False),
    ("exit", True),
    ("start_ns", True),
    ("end_ns", True),
)
OPEN_END_MS = 2**53
OPEN_NAME = re.compile(r"(\d+)-(.+)-[0-9a-f]{32}\.json")
ADMITTING = frozenset({"submit", "resubmit", "ask", "answer"})
WRITES = frozenset({"init", "setup", "enroll", "set-signal", "signal", "artifact"}) | ADMITTING
FIXED = {"init": 1, "enroll": 1, "signal": 2, "set-signal": 1, "artifact get": 0, "help": 0}
QUIET = ("refusal:", "failure:", "usage", "not_yet")
EXITS = {"ok": {0, 1}, "refusal": {2}, "usage": {64}}
LOST = 74
BY_EXIT = {0: "success", 1: "not_yet", 2: "refusal:?", 3: "failure:?", 4: "unknown:?", 64: "usage"}
VIEWS = frozenset({"worklist", "check"})
PRESENTING = VIEWS | {"receive"}
LISTED = {"worklist": "items", "check": "items", "receive": "received", "drafts": "drafts"}
CUED = {"queued": 2, "failed": 2, "skipped": 0, "not_sent": 0}
SENT = ("queued", "failed")
READING = frozenset({"whoami", "worklist", "check", "watch", "read", "pending"})
OPERATOR = frozenset({"init", "setup", "enroll", "set-signal"})
SHOWN = 8
KINDS = {
    "init": "commons.created",
    "enroll": "participant.enrolled",
    "set-signal": "participant.signal_set",
    "artifact put": "artifact.stored",
    "worklist": "record.presented",
    "check": "record.presented",
    "receive": "record.received",
}
FINDINGS = {
    "chain_back": "the journal position is lower than one seen before it",
    "chain_hash_moved": "the journal hash differs at a position already seen",
    "chain_hash_stuck": "the journal position grew and its hash did not change",
    "audit_failed": "an audit reported a defect",
    "exit_mismatch": "the exit status does not match the reply",
    "unreadable": "standard output is not one JSON object",
    "unknown_outcome": "a failure whose commit is unknown (exit 4)",
    "signal_unknown": "a signal whose outcome is unknown",
    "draft_after_read": "a draft is listed after its record was read or received",
    "stderr": "the call printed on standard error",
    "usage": "the command line was refused as usage (exit 64)",
    "output_lost": "the command could not write its whole output (exit 74)",
    "gap": "the evidence marks this call as a gap: no exit was recorded",
    "open_call": "the call file is empty: the call had not ended when the folder was read",
    "journal_unexplained": "the journal grew by more or less than the calls before it account for",
    "journal_invalid": "a reply's journal position is not an integer or its hash not text",
    "types_unexplained": "an audit's events by type grew other than the calls before it say",
    "signals_unexplained": "a status's signal counts grew other than the calls before it say",
    "refusals_unexplained": "a status's refusals by command grew other than the refused calls",
    "skip_unexplained": "a cue was sent or held back against what the recorded reads and cues show",
    "markers_unexplained": "a status's session markers differ from what the recorded calls show",
    "shared_marker": "a status lists a session marker seen under two or more participants",
    "sessions_overlap": "one participant ran under two session markers at once",
}


class IncompleteError(Exception):
    """The evidence folder lacks what the monitor needs."""


@dataclass
class Observation:
    call: str
    phase: str
    source: str
    participant: str | None
    argv: list[str]
    start_ms: int
    end_ms: int
    exit: int | None
    reply: dict[str, Any] | None
    stderr_lines: list[str]
    command: str | None = None
    start_ns: int | None = None
    end_ns: int | None = None
    record_ids: list[str] = field(default_factory=list)
    outcome: str = ""
    record_id: str | None = None
    journal: dict[str, Any] | None = None
    notes: list[str] = field(default_factory=list)
    open: bool = False
    inherited: bool = False
    session: str | None = None
    marked: bool = False

    def span(self) -> tuple[int, int]:
        """Start and end in nanoseconds, from the recorded values or from milliseconds."""
        if self.start_ns is not None and self.end_ns is not None:
            return self.start_ns, self.end_ns
        return self.start_ms * 1_000_000, self.end_ms * 1_000_000

    def row(self) -> dict[str, Any]:
        """The monitor.jsonl object of this observation."""
        return {
            "v": FORMAT,
            "call": self.call,
            "phase": self.phase,
            "source": self.source,
            "participant": self.participant,
            "command": self.command,
            "argv": self.argv,
            "start_ms": self.start_ms,
            "end_ms": None if self.open else self.end_ms,
            "exit": self.exit,
            "outcome": self.outcome,
            "record_id": self.record_id,
            "journal": self.journal,
            "stderr_lines": self.stderr_lines,
            "notes": self.notes,
        } | ({"session": self.session} if self.marked else {})


def entries(folder: Path) -> list[tuple[str, dict[str, Any]]]:
    """Every call file directly in rounds/<phase>/, as (path relative to the folder, entry)."""
    rounds = folder / "rounds"
    if not rounds.is_dir():
        raise IncompleteError(f"no rounds folder in {folder}")
    found: list[tuple[str, dict[str, Any]]] = []
    for phase in sorted(p for p in rounds.iterdir() if p.is_dir()):
        for path in sorted(p for p in phase.glob("*.json") if p.is_file()):
            relative = path.relative_to(folder).as_posix()
            text = path.read_text("utf-8")
            entry = opened(path.name, relative) if text == "" else load(text, relative)
            found.append((relative, entry))
    if not found:
        raise IncompleteError(f"no call files under {rounds}")
    return found


def opened(name: str, where: str) -> dict[str, Any]:
    """The entry of an empty call file: a call started, by its name, and not yet ended."""
    match = OPEN_NAME.fullmatch(name)
    if match is None:
        raise IncompleteError(f"{where}: empty, and its name gives no start and participant")
    start_ns = int(match.group(1))
    return {
        "participant": match.group(2),
        "argv": [],
        "start_ms": start_ns // 1_000_000,
        "end_ms": OPEN_END_MS,
        "start_ns": start_ns,
        "exit": None,
        "_open": True,
    }


def load(text: str, where: str) -> dict[str, Any]:
    """One call entry, checked for the fields the monitor reads."""
    try:
        entry = json.loads(text)
    except json.JSONDecodeError as error:
        raise IncompleteError(f"{where}: not JSON ({error.msg})") from error
    if not isinstance(entry, dict):
        raise IncompleteError(f"{where}: not a JSON object")
    missing = [key for key in REQUIRED if key not in entry]
    if missing:
        raise IncompleteError(f"{where}: missing {', '.join(missing)}")
    if not isinstance(entry["argv"], list) or not all(isinstance(a, str) for a in entry["argv"]):
        raise IncompleteError(f"{where}: argv is not a list of strings")
    for key, optional in TIMES:
        value = entry.get(key)
        if (value is None and optional) or (isinstance(value, int) and not isinstance(value, bool)):
            continue
        raise IncompleteError(f"{where}: {key} is not an integer")
    for key in ("stdout", "stderr", "source", "command", "phase"):
        if not isinstance(entry.get(key), str | None):
            raise IncompleteError(f"{where}: {key} is not text")
    if not isinstance(entry["participant"], str):
        raise IncompleteError(f"{where}: participant is not text")
    if "stdout_inherited" in entry and not isinstance(entry["stdout_inherited"], bool):
        raise IncompleteError(f"{where}: stdout_inherited is not true or false")
    if not isinstance(entry.get("session"), str | None):
        raise IncompleteError(f"{where}: session is not text or null")
    return entry


def observe(call: str, entry: dict[str, Any]) -> Observation:
    """The observation one call entry gives."""
    parts = call.split("/")
    source = entry.get("source", "observer" if entry.get("observer") is True else "worker")
    if source not in SOURCES:
        raise IncompleteError(f"{call}: source {source!r} is not one of {sorted(SOURCES)}")
    named = entry.get("command")
    command = (
        named if named in COMMANDS else next((a for a in entry["argv"] if a in COMMANDS), None)
    )
    raw = command == "read" and entry.get("exit") == 0 and requests_body(entry["argv"])
    inherited = entry.get("stdout_inherited") is True
    found = Observation(
        call=call,
        phase=str(entry.get("phase", parts[1] if len(parts) > 2 else "")),
        source=source,
        participant=entry["participant"],
        argv=entry["argv"],
        start_ms=entry["start_ms"],
        end_ms=entry["end_ms"],
        exit=entry.get("exit"),
        reply=None
        if raw or entry.get("exit") == LOST or inherited
        else parse(entry.get("stdout") or ""),
        stderr_lines=(entry.get("stderr") or "").splitlines(),
        command=command,
        start_ns=entry.get("start_ns"),
        end_ns=entry.get("end_ns"),
        open=entry.get("_open") is True,
        inherited=inherited,
        session=entry.get("session"),
        marked="session" in entry,
    )
    classify(found)
    return found


def parse(stdout: str) -> dict[str, Any] | None:
    """The reply document, or None when stdout is not one JSON object."""
    try:
        reply = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    return reply if isinstance(reply, dict) else None


def ending(reply: dict[str, Any] | None, status: int) -> tuple[str, list[str]]:
    """The outcome a reply states, and the notes it alone gives, checked against the exit."""
    if reply is None:
        return "unreadable", ["unreadable"]
    notes: list[str] = []
    if reply.get("ok") is True:
        outcome, expected = ("not_yet" if status == 1 else "success"), EXITS["ok"]
    elif isinstance(reply.get("refusal"), dict):
        outcome, expected = f"refusal:{reply['refusal'].get('code')}", EXITS["refusal"]
    elif isinstance(reply.get("failure"), dict):
        failure = reply["failure"]
        unknown = failure.get("committed") != "no"
        outcome = f"{'unknown' if unknown else 'failure'}:{failure.get('code')}"
        expected = {4} if unknown else {3}
        notes += ["unknown_outcome"] if unknown else []
        notes += ["audit_failed"] if failure.get("code") == "audit_failed" else []
    elif "usage" in reply:
        outcome, expected = "usage", EXITS["usage"]
        notes.append("usage")
    else:
        return "unreadable", ["unreadable"]
    if status not in expected:
        notes.append("exit_mismatch")
    return outcome, notes


def options(argv: list[str]) -> list[str]:
    """Exclude literal arguments, including bodies that look like flags."""
    return argv[: argv.index("--")] if "--" in argv else argv


def requests_body(argv: list[str]) -> bool:
    flags = options(argv)
    return "--body" in flags and not {"-h", "--help"}.intersection(flags)


def raw_body(found: Observation) -> bool:
    """Whether the call is a successful ``read --body``, whose output is the body, never a reply."""
    return found.command == "read" and found.exit == 0 and requests_body(found.argv)


def classify(found: Observation) -> None:
    """Set the outcome, record ID, journal and per-call notes."""
    if found.exit is None:
        found.outcome = "open" if found.open else "gap"
        found.notes.append("open_call" if found.open else "gap")
        return
    if found.exit == LOST:
        found.outcome = "output_lost"
        found.notes += ["output_lost", *(["stderr"] if len(found.stderr_lines) > 1 else [])]
        return
    if found.inherited:
        found.outcome = BY_EXIT.get(found.exit, f"exit:{found.exit}")
        found.notes += {4: ["unknown_outcome"], 64: ["usage"]}.get(found.exit, [])
        found.notes += [] if found.exit in BY_EXIT else ["exit_mismatch"]
        found.notes += ["stderr"] if found.stderr_lines else []
        return
    if raw_body(found):
        found.outcome, notes = "success", list[str]()
    else:
        if found.reply is not None and malformed(found.command, found.reply):
            found.reply = None
        found.outcome, notes = ending(found.reply, found.exit)
    found.notes += notes
    reply = found.reply
    if reply is not None:
        found.record_ids = record_ids(reply)
        found.record_id = found.record_ids[0] if len(found.record_ids) == 1 else None
        found.journal, invalid = journal(reply)
        found.notes += ["journal_invalid"] if invalid else []
        signal = reply.get("signal")
        if isinstance(signal, dict) and signal.get("outcome") == "unknown":
            found.notes.append("signal_unknown")
    if found.stderr_lines:
        found.notes.append("stderr")


def malformed(command: str | None, reply: dict[str, Any]) -> bool:
    """Whether a successful reply lacks the list its command's checks read."""
    key = LISTED.get(command or "")
    listless = key is not None and not isinstance(reply.get(key), list)
    return reply.get("ok") is True and listless and not helped(reply)


def helped(reply: dict[str, Any]) -> bool:
    """Help may include guidance, but it never carries a command's data list."""
    return (
        reply.get("ok") is True
        and isinstance(reply.get("help"), str)
        and not any(field in reply for field in LISTED.values())
    )


def record_ids(reply: dict[str, Any]) -> list[str]:
    """The record IDs a reply names at its top level, under record, in received, or in items."""
    items = reply.get("items")
    if isinstance(items, list):
        records = [i.get("record") for i in items if isinstance(i, dict)]
        return [str(r["id"]) for r in records if isinstance(r, dict) and "id" in r]
    for value in (reply.get("id"), reply.get("record"), reply.get("received")):
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict) and isinstance(value.get("id"), str):
            return [str(value["id"])]
        if isinstance(value, list):
            return [str(v["id"]) for v in value if isinstance(v, dict) and "id" in v]
    return []


def journal(reply: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """The journal position and hash a status or audit reply carries, and whether it is invalid."""
    head = reply.get("journal")
    if not isinstance(head, dict):
        head = reply if reply.get("audit") == "pass" else {}
    if "position" not in head and "hash" not in head:
        return None, False
    position, digest = head.get("position"), head.get("hash")
    if isinstance(position, bool) or not isinstance(position, int) or not isinstance(digest, str):
        return None, True
    return {"position": position, "hash": digest}, False


def chain(observations: list[Observation]) -> None:
    """Note each journal reading that contradicts an earlier one."""
    seen: dict[int, str] = {}
    last: tuple[int, str] | None = None
    ended: dict[int, float] = {}
    for found in observations:
        if found.journal is None:
            continue
        position, digest = found.journal["position"], found.journal["hash"]
        if any(p > position and end <= found.span()[0] for p, end in ended.items()):
            found.notes.append("chain_back")
        if position in seen and seen[position] != digest:
            found.notes.append("chain_hash_moved")
        if last is not None and position > last[0] and digest == last[1]:
            found.notes.append("chain_hash_stuck")
        seen.setdefault(position, digest)
        last = (position, digest)
        ended[position] = min(ended.get(position, found.span()[1]), found.span()[1])


def drafts(observations: list[Observation]) -> None:
    """Note each drafts call that lists a draft whose record was already read or received."""
    read_at: dict[str, int] = {}
    for found in observations:
        if found.command in {"read", "receive"} and found.outcome == "success":
            for seen in found.record_ids:
                read_at[seen] = min(read_at.get(seen, found.end_ms), found.end_ms)
    for found in observations:
        if found.command != "drafts" or found.reply is None or found.outcome != "success":
            continue
        listed = [str(d.get("id")) for d in found.reply.get("drafts", []) if isinstance(d, dict)]
        if any(read_at.get(d, found.start_ms + 1) <= found.start_ms for d in listed):
            found.notes.append("draft_after_read")


def windows(observations: list[Observation]) -> dict[str, dict[str, int] | None]:
    """Per phase: the window, the time through the last observation, observer calls inside."""
    timed: dict[str, dict[str, int] | None] = {}
    for phase in sorted({o.phase for o in observations}):
        calls = [o for o in observations if o.phase == phase]
        done = [o for o in calls if o.outcome == "success"]
        first = min((o for o in done if admitted(o)), key=lambda o: o.span()[1], default=None)
        received = [
            o.span()[1]
            for o in done
            if o.command == "receive" and first is not None and first.record_id in o.record_ids
        ]
        if first is None or not received:
            timed[phase] = None
            continue
        start, end = first.span()[1], max(received)
        observers = [o.span() for o in calls if o.source == "observer"]
        through = max([end, *(e for _, e in observers)])
        timed[phase] = {
            "window_ms": round((end - start) / 1_000_000),
            "through_last_observation_ms": round((through - start) / 1_000_000),
            "observer_calls_inside": sum(1 for b, e in observers if b < end and e > start),
        }
    return timed


def label(found: Observation) -> str:
    """The command, with its action for ``artifact``; ``help`` for a help reply."""
    if found.reply is not None and helped(found.reply):
        return "help"
    if found.command != "artifact":
        return str(found.command or "-")
    after = found.argv[found.argv.index("artifact") + 1 :] if "artifact" in found.argv else []
    return f"artifact {after[0]}" if after else "artifact"


def admitted(found: Observation) -> bool | None:
    """Whether the call admitted a new record: not help, not a duplicate; None with no reply."""
    if found.command not in ADMITTING or found.outcome != "success" or label(found) == "help":
        return False
    return None if found.reply is None else not found.reply.get("duplicate")


def events(found: Observation) -> int | None:
    """The journal events a call adds, as far as its reply says, or None."""
    if found.outcome.startswith(QUIET) or raw_body(found):
        return 0
    if found.outcome == "output_lost" or (found.inherited and found.outcome == "success"):
        may_write = found.command in WRITES | PRESENTING and label(found) != "artifact get"
        return None if may_write or found.command is None else 0
    if found.outcome != "success" or found.reply is None:
        return None
    if label(found) == "set-signal" and found.reply.get("signals") is False:
        return None
    return FIXED.get(label(found), replied(found, found.reply))


def replied(found: Observation, reply: dict[str, Any]) -> int | None:
    """The events of a successful call whose count its reply tells."""
    if found.command in ADMITTING and not reply.get("duplicate"):
        return cued(reply.get("signals", {}))
    if found.command in ADMITTING or label(found) == "artifact put":
        return 0 if reply.get("duplicate") else 1
    if found.command == "setup":
        people = reply.get("participants")
        total = 1 + len(people) if isinstance(people, list) else None
        return 0 if reply.get("created") is False else total
    if found.command in VIEWS:
        return int(bool(presented(found)))
    if found.command == "receive":
        received = reply.get("received", [])
        return int(any(isinstance(r, dict) and not r.get("duplicate") for r in received))
    return None if found.command in WRITES else 0


def cued(signals: Any) -> int | None:
    """An admission and its cues: an intent and an outcome per signal sent, none when held back."""
    if not isinstance(signals, dict):
        return None
    sent = [CUED.get(outcome) if isinstance(outcome, str) else None for outcome in signals.values()]
    return None if None in sent else 1 + sum(s for s in sent if s is not None)


def presented(found: Observation) -> dict[int, set[str]]:
    """The labels grouped by presentation time within this call's window."""
    shown: dict[int, set[str]] = defaultdict(set)
    low, high = found.start_ms - 1, found.end_ms + 1
    for item in (found.reply or {}).get("items", []):
        at = item.get("presented_at_ms") if isinstance(item, dict) else None
        if isinstance(at, int) and not isinstance(at, bool) and low <= at <= high:
            record = item.get("record")
            identity = record.get("id") if isinstance(record, dict) else None
            shown[at].add(str(item.get("label") or identity))
    return shown


def counts(between: list[Observation]) -> list[int | None]:
    """Count repeated presentations once. Different pages can share a millisecond."""
    shown: dict[tuple[str | None, int], set[str]] = {}
    found: list[int | None] = []
    for o in between:
        c = events(o)
        if o.command in VIEWS and c == 1:
            pages = {(o.participant, at): labels for at, labels in presented(o).items()}
            # Neither check nor worklist reports each item's presentation event position.
            if any(shown[key] != labels for key, labels in pages.items() if key in shown):
                c = None
            else:
                c = len(pages.keys() - shown.keys())
            shown.update(pages)
        found.append(c)
    return found


def inside(
    observations: list[Observation], before: Observation, after: Observation
) -> tuple[list[Observation], set[int]]:
    """The calls that ran between two observations, and the ids of those overlapping either."""
    low, high = before.span()[0], after.span()[1]
    between = [
        o
        for o in observations
        if o is not before and o is not after and o.span()[1] > low and o.span()[0] < high
    ]
    edge = {
        id(o) for o in between if o.span()[0] < before.span()[1] or o.span()[1] > after.span()[0]
    }
    return between, edge


def intervals(observations: list[Observation]) -> list[dict[str, Any]]:
    """The journal's growth between consecutive heads, against the calls that ran between them."""
    heads = [(o, o.journal["position"]) for o in observations if o.journal is not None]
    found: list[dict[str, Any]] = []
    for (before, start), (after, end) in pairwise(heads):
        between, edge = inside(observations, before, after)
        counted = counts(between)
        unsure = any(c != 0 and id(o) in edge for o, c in zip(between, counted, strict=True))
        estimate = None if unsure or None in counted else sum(c or 0 for c in counted)
        growth = end - start
        if estimate is not None and estimate != growth and growth >= 0:
            after.notes.append("journal_unexplained")
        found.append(
            {
                "phase": after.phase,
                "from": start,
                "to": end,
                "estimate": estimate,
                "writers": [
                    f"{o.participant} {label(o)}"
                    for o, c in zip(between, counted, strict=True)
                    if c != 0
                ],
            }
        )
    return found


def typed(found: Observation, count: int | None) -> Counter[str] | None:
    """A call's events by type, from its count and its reply."""
    if count is None:
        return None
    if count == 0:
        return Counter()
    if found.command in ADMITTING:
        signals = (found.reply or {}).get("signals", {})
        sent = sum(1 for outcome in signals.values() if outcome in SENT)
        return Counter({"record.admitted": 1, "signal.intended": sent, "signal.outcome": sent})
    if found.command == "setup":
        return Counter({"commons.created": 1, "participant.enrolled": count - 1})
    if label(found) == "signal":
        return Counter({"signal.intended": 1, "signal.outcome": 1})
    kind = KINDS.get(label(found))
    return None if kind is None else Counter({kind: count})


def numbers(value: Any) -> dict[str, int] | None:
    """A mapping of names to integers, or None."""
    if not isinstance(value, dict):
        return None
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in value.values()):
        return None
    return value


def growth(old: dict[str, int], new: dict[str, int]) -> dict[str, int]:
    """The keys whose number changed, with the change."""
    return {
        k: new.get(k, 0) - old.get(k, 0)
        for k in set(old) | set(new)
        if new.get(k, 0) != old.get(k, 0)
    }


def typed_intervals(observations: list[Observation]) -> list[dict[str, Any]]:
    """events_by_type's growth between consecutive audits, against the calls between them."""
    audits = [
        o
        for o in observations
        if o.command == "audit" and numbers((o.reply or {}).get("events_by_type")) is not None
    ]
    found: list[dict[str, Any]] = []
    for before, after in pairwise(audits):
        between, edge = inside(observations, before, after)
        tally: Counter[str] = Counter()
        known = True
        for o, c in zip(between, counts(between), strict=True):
            kinds = typed(o, c)
            if kinds is None or (+kinds and id(o) in edge):
                known = False
                break
            tally.update(kinds)
        expected = tally if known else None
        grown = growth(
            numbers((before.reply or {}).get("events_by_type")) or {},
            numbers((after.reply or {}).get("events_by_type")) or {},
        )
        account = None if expected is None else {k: n for k, n in expected.items() if n}
        if account is not None and account != grown:
            after.notes.append("types_unexplained")
        found.append(
            {"phase": after.phase, "call": after.call, "grown": grown, "expected": account}
        )
    return found


def signalled(
    between: list[Observation], edge: set[int]
) -> dict[str, Counter[tuple[str, str]]] | None:
    """The signals the calls between two status replies sent, to and by each participant."""
    sent: dict[str, Counter[tuple[str, str]]] = {"signals_to": Counter(), "signals_by": Counter()}
    for o in between:
        if o.command not in ADMITTING | {"signal"} or o.outcome.startswith(QUIET):
            continue
        if o.outcome != "success" or o.reply is None or label(o) == "help":
            if label(o) == "help":
                continue
            return None
        if o.command == "signal":
            one = o.reply.get("signal", {})
            pairs = (
                [(one.get("to"), one.get("outcome"))] if isinstance(one, dict) else [(None, None)]
            )
        elif o.reply.get("duplicate"):
            continue
        else:
            listed = o.reply.get("signals", {})
            pairs = list(listed.items()) if isinstance(listed, dict) else [(None, None)]
        for name, outcome in pairs:
            if outcome in ("skipped", "not_sent"):
                continue
            if not isinstance(name, str) or outcome not in ("queued", "failed", "unknown"):
                return None
            if id(o) in edge or (outcome == "unknown" and o.command != "signal"):
                return None
            sent["signals_to"][(name, outcome)] += 1
            sent["signals_by"][(str(o.participant), outcome)] += 1
    return sent


def refused(between: list[Observation], edge: set[int]) -> Counter[tuple[str, str]] | None:
    """The refusals the calls between two status replies should have kept, by participant."""
    kept: Counter[tuple[str, str]] = Counter()
    for o in between:
        if not o.outcome.startswith("refusal:"):
            continue
        if o.outcome == "refusal:?" or id(o) in edge:
            return None
        if any("could not be noted" in line for line in o.stderr_lines):
            continue
        if o.outcome == "refusal:not_enrolled" or not keeps_marker(o):
            continue
        command = "submit" if o.command in {"ask", "answer"} else label(o)
        kept[(str(o.participant), f"{command} {o.outcome[8:]}")] += 1
    return kept


def member(reply: dict[str, Any] | None, name: str) -> dict[str, Any]:
    """A participant's entry in a status reply, or an empty one."""
    people = (reply or {}).get("participants")
    person = people.get(name) if isinstance(people, dict) else None
    return person if isinstance(person, dict) else {}


def kept_by(reply: dict[str, Any] | None, name: str) -> dict[str, int] | None:
    """A participant's kept refusals in a status reply, as 'command code' to number."""
    refusals = member(reply, name).get("refusals")
    table = refusals.get("by_command") if isinstance(refusals, dict) else None
    if not isinstance(table, dict):
        return None
    flat: dict[str, int] = {}
    for command, codes in table.items():
        for code, n in (numbers(codes) or {}).items():
            flat[f"{command} {code}"] = n
    return flat


def status_intervals(observations: list[Observation]) -> list[dict[str, Any]]:
    """Signal and refusal counts' growth between consecutive status replies, against the calls."""
    statuses = [
        o
        for o in observations
        if o.command == "status" and isinstance((o.reply or {}).get("participants"), dict)
    ]
    found: list[dict[str, Any]] = []
    for before, after in pairwise(statuses):
        between, edge = inside(observations, before, after)
        sent, kept = signalled(between, edge), refused(between, edge)
        people = (after.reply or {}).get("participants") or {}
        flags: set[str] = set()
        for name in sorted(people):
            for part in ("signals_to", "signals_by"):
                old = member(before.reply, name).get(part)
                new = member(after.reply, name).get(part)
                if not isinstance(new, dict):
                    continue
                pick = ("queued", "failed", "unknown")
                old_counts = (
                    numbers({k: v for k, v in old.items() if k in pick})
                    if isinstance(old, dict)
                    else {}
                )
                new_counts = numbers({k: v for k, v in new.items() if k in pick})
                if old_counts is None or new_counts is None:
                    continue
                grown = growth(old_counts, new_counts)
                account = None
                if sent is not None:
                    account = {o: n for (who, o), n in sent[part].items() if who == name and n}
                found.append(
                    {
                        "phase": after.phase,
                        "call": after.call,
                        "who": name,
                        "what": part,
                        "grown": grown,
                        "expected": account,
                    }
                )
                if account is not None and account != grown:
                    flags.add("signals_unexplained")
            new_kept, old_kept = kept_by(after.reply, name), kept_by(before.reply, name)
            if new_kept is None:
                continue
            grown = growth(old_kept or {}, new_kept)
            account = (
                None if kept is None else {w: n for (who, w), n in kept.items() if who == name}
            )
            found.append(
                {
                    "phase": after.phase,
                    "call": after.call,
                    "who": name,
                    "what": "refusals",
                    "grown": grown,
                    "expected": account,
                }
            )
            if account is not None and account != grown:
                flags.add("refusals_unexplained")
        after.notes.extend(sorted(flags))
    return found


def keeps_marker(found: Observation) -> bool:
    """Whether the call's events count under its session marker: a participant command's do."""
    return found.command not in OPERATOR and not any(
        arg == "--commons" or arg.startswith("--commons=") for arg in options(found.argv)
    )


def markers_of(
    reply: dict[str, Any] | None, name: str
) -> tuple[dict[str, dict[str, int]], bool] | None:
    """A participant's markers in a status reply, and whether the list may be cut at its bound."""
    person = member(reply, name)
    if "markers" not in person:
        return None
    listed = person["markers"]
    if not isinstance(listed, list):
        return None
    rows: dict[str, dict[str, int]] = {}
    for row in listed:
        if not isinstance(row, dict) or not isinstance(row.get("marker"), str):
            return None
        values = numbers({k: row.get(k) for k in ("first", "last", "events")})
        if values is None:
            return None
        rows[row["marker"]] = values
    return rows, len(listed) >= SHOWN


def marked_events(
    between: list[Observation], edge: set[int]
) -> tuple[dict[str, Counter[str]], set[str]]:
    """The events the calls between two status replies appended, per participant and marker."""
    tally: dict[str, Counter[str]] = defaultdict(Counter)
    unsure: set[str] = set()
    for o, c in zip(between, counts(between), strict=True):
        if not keeps_marker(o) or c == 0:
            continue
        who = str(o.participant)
        if c is None or id(o) in edge or not o.marked:
            unsure.add(who)
        elif o.session is not None:
            tally[who][o.session] += c
    return tally, unsure


def placed(row: dict[str, int], old: dict[str, int] | None, low: Any, high: Any) -> bool:
    """Whether a grown marker's positions fall between the two status replies' heads."""
    if row["first"] > row["last"] or (old is not None and old["first"] != row["first"]):
        return False
    if not isinstance(low, int) or not isinstance(high, int):
        return True
    return (old is not None or low < row["first"]) and low < row["last"] <= high


def marker_rows(
    pair: tuple[Observation, Observation],
    name: str,
    expected: Counter[str] | None,
) -> tuple[list[dict[str, Any]], bool]:
    """One participant's marker growth between two status replies, and whether it disagrees."""
    before, after = pair
    new = markers_of(after.reply, name)
    old = markers_of(before.reply, name) if "markers" in member(before.reply, name) else ({}, False)
    if new is None or old is None:
        return [], False
    (now, cut_now), (then, cut_then) = new, old
    low, high = (before.journal or {}).get("position"), (after.journal or {}).get("position")
    rows: list[dict[str, Any]] = []
    bad = False
    for marker in sorted(set(now) | set(then) | set(expected or {})):
        was = then[marker]["events"] if marker in then else (None if cut_then else 0)
        has = now[marker]["events"] if marker in now else (None if cut_now else 0)
        want = None if expected is None else expected.get(marker, 0)
        if was is None or has is None or (has == was and not want):
            continue
        grown = has - was
        rows.append(
            {
                "phase": after.phase,
                "call": after.call,
                "who": name,
                "what": f"marker {marker}",
                "grown": {"events": grown} if grown else {},
                "expected": None if want is None else ({"events": want} if want else {}),
            }
        )
        bad |= want is not None and want != grown
        if grown > 0 and marker in now:
            bad |= not placed(now[marker], then.get(marker), low, high)
    return rows, bad


def marker_intervals(observations: list[Observation]) -> list[dict[str, Any]]:
    """Session markers' growth between consecutive status replies, against the recorded calls."""
    statuses = [
        o
        for o in observations
        if o.command == "status" and isinstance((o.reply or {}).get("participants"), dict)
    ]
    found: list[dict[str, Any]] = []
    for before, after in pairwise(statuses):
        tally, unsure = marked_events(*inside(observations, before, after))
        bad = False
        for name in sorted((after.reply or {}).get("participants") or {}):
            expected = None if name in unsure else tally.get(name, Counter())
            rows, wrong = marker_rows((before, after), name, expected)
            found += rows
            bad |= wrong
        if bad:
            after.notes.append("markers_unexplained")
    return found


def appended_under(observations: list[Observation]) -> list[tuple[int, str, str]]:
    """Each recorded participant call that appended events under a marker: end, marker, name."""
    return [
        (o.span()[1], o.session, str(o.participant))
        for o, c in zip(observations, counts(observations), strict=True)
        if keeps_marker(o) and c is not None and c > 0 and o.session is not None
    ]


def overlapping(ranges: list[tuple[int, int]]) -> bool:
    """Whether any two of the ranges share a point."""
    ordered = sorted(ranges)
    return any(b[0] <= a[1] for a, b in pairwise(ordered))


def shared_markers(observations: list[Observation]) -> None:
    """Each status's shared markers and overlapping ranges, against its lists and the calls."""
    appended = appended_under(observations)
    for o in observations:
        listed = (o.reply or {}).get("shared_markers")
        people = (o.reply or {}).get("participants")
        if o.command != "status" or not isinstance(listed, list) or not isinstance(people, dict):
            continue
        flags: set[str] = {"shared_marker"} if listed else set()
        under: dict[str, set[str]] = defaultdict(set)
        for name in people:
            rows = (markers_of(o.reply, name) or ({}, False))[0]
            for marker in rows:
                under[marker].add(name)
            if overlapping([(r["first"], r["last"]) for r in rows.values()]):
                flags.add("sessions_overlap")
        for end, marker, name in appended:
            if end < o.span()[0]:
                under[marker].add(name)
        for marker, names in under.items():
            if len(names) > 1 and marker not in listed:
                flags.add("markers_unexplained")
        o.notes.extend(sorted(flags - set(o.notes)))


def concurrent_sessions(observations: list[Observation]) -> None:
    """Flag a participant call that started while the same participant ran under another marker."""
    marked = [o for o in observations if keeps_marker(o) and o.session is not None]
    for o in marked:
        start = o.span()[0]
        if any(
            c is not o
            and c.participant == o.participant
            and c.session != o.session
            and c.span()[0] <= start < c.span()[1]
            for c in marked
        ):
            o.notes.append("sessions_overlap")


def session_lines(observations: list[Observation]) -> list[str]:
    """Report rows: the calls under each participant's session markers."""
    lines = ["", "## Session markers in the call files", ""]
    if not any(o.marked for o in observations):
        return [*lines, "No call file carries a session member."]
    tally: Counter[tuple[str, str | None]] = Counter()
    for o in observations:
        if o.marked:
            tally[(str(o.participant), o.session)] += 1
    unmarked = sum(not o.marked for o in observations)
    lines += ["| participant | session | calls |", "|---|---|---|"]
    lines += [
        f"| {who} | {'(unset)' if session is None else session} | {n} |"
        for (who, session), n in sorted(
            tally.items(), key=lambda i: (i[0][0], i[0][1] is None, i[0][1] or "")
        )
    ]
    return [*lines, "", f"Calls without a session member: {unmarked}."]


def admission_cues(observations: list[Observation]) -> list[tuple[Observation, str, str]]:
    """Each admission's cue as (the admitting call, recipient, outcome)."""
    found = []
    for o in observations:
        if o.command not in ADMITTING or o.outcome != "success" or o.reply is None:
            continue
        listed = o.reply.get("signals", {})
        if o.reply.get("duplicate") or not isinstance(listed, dict):
            continue
        found += [(o, str(name), str(outcome)) for name, outcome in listed.items()]
    return found


def intents_to(o: Observation, name: str) -> str | None:
    """Whether a call journalled a signal intent to a participant: sent, maybe, or None."""
    if o.outcome != "success" or o.reply is None:
        return (
            "maybe"
            if o.command in ADMITTING | {"signal"} and not o.outcome.startswith(QUIET)
            else None
        )
    if o.command == "signal":
        one = o.reply.get("signal", {})
        return "sent" if isinstance(one, dict) and one.get("to") == name else None
    if o.command in ADMITTING and not o.reply.get("duplicate"):
        listed = o.reply.get("signals", {})
        if not isinstance(listed, dict):
            return "maybe"
        outcome = listed.get(name)
        return "sent" if outcome in SENT else "maybe" if outcome == "unknown" else None
    return None


def outstanding(observations: list[Observation], cue: Observation, name: str) -> bool | None:
    """Whether a cue to the participant was outstanding when this call admitted, or None."""
    start, end = cue.span()
    reads: list[tuple[int, int]] = []
    sent: list[tuple[int, int, str]] = []
    for o in observations:
        if o is cue:
            continue
        lo, hi = o.span()
        read = (
            o.participant == name and o.command in READING and o.outcome in ("success", "not_yet")
        )
        intent = intents_to(o, name)
        if (read or intent) and hi > start and lo < end:
            return None
        if hi > start:
            continue
        if read:
            reads.append((lo, hi))
        if intent:
            sent.append((lo, hi, intent))
    if not sent:
        return False
    lo, hi, kind = max(sent, key=lambda s: s[1])
    if kind == "maybe":
        return None
    if not reads:
        return True
    read_lo, read_hi = max(reads, key=lambda r: r[1])
    if lo < read_hi and read_lo < hi:
        return None
    return lo > read_hi


def shown_at(observations: list[Observation]) -> dict[tuple[str, str], int]:
    """The earliest presentation time each worklist reply shows, per participant and record."""
    first: dict[tuple[str, str], int] = {}
    for o in observations:
        if o.command not in VIEWS or o.reply is None:
            continue
        for item in o.reply.get("items", []):
            record = item.get("record") if isinstance(item, dict) else None
            at = item.get("presented_at_ms") if isinstance(item, dict) else None
            if isinstance(record, dict) and isinstance(at, int) and not isinstance(at, bool):
                key = (str(o.participant), str(record.get("id")))
                first[key] = min(first.get(key, at), at)
    return first


def wakes(observations: list[Observation]) -> dict[str, dict[str, Any]]:
    """Per recipient: its cues by outcome, the redundant ones, and the time to its next call."""
    shown = shown_at(observations)
    per: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"outcomes": Counter(), "redundant": 0, "next_ms": []}
    )
    for cue, name, outcome in admission_cues(observations):
        entry = per[name]
        entry["outcomes"][outcome] += 1
        if outcome in ("queued", "failed", "skipped"):
            held = outstanding(observations, cue, name)
            if held is not None and held != (outcome == "skipped"):
                cue.notes.append("skip_unexplained")
        if outcome != "queued":
            continue
        if shown.get((name, str(cue.record_id)), cue.end_ms + 1) <= cue.end_ms:
            entry["redundant"] += 1
        later = [
            o.span()[0]
            for o in observations
            if o.participant == name and o.span()[0] > cue.span()[1]
        ]
        if later:
            entry["next_ms"].append((min(later) - cue.span()[1]) / 1_000_000)
    return dict(per)


def durations(observations: list[Observation]) -> list[str]:
    """Report rows: each participant's commands with count, median and maximum milliseconds."""
    taken: dict[tuple[str, str], list[float]] = defaultdict(list)
    for o in observations:
        if o.exit is not None:
            start, end = o.span()
            taken[(str(o.participant), label(o))].append((end - start) / 1_000_000)
    rows = []
    for (participant, command), values in sorted(taken.items()):
        median = statistics.median(values)
        rows.append(
            f"| {participant} | {command} | {len(values)} | {median:.0f} | {max(values):.0f} |"
        )
    return rows


def grouped(writers: list[str]) -> str:
    """The writers in first-seen order, a repeated one once with its count."""
    counts = Counter(writers)
    return ", ".join(w if counts[w] == 1 else f"{w} ({counts[w]})" for w in counts) or "-"


def report(observations: list[Observation], folder: Path, found: dict[str, Any]) -> str:
    """The one page a person reads after the round."""
    lines = [f"# Monitor report: {folder.name}", ""]
    commit = folder / "commit"
    if commit.is_file():
        lines += [f"Commit: `{commit.read_text('utf-8').strip()}`", ""]
    flagged = Counter(n for o in observations for n in o.notes)
    lines += ["## Findings", ""]
    if not flagged:
        lines.append("None.")
    for code, count in sorted(flagged.items()):
        calls = [o.call for o in observations if code in o.notes][:5]
        lines.append(f"- `{code}` ({FINDINGS[code]}): {count}; first: {', '.join(calls)}")
    heads = [o for o in observations if o.journal is not None]
    lines += ["", "## Journal", ""]
    if heads:
        lines.append("| phase | call | position | hash |")
        lines.append("|---|---|---|---|")
        lines += [
            f"| {o.phase} | {o.call} | {o.journal['position']} | {str(o.journal['hash'])[:16]} |"
            for o in heads
            if o.journal is not None
        ]
    else:
        lines.append("No status or audit reply carried the journal head.")
    lines += ["", "## Journal growth between heads", ""]
    lines += [
        "| phase | from | to | the calls account for | calls that may write |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {g['phase']} | {g['from']} | {g['to']} | "
        f"{'?' if g['estimate'] is None else g['estimate']} | {grouped(g['writers'])} |"
        for g in found["grown"]
    ]
    lines += ["", "## Command durations (ms)", ""]
    lines += ["| participant | command | calls | median | max |", "|---|---|---|---|---|"]
    lines += durations(observations)
    lines += ["", "## Per participant", "", "| participant | calls | admitted | received | "]
    lines[-1] += "refused | unknown |"
    lines.append("|---|---|---|---|---|---|")
    per: dict[str, Counter[str]] = defaultdict(Counter)
    for o in observations:
        tally = per[str(o.participant)]
        tally["calls"] += 1
        tally["admitted"] += admitted(o) is True
        tally["received"] += (
            o.command == "receive" and o.outcome == "success" and label(o) != "help"
        )
        tally["refused"] += o.outcome.startswith("refusal:")
        tally["unknown"] += o.outcome.startswith("unknown:") or admitted(o) is None
    lines += [
        f"| {name} | {t['calls']} | {t['admitted']} | {t['received']} | {t['refused']} "
        f"| {t['unknown']} |"
        for name, t in sorted(per.items())
    ]
    refusals = Counter(o.outcome for o in observations if o.outcome.startswith("refusal:"))
    lines += ["", "## Refusals by code", ""]
    lines += [f"- `{code[8:]}`: {count}" for code, count in sorted(refusals.items())] or ["None."]
    lines += ["", "## Drafts still listed at each participant's last `drafts`", ""]
    left = {p: d for p, d in drafts_last(observations).items() if d}
    lines += [f"- {p}: {', '.join(d)}" for p, d in sorted(left.items())] or ["None."]
    lines += ["", "## Timings", ""]
    for phase, timing in windows(observations).items():
        if timing is None:
            lines.append(f"- {phase}: no window (no record admitted and received in this phase)")
        else:
            lines.append(
                f"- {phase}: window {timing['window_ms']} ms; through the last observation "
                f"{timing['through_last_observation_ms']} ms; observer calls inside "
                f"{timing['observer_calls_inside']}"
            )
    printed = Counter(line for o in observations for line in o.stderr_lines)
    lines += [
        *cue_lines(found["cued"]),
        *count_lines(found["compared"]),
        *session_lines(observations),
        "",
        "## Standard error",
        "",
    ]
    lines += [f"- {count} x `{text}`" for text, count in printed.most_common()] or ["None."]
    return "\n".join(lines) + "\n"


def cue_lines(cued: dict[str, dict[str, Any]]) -> list[str]:
    """Report rows: each recipient's admission cues, redundant ones, time to its next call."""
    lines = ["", "## Cues per recipient (admission signals)", ""]
    if not cued:
        return [*lines, "None."]
    lines.append(
        "| recipient | queued | failed | skipped | not_sent | unknown | redundant "
        "| next call median ms | max ms |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for name, w in sorted(cued.items()):
        seen, after = w["outcomes"], w["next_ms"]
        median = f"{statistics.median(after):.0f}" if after else "-"
        top = f"{max(after):.0f}" if after else "-"
        lines.append(
            f"| {name} | {seen['queued']} | {seen['failed']} | {seen['skipped']} "
            f"| {seen['not_sent']} | {seen['unknown']} | {w['redundant']} | {median} | {top} |"
        )
    return lines


def count_lines(compared: list[dict[str, Any]]) -> list[str]:
    """Report rows: counts that status and audit give, against what the calls account for."""
    lines = ["", "## Counts against status and audit", ""]
    if not compared:
        return [
            *lines,
            "No two audits with events_by_type, and no two status replies with participants.",
        ]
    lines.append("| phase | call | participant | count | grew by | the calls account for |")
    lines.append("|---|---|---|---|---|---|")
    for c in compared:
        if not c["grown"] and not c["expected"]:
            continue
        grew = ", ".join(f"{k} {n}" for k, n in sorted(c["grown"].items())) or "0"
        account = c["expected"]
        said = "?" if account is None else ", ".join(f"{k} {n}" for k, n in sorted(account.items()))
        lines.append(
            f"| {c['phase']} | {c['call']} | {c.get('who', '-')} "
            f"| {c.get('what', 'events_by_type')} | {grew} | {said or '0'} |"
        )
    return lines


def drafts_last(observations: list[Observation]) -> dict[str, list[str]]:
    """Each participant's drafts at its last successful drafts call."""
    last: dict[str, list[str]] = {}
    for o in observations:
        if o.command == "drafts" and o.outcome == "success" and o.reply is not None:
            if label(o) == "help":
                continue
            listed = o.reply.get("drafts", [])
            last[str(o.participant)] = [str(d.get("id")) for d in listed if isinstance(d, dict)]
    return last


def checked(observations: list[Observation]) -> dict[str, Any]:
    """Every check that reads one commons' calls in order: notes, intervals, counts and cues."""
    chain(observations)
    drafts(observations)
    shared_markers(observations)
    concurrent_sessions(observations)
    return {
        "grown": intervals(observations),
        "compared": typed_intervals(observations)
        + status_intervals(observations)
        + marker_intervals(observations),
        "cued": wakes(observations),
    }


def folder_of(found: Observation) -> str:
    """The phase folder a call file was read from."""
    return found.call.split("/")[1]


def run(folder: Path, each_phase: bool = False) -> list[Observation]:
    """Read the folder, write the monitor's two files, and return the observations."""
    observations = sorted(
        (observe(call, entry) for call, entry in entries(folder)),
        key=lambda o: (o.span()[0], o.call),
    )
    groups = (
        [
            [o for o in observations if folder_of(o) == f]
            for f in sorted(set(map(folder_of, observations)))
        ]
        if each_phase
        else [observations]
    )
    found: dict[str, Any] = {"grown": [], "compared": [], "cued": {}}
    for group in groups:
        part = checked(group)
        found["grown"] += part["grown"]
        found["compared"] += part["compared"]
        for name, w in part["cued"].items():
            into = found["cued"].setdefault(
                name, {"outcomes": Counter(), "redundant": 0, "next_ms": []}
            )
            into["outcomes"].update(w["outcomes"])
            into["redundant"] += w["redundant"]
            into["next_ms"] += w["next_ms"]
    rows = "".join(json.dumps(o.row(), ensure_ascii=False) + "\n" for o in observations)
    page = report(observations, folder, found)
    out = folder / "monitor"
    out.mkdir(exist_ok=True)
    (out / "monitor.jsonl").write_text(rows, encoding="utf-8")
    (out / "report.md").write_text(page, encoding="utf-8")
    return observations


def main(argv: list[str] | None = None) -> int:
    """Exit 0 when nothing is flagged, 1 when a finding is, 2 when the evidence is incomplete."""
    parser = argparse.ArgumentParser(prog="monitor", description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument(
        "--each-phase",
        action="store_true",
        help="each phase folder is its own commons; the checks stay inside each",
    )
    args = parser.parse_args(argv)
    try:
        observations = run(args.evidence, args.each_phase)
    except (IncompleteError, OSError, UnicodeDecodeError) as error:
        print(f"monitor: incomplete: {error}", file=sys.stderr)
        return 2
    flagged = sum(1 for o in observations if o.notes)
    print(f"monitor: {len(observations)} call(s), {flagged} with findings")
    return 1 if flagged else 0


if __name__ == "__main__":
    sys.exit(main())
