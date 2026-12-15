"""The evidence judge keeps what a real round kept and breaks on each planted defect."""

import contextlib
import hashlib
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

from tools.verify.evidence import (
    BROKEN,
    KEPT,
    NOT_EXERCISED,
    Call,
    accounting,
    asks_help,
    axs_part,
    cited,
    event_type_lines,
    events_of,
    g6,
    g10,
    g11,
    g12,
    g13,
    is_read,
    judge,
    option_values,
    release_lines,
    report,
    skipped_lines,
    status_count_lines,
    still_owed_lines,
    types_of,
)
from tools.verify.evidence import main as evidence_main_loud
from tools.verify.sweeps import ROOT


def evidence_main(argv: list[str]) -> int:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return evidence_main_loud(argv)


class Round:
    """A small round of four participants, every call kept in a separate file."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.commons = base / "commons"
        self.evidence = base / "evidence"
        (self.evidence / "rounds" / "r1").mkdir(parents=True)
        self.count = 0
        self.enrollment: dict[str, str] = {}
        self.env = {
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": str(ROOT / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "HOME": str(base),
            "TMPDIR": str(base),
            "LANG": "C.UTF-8",
        }

    def run(self, who: str | None, *args: str) -> dict[str, Any]:
        full = list(args)
        if who is not None:
            full += ["--enrollment", self.enrollment[who]]
        else:
            full += ["--commons", str(self.commons)]
        argv = [sys.executable, "-P", "-m", "axs", *full]
        start = time.time_ns()
        done = subprocess.run(argv, capture_output=True, text=True, env=self.env, check=False)
        end = time.time_ns()
        self.count += 1
        entry = {
            "v": 1,
            "phase": "r1",
            "participant": who,
            "source": "observer" if args[0] in ("status", "receipt", "read", "audit") else "worker",
            "command": args[0],
            "argv": argv,
            "start_ms": start // 1_000_000,
            "end_ms": end // 1_000_000,
            "start_ns": start,
            "end_ns": end,
            "exit": done.returncode,
            "stdout": done.stdout,
            "stderr": done.stderr,
        }
        name = f"{start}-{who or 'operator'}-{args[0]}-{self.count:04d}.json"
        (self.evidence / "rounds" / "r1" / name).write_text(json.dumps(entry), "utf-8")
        reply: dict[str, Any] = json.loads(done.stdout)
        return reply

    def play(self) -> None:
        self.run(None, "init", "--name", "trial")
        for name in ("author", "first", "second", "observer"):
            reply = self.run(None, "enroll", name, "--runtime", "human")
            self.enrollment[name] = reply["enrollment"]
        for name in self.enrollment:
            self.run(name, "whoami")
        q = self.run(
            "author", "submit", "--to", "first,second", "--kind", "request", "--body", "n?"
        )
        qid = q["record"]["id"]
        self.run("first", "worklist")
        self.run("first", "receive", qid)
        r = self.run(
            "first", "submit", "--to", "author", "--kind", "result", "--cause", qid, "--body", "1"
        )
        self.run(None, "status")
        self.run("second", "receive", qid)
        self.run(None, "status")
        self.run(None, "status")
        self.run("observer", "receipt", qid)
        self.run(None, "status")
        self.run("first", "worklist")
        self.run("author", "read", r["record"]["id"])
        self.run(None, "audit", "--artifacts")
        # A window that writes: the author is presented the result and receives it.
        self.run("author", "worklist")
        self.run("author", "receive", r["record"]["id"])
        self.run(None, "status")

    def entry(self, command: str, who: str | None, nth: int = 0) -> Path:
        tag = f"-{who or 'operator'}-{command}-"
        folder = self.evidence / "rounds" / "r1"
        return sorted(p for p in folder.glob("*.json") if tag in p.name)[nth]

    def edit(self, path: Path, change: Any) -> None:
        entry = json.loads(path.read_text("utf-8"))
        reply = json.loads(entry["stdout"])
        change(reply)
        entry["stdout"] = json.dumps(reply, indent=2) + "\n"
        path.write_text(json.dumps(entry), "utf-8")


def listing(participant: str, start_ms: int, end_ms: int, *items: dict[str, Any]) -> Call:
    """A worklist call by PARTICIPANT between two times, showing ITEMS."""
    obj = {"ok": True, "items": list(items)}
    text = json.dumps(obj)
    full = ["worklist"]
    return Call(
        "p", "p5", participant, full, start_ms * 10**6, end_ms * 10**6, 0, text, "", full, obj
    )


def status_at(at_ms: int, position: int) -> Call:
    obj = {"ok": True, "journal": {"position": position, "hash": f"h{position}"}}
    full = ["status"]
    return Call(
        "p", "p5", "a", full, at_ms * 10**6, (at_ms + 1) * 10**6, 0, json.dumps(obj), "", full, obj
    )


def inherited(full: list[str], status: int) -> Call:
    """A call whose standard output went straight to the reader."""
    return Call(
        "i", "p5", "a", ["axs", *full], 10**6, 2 * 10**6, status, "", "", full, inherited=True
    )


def shown(rid: str, at_ms: int | None = None, **record: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"label": rid, "record": {"id": rid, **record}}
    if at_ms is not None:
        item["presented_at_ms"] = at_ms
    return item


READER = Path(__file__).with_name("reader.py")
BODY = "".join(f"{n:05d} " for n in range(10_000)).encode()  # 60,000 bytes


class CountingReader(unittest.TestCase):
    def counted(self, *options: str) -> dict[str, object]:
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "body"
            source.write_bytes(BODY)
            record = Path(folder) / "reader.json"
            with source.open("rb") as stdin:
                run = subprocess.run(
                    [sys.executable, "-I", "-B", str(READER), str(record), *options],
                    stdin=stdin,
                    capture_output=True,
                    check=False,
                    timeout=30,
                )
            self.assertEqual(run.returncode, 0, run.stderr)
            written = record.read_bytes()
            result: dict[str, object] = json.loads(written)
            again = subprocess.run(
                [sys.executable, "-I", "-B", str(READER), str(record)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                check=False,
                timeout=30,
            )
            self.assertNotEqual(again.returncode, 0, "the record file was replaced")
            # A refusing run must leave the first record as it was: an exit
            # status alone would pass a reader that truncated the file before failing.
            self.assertEqual(record.read_bytes(), written, "the record file was changed")
            return result

    def test_reads_to_the_end(self) -> None:
        got = self.counted()
        self.assertEqual(
            got,
            {
                "bytes": 60_000,
                "sha256": hashlib.sha256(BODY).hexdigest(),
                "end": "eof",
                "limit": None,
            },
        )

    def test_stops_after_n_bytes(self) -> None:
        got = self.counted("--stop-after", "100")
        self.assertEqual(got["bytes"], 100)
        self.assertEqual(got["sha256"], hashlib.sha256(BODY[:100]).hexdigest())
        self.assertEqual(got["end"], "stopped")

    def test_closes_at_once(self) -> None:
        got = self.counted("--close-now")
        self.assertEqual((got["bytes"], got["end"]), (0, "stopped"))

    def test_a_writer_into_a_reader_that_stops_meets_a_closed_pipe(self) -> None:
        """The reader closes its end, so a writer with more to write gets EPIPE, as axs would."""
        with tempfile.TemporaryDirectory() as folder:
            record = Path(folder) / "reader.json"
            reader = subprocess.Popen(
                [sys.executable, "-I", "-B", str(READER), str(record), "--close-now"],
                stdin=subprocess.PIPE,
            )
            assert reader.stdin is not None
            reader.wait(timeout=30)
            with self.assertRaises(BrokenPipeError):
                os.write(reader.stdin.fileno(), BODY)
            with contextlib.suppress(BrokenPipeError):
                reader.stdin.close()
            self.assertEqual(json.loads(record.read_text("utf-8"))["bytes"], 0)


class CountsAndInheritedCalls(unittest.TestCase):
    """Faults in the evidence judge's counting and in calls whose output it did not record, each
    planted as a test."""

    def advance_verdicts(self, calls: list[Call]) -> dict[int, str]:
        verdicts = {}
        for position in (10, 11, 12):
            rows = accounting([status_at(0, 10), *calls, status_at(30, position)])
            verdicts[position - 10] = rows[0]["verdict"]
        return verdicts

    def test_shortcuts_account_for_the_same_events_as_their_long_forms(self) -> None:
        view = listing("b", 2, 10, shown("r", 5))
        view.full = ["check"]
        self.assertEqual(events_of(view), (1, 1))
        self.assertEqual(types_of(view), {"record.presented": (1, 1)})
        view.full = ["setup", "a", "b"]
        view.obj = {"created": True, "participants": [{}, {}]}
        self.assertEqual(events_of(view), (3, 3))
        self.assertEqual(
            types_of(view), {"commons.created": (1, 1), "participant.enrolled": (2, 2)}
        )
        view.obj["created"] = False
        self.assertEqual(events_of(view), (0, 0))
        for command in ("ask", "answer"):
            view.full = [command, "target", "body"]
            view.obj = {"duplicate": False}
            self.assertEqual(events_of(view), (1, 1))
            view.obj["duplicate"] = True
            self.assertEqual(events_of(view), (0, 0))

    def test_a_presentation_shared_by_two_worklists_is_one_event(self) -> None:
        both = [listing("b", 2, 10, shown("r", 5)), listing("b", 3, 11, shown("r", 5))]
        self.assertEqual(
            self.advance_verdicts(both), {0: "short", 1: "explained", 2: "unexplained"}
        )

    def test_two_recipients_presented_at_once_are_two_events(self) -> None:
        two = [listing("b", 2, 10, shown("r", 5)), listing("c", 3, 11, shown("r", 5))]
        self.assertEqual(self.advance_verdicts(two), {0: "short", 1: "short", 2: "explained"})

    def test_a_call_with_a_presentation_of_its_own_keeps_its_count(self) -> None:
        mixed = [
            listing("b", 2, 10, shown("r", 5)),
            listing("b", 3, 11, shown("r", 5), shown("s", 6)),
        ]
        # r at 5 and s at 6 are two presentation events.
        self.assertEqual(self.advance_verdicts(mixed), {0: "short", 1: "short", 2: "explained"})

    def test_an_inherited_reply_is_not_judged_by_its_content(self) -> None:
        """An inherited exit-0 audit or signal recorded no reply to judge."""
        for full, check in ((["audit"], g10), (["signal", "beta"], g12)):
            with self.subTest(command=full[0]):
                call = inherited(full, 0)
                self.assertEqual(check([call]).verdict, NOT_EXERCISED)

    def test_an_inherited_call_keeps_the_exit_table(self) -> None:
        """Section 10's exits hold whether or not the reply was recorded."""
        for full, status, verdict in (
            (["submit", "--to", "b", "--kind", "note", "--body", "x"], 5, BROKEN),
            (["submit", "--to", "b", "--kind", "note", "--body", "x"], 1, BROKEN),
            (["watch", "--seconds", "1"], 1, KEPT),
            (["read", "r", "--body"], 0, KEPT),
        ):
            with self.subTest(full=full, status=status):
                self.assertEqual(g13([status_at(0, 1), inherited(full, status)]).verdict, verdict)

    def test_an_inherited_refusal_or_failure_commits_nothing(self) -> None:
        """Exits 2, 3 and 64 append nothing, recorded reply or not."""
        submit = ["submit", "--to", "b", "--kind", "note", "--body", "x"]
        for status in (2, 3, 64):
            with self.subTest(status=status):
                self.assertEqual(events_of(inherited(submit, status)), (0, 0))
        # an admission with no reply may also have signalled its one recipient (section 8)
        self.assertEqual(events_of(inherited(submit, 0)), (0, 3))

    def test_an_admission_counts_the_signals_it_journalled(self) -> None:
        """Section 8: queued and failed add an intent and an outcome each, unknown
        up to both, skipped and not_sent none; an ending without a reply leaves room for all."""
        submit = ["submit", "--to", "b,c", "--kind", "note", "--body", "x"]

        def admitted(signals: dict[str, str] | None) -> Call:
            obj: dict[str, Any] = {"ok": True, "record": {"id": "r"}, "recipients": ["b", "c"]}
            obj |= {"state": "admitted", "duplicate": False}
            if signals is not None:
                obj["signals"] = signals
            return Call("s", "p6", "a", ["axs", *submit], 1, 2, 0, json.dumps(obj), "", submit, obj)

        for signals, events in (
            (None, (1, 1)),
            ({"b": "queued", "c": "failed"}, (5, 5)),
            ({"b": "unknown"}, (1, 3)),
            ({"b": "skipped", "c": "not_sent"}, (1, 1)),
        ):
            with self.subTest(signals=signals):
                self.assertEqual(events_of(admitted(signals)), events)
        self.assertEqual(events_of(inherited(submit, 74)), (0, 5))
        self.assertEqual(g12([admitted({"b": "queued"})]).verdict, KEPT)
        for bad in ({"z": "queued"}, {"b": "sent"}, {}):
            with self.subTest(bad=bad):
                self.assertEqual(g12([admitted(bad)]).verdict, BROKEN)

    def test_an_admission_skips_exactly_while_a_cue_is_outstanding(self) -> None:
        """Section 8: skipped when the recipient's latest intent is later than its
        latest read; judged only where the call windows decide it."""

        def call(who: str, full: list[str], start: int, end: int, obj: dict[str, Any]) -> Call:
            obj = {"ok": True, **obj}
            return Call(
                "p", "p6", who, ["axs", *full], start, end, 0, json.dumps(obj), "", full, obj
            )

        def submit(start: int, got: str) -> Call:
            full = ["submit", "--to", "c", "--kind", "note", "--body", "x"]
            reply = {"record": {"id": f"r{start}"}, "recipients": ["c"], "state": "admitted"}
            return call("a", full, start, start + 5, reply | {"signals": {"c": got}})

        def worklist(start: int) -> Call:
            return call("c", ["worklist"], start, start + 5, {"items": [], "remaining": 0})

        first, cued, read, again = (
            submit(0, "queued"),
            submit(20, "skipped"),
            worklist(40),
            submit(60, "queued"),
        )
        self.assertEqual(g12([first, cued, read, again]).verdict, KEPT)
        lines = g12([first, cued, read, again]).events
        self.assertEqual(sum("undecided" in line for line in lines), 1)  # the first: no read before
        wrong = submit(20, "queued")
        self.assertEqual(g12([first, wrong, read, again]).verdict, BROKEN)
        self.assertEqual(g12([first, cued, read, submit(60, "skipped")]).verdict, BROKEN)
        # A read whose window overlaps the intent's leaves it undecided, never judged.
        overlapping = worklist(2)
        verdict = g12([first, overlapping, submit(20, "queued")])
        self.assertNotEqual(verdict.verdict, BROKEN)
        self.assertTrue(any("undecided" in line for line in verdict.events))
        # A manual signal with options before the name is an intent too.
        sent = {"signal": {"to": "c", "nonce": "d32e8cd14c2eee5e", "outcome": "queued"}}
        manual = call("a", ["signal", "--enrollment", "/e", "c"], 0, 5, sent)
        self.assertEqual(g12([manual]).verdict, KEPT)
        verdict = g12([manual, submit(20, "queued")])
        self.assertEqual(verdict.verdict, BROKEN)
        self.assertTrue(all("a cue was outstanding" in line for line in verdict.events))

    def test_audit_counts_by_type_follow_the_calls(self) -> None:
        """Events_by_type sums to events, and grows between two audits by
        what the calls between them could append, type by type."""

        def call(full: list[str], start: int, obj: dict[str, Any], who: str = "a") -> Call:
            obj = {"ok": True, **obj}
            return Call(
                "p", "p6", who, ["axs", *full], start, start + 5, 0, json.dumps(obj), "", full, obj
            )

        def audit(start: int, admitted: int, received: int, events: int | None = None) -> Call:
            by_type = {
                "commons.created": 1,
                "record.admitted": admitted,
                "record.received": received,
            }
            total = sum(by_type.values()) if events is None else events
            reply = {"audit": "pass", "events": total, "events_by_type": by_type}
            return call(["audit"], start, reply | {"position": total, "hash": f"{total:064x}"})

        sub = ["submit", "--to", "c", "--kind", "note", "--body", "x"]
        admitted = call(sub, 10, {"record": {"id": "r"}, "recipients": ["c"], "state": "admitted"})
        received = call(["receive", "r"], 20, {"received": [{"id": "r", "duplicate": False}]}, "c")
        kept, broken = event_type_lines([audit(0, 0, 0), admitted, received, audit(30, 1, 1)])
        self.assertEqual(broken, [])
        self.assertEqual(len(kept), 7)  # two sums; five types, signals at 0-0
        _, broken = event_type_lines([audit(0, 0, 0), admitted, received, audit(30, 2, 1)])
        self.assertEqual(len(broken), 1)  # two admissions where one was made
        self.assertIn("record.admitted +2", broken[0])
        _, broken = event_type_lines([audit(0, 0, 0), received, audit(30, 1, 1)])
        self.assertEqual(len(broken), 1)  # an admission no recorded call made
        _, broken = event_type_lines([audit(0, 1, 1, events=5)])
        self.assertEqual(len(broken), 1)  # the types do not sum to events
        # A writer overlapping the second audit may or may not be counted.
        late = call(sub, 28, {"record": {"id": "s"}, "recipients": ["c"], "state": "admitted"})
        _, broken = event_type_lines([audit(0, 0, 0), received, late, audit(30, 0, 1)])
        self.assertEqual(broken, [])

    def test_status_counts_follow_the_calls(self) -> None:
        """Signals_to, signals_by and refusals by command grow between two
        status calls by what the recorded calls could add."""

        def call(
            full: list[str], start: int, obj: dict[str, Any], who: str = "a", code: int = 0
        ) -> Call:
            obj = {"ok": code == 0, **obj}
            return Call(
                "p",
                "p6",
                who,
                ["axs", *full],
                start,
                start + 5,
                code,
                json.dumps(obj),
                "",
                full,
                obj,
            )

        def counts(queued: int) -> dict[str, int | None]:
            return {"queued": queued, "failed": 0, "unknown": 0, "last_ms": None}

        def status(start: int, queued: int, refused: int) -> Call:
            parts = {
                "a": {
                    "signals_to": counts(0),
                    "signals_by": counts(queued),
                    "refusals": {
                        "by_command": {"submit": {"unknown_recipient": refused}} if refused else {}
                    },
                },
                "c": {
                    "signals_to": counts(queued),
                    "signals_by": counts(0),
                    "refusals": {"by_command": {}},
                },
            }
            reply = {"journal": {"position": 1, "hash": "0" * 64}, "participants": parts}
            return call(["status"], start, reply)

        sub = ["submit", "--to", "c", "--kind", "note", "--body", "x"]
        sent = call(
            sub,
            10,
            {
                "record": {"id": "r"},
                "recipients": ["c"],
                "state": "admitted",
                "signals": {"c": "queued"},
            },
        )
        refusal = {"refusal": {"code": "unknown_recipient"}}
        refused = call(
            ["submit", "--to", "zz", "--kind", "note", "--body", "x"], 20, refusal, code=2
        )
        (signals, refusals) = status_count_lines([status(0, 0, 0), sent, refused, status(30, 1, 1)])
        self.assertEqual((signals[1], refusals[1]), ([], []))
        self.assertEqual((len(signals[0]), len(refusals[0])), (2, 1))
        (signals, refusals) = status_count_lines([status(0, 0, 0), refused, status(30, 1, 0)])
        self.assertEqual(len(signals[1]), 2)  # a signal no recorded call sent, both sides
        self.assertEqual(len(refusals[1]), 1)  # a refusal the status did not count
        old = {"journal": {"position": 1, "hash": "0" * 64}, "participants": {"a": {}, "c": {}}}
        bare = [call(["status"], 0, old), sent, refused, call(["status"], 30, old)]
        self.assertEqual(
            status_count_lines(bare), (([], []), ([], []))
        )  # an earlier build: no members

    def test_skipped_and_still_owed_are_judged_from_the_reply(self) -> None:
        """Admission replies: @all's skipped and
        a note's still_owed."""

        def submit(who: str, args: list[str], start: int, extra: dict[str, Any]) -> Call:
            full = ["submit", *args, "--body", "x"]
            obj = {
                "ok": True,
                "record": {"id": f"id{start}", "label": f"{who}-{start}"},
                "state": "admitted",
            }
            obj |= {"duplicate": False, **extra}
            return Call(
                "p", "p6", who, ["axs", *full], start, start + 5, 0, json.dumps(obj), "", full, obj
            )

        everyone = ["--to", "@all", "--kind", "note"]
        good = submit("a", everyone, 0, {"recipients": ["b"], "skipped": ["c"]})
        self.assertEqual(skipped_lines([good])[1], [])
        for bad in (
            submit(
                "a", ["--to", "b", "--kind", "note"], 0, {"recipients": ["b"], "skipped": ["c"]}
            ),
            submit("a", everyone, 0, {"recipients": ["b", "c"], "skipped": ["c"]}),
            submit("a", everyone, 0, {"recipients": ["b"], "skipped": ["a"]}),
            submit("a", everyone, 0, {"recipients": ["b"], "skipped": ["d", "c"]}),
        ):
            with self.subTest(bad=bad.obj):
                self.assertEqual(len(skipped_lines([bad])[1]), 1)
        note = ["--to", "a", "--kind", "note", "--cause", "a-1"]
        owed = submit("b", note, 10, {"recipients": ["a"], "still_owed": ["a-1"]})
        self.assertEqual(still_owed_lines([owed]), ([still_owed_lines([owed])[0][0]], []))
        result = ["--to", "a", "--kind", "result", "--cause", "a-1"]
        for bad_calls in (
            [submit("b", result, 10, {"recipients": ["a"], "still_owed": ["a-1"]})],
            [submit("b", note, 10, {"recipients": ["a"], "still_owed": ["a-2"]})],
            [submit("b", result, 0, {"recipients": ["a"]}), owed],
        ):
            with self.subTest(calls=[c.full for c in bad_calls]):
                self.assertEqual(len(still_owed_lines(bad_calls)[1]), 1)

    def test_a_release_shows_in_receipts_and_pending(self) -> None:
        """A receipt's record answer follows from its recipients'; after a
        release, the released no longer owe and read released, with the release named."""

        def call(who: str, full: list[str], start: int, obj: dict[str, Any]) -> Call:
            obj = {"ok": True, **obj}
            return Call(
                "p", "p6", who, ["axs", *full], start, start + 5, 0, json.dumps(obj), "", full, obj
            )

        def part(answer: str, released_by: list[str]) -> dict[str, Any]:
            return {"state": "received", "answer": answer, "released_by": released_by}

        def receipt(start: int, b: str, answer: str, by: list[str]) -> Call:
            recipients = {"b": part(b, by), "d": part("open", [])}
            reply = {"record": {"id": "req", "label": "a-1"}, "recipients": recipients}
            return call("a", ["receipt", "a-1"], start, reply | {"answer": answer})

        release = ["submit", "--to", "b", "--kind", "release", "--cause", "a-1", "--body", "x"]
        rel = call(
            "a",
            release,
            10,
            {
                "record": {"id": "rel", "label": "a-2"},
                "recipients": ["b"],
                "state": "admitted",
                "duplicate": False,
            },
        )
        ask = ["submit", "--to", "b,d", "--kind", "request", "--body", "x"]
        req = call(
            "a",
            ask,
            -10,
            {"record": {"id": "req", "label": "a-1"}, "recipients": ["b", "d"], "duplicate": False},
        )
        before = receipt(0, "open", "open", [])
        after = receipt(20, "released", "open", ["a-2"])
        free = call("b", ["pending"], 20, {"owed_by_me": [], "owed_to_me": []})
        kept, broken = release_lines([req, before, rel, after, free])
        self.assertEqual((len(kept), broken), (4, []))
        old = {
            "record": {"id": "req"},
            "recipients": {"b": {"answered_by": ["b-1"]}},
            "answer": "answered",
        }
        self.assertEqual(
            release_lines([call("a", ["receipt", "a-1"], 0, old)]), ([], [])
        )  # an earlier build's receipt
        for bad in (
            [rel, receipt(20, "released", "answered", ["a-2"])],  # record answer d's is open
            [rel, receipt(20, "open", "open", [])],  # b not released after the release
            [rel, call("b", ["pending"], 20, {"owed_by_me": [{"id": "req"}], "owed_to_me": []})],
        ):
            with self.subTest(bad=[c.full[0] for c in bad]):
                self.assertTrue(release_lines([req, before, *bad])[1])

    def test_a_result_needs_one_qualifying_cause_not_the_first(self) -> None:
        ask = shown("q", kind="request", author="a", recipients=["b"])
        note = shown("n", kind="note", author="a", recipients=["b"])
        mine = shown("m", kind="note", author="b", recipients=["a"])
        for causes, verdict in (
            (["n", "q"], KEPT),
            (["n"], BROKEN),
            (["unseen", "n"], NOT_EXERCISED),
        ):
            with self.subTest(causes=causes):
                answer = shown("r", kind="result", author="b", recipients=["a"], causes=causes)
                calls = [listing("b", 1, 2, ask, note, answer)]
                self.assertEqual(g6(calls).verdict, verdict)
        fix = shown("f", kind="correction", author="b", recipients=["a"], causes=["n", "m"])
        self.assertEqual(g6([listing("a", 1, 2, note, mine, fix)]).verdict, KEPT)

    def test_discard_appends_nothing(self) -> None:
        """Section 9: discard is known and writes no event."""
        rid = "00000000-0000-4000-8000-000000000001"
        obj = {"ok": True, "discarded": rid, "admitted": False}
        full = ["discard", rid]
        call = Call(
            "p", "p5", "b", ["axs", *full], 2 * 10**6, 3 * 10**6, 0, json.dumps(obj), "", full, obj
        )
        self.assertEqual(call.command, "discard")
        self.assertEqual(axs_part([sys.executable, "-P", "-m", "axs", *full]), full)
        for status in (0, 4, 74):
            call.exit = status
            rows = accounting([status_at(0, 10), call, status_at(30, 10)])
            self.assertEqual(rows[0]["expected"], [0, 0], status)

    def test_help_after_a_read_body_flag_is_help(self) -> None:
        self.assertTrue(asks_help(["read", "a-1", "--body", "--help"]))
        self.assertFalse(asks_help(["submit", "--to", "b", "--body", "--help"]))


def made(
    who: str | None,
    full: list[str],
    start: int,
    obj: dict[str, Any] | None = None,
    code: int = 0,
    end: int | None = None,
    stderr: str = "",
) -> Call:
    """A call with its reply, for the planted faults below."""
    reply = {"ok": code == 0, **(obj or {})}
    return Call(
        "p",
        "p6",
        who,
        ["axs", *full],
        start,
        start + 5 if end is None else end,
        code,
        json.dumps(reply),
        stderr,
        full,
        reply,
    )


def counts(queued: int = 0, unknown: int = 0) -> dict[str, int | None]:
    return {"queued": queued, "failed": 0, "unknown": unknown, "last_ms": None}


def status_of(start: int, parts: dict[str, Any], recent: dict[str, int] | None = None) -> Call:
    reply: dict[str, Any] = {"journal": {"position": 1, "hash": "0" * 64}, "participants": parts}
    if recent is not None:
        reply["refusals"] = {"last_24h": recent}
    return made(None, ["status"], start, reply)


class OptionsReleasesAndCues(unittest.TestCase):
    """Faults in the evidence judge's reading of options, releases, resubmits, signals and cues,
    each planted as a test."""

    def test_help_tokens_in_literal_bodies_still_count_as_admissions(self) -> None:
        for verb, target in (("ask", "peer"), ("answer", "peer-1")):
            for flag in ("-h", "--help"):
                with self.subTest(verb=verb, flag=flag):
                    call = made("me", [verb, target, "--", flag], 0)
                    self.assertFalse(is_read(call))
                    self.assertEqual(events_of(call), (1, 1))
                    self.assertEqual(call.option("--body"), flag)
                    self.assertTrue(asks_help([verb, flag, "--", target]))

    def test_only_submit_expects_a_value_after_body(self) -> None:
        for verb, flag in itertools.product(("ask", "answer", "read"), ("-h", "--help")):
            with self.subTest(verb=verb, flag=flag):
                call = made("me", [verb, "peer-1", "--body", flag], 0)
                self.assertTrue(is_read(call))
                self.assertEqual(events_of(call), (0, 0))
                self.assertFalse(asks_help(["submit", "--body", flag]))

    def test_separator_preserves_bodies_causes_and_setup_names(self) -> None:
        oversized = made("me", ["ask", "peer", "--", "x" * 65537], 0)
        self.assertEqual(g11([oversized]).verdict, BROKEN)
        answer = made("me", ["answer", "--", "peer-1", "--id=literal"], 0)
        self.assertEqual(cited(answer), ["peer-1"])
        self.assertEqual(answer.option("--body"), "--id=literal")
        self.assertIsNone(answer.option("--id"))
        request = made("me", ["ask", "--body-stdin", "--", "peer"], 0)
        self.assertEqual(request.option("--to"), "peer")
        self.assertIsNone(request.option("--body"))
        setup = made(None, ["setup", "--name", "team", "--", "peer", "me"], 0, code=74)
        self.assertEqual(events_of(setup), (0, 3))

    def test_both_spellings_of_a_valued_option(self) -> None:
        full = ["submit", "--to=@all", "--kind=release", "--cause", "a-1", "--cause=a-2"]
        self.assertEqual(option_values(full, "--cause"), ["a-1", "a-2"])
        self.assertEqual(option_values(full, "--to"), ["@all"])
        self.assertEqual(option_values(["submit", "--to"], "--to"), [])
        reply = {"record": {"id": "r"}, "recipients": ["b"], "skipped": ["c"], "duplicate": False}
        good = made("a", ["submit", "--to=@all", "--kind=note", "--body=x"], 0, reply)
        self.assertEqual(skipped_lines([good])[1], [])

    def test_a_release_judges_only_the_authors_own_asks(self) -> None:
        """test_g06: a release by a cites a's request and d's; b still owes d's."""
        ask = ["--kind", "request", "--body", "x"]
        mine = made(
            "a",
            ["submit", "--to", "b", *ask],
            0,
            {"record": {"id": "one", "label": "a-1"}, "recipients": ["b"], "duplicate": False},
        )
        theirs = made(
            "d",
            ["submit", "--to", "b", *ask],
            10,
            {"record": {"id": "other", "label": "d-1"}, "recipients": ["b"], "duplicate": False},
        )
        release = ["submit", "--to", "b", "--kind", "release", "--cause", "a-1", "--cause", "d-1"]
        rel = made(
            "a",
            [*release, "--body", "x"],
            20,
            {"record": {"id": "rel", "label": "a-2"}, "recipients": ["b"], "duplicate": False},
        )
        owes = made("b", ["pending"], 30, {"owed_by_me": [{"id": "other"}], "owed_to_me": []})
        still = {"answer": "open", "released_by": [], "state": "received"}
        open_receipt = made(
            "d",
            ["receipt", "d-1"],
            30,
            {"record": {"id": "other"}, "recipients": {"b": still}, "answer": "open"},
        )
        kept, broken = release_lines([mine, theirs, rel, owes, open_receipt])
        self.assertEqual(broken, [])
        self.assertTrue(any("owes []" in line for line in kept))
        # b answered a's request before the release: it is not released from it.
        answered = made(
            "b",
            ["submit", "--to", "a", "--kind", "result", "--cause", "a-1"],
            15,
            {"record": {"id": "res"}, "recipients": ["a"], "duplicate": False},
        )
        done = {"answer": "answered", "released_by": [], "state": "received"}
        receipt = made(
            "a",
            ["receipt", "a-1"],
            30,
            {"record": {"id": "one"}, "recipients": {"b": done}, "answer": "answered"},
        )
        self.assertEqual(release_lines([mine, theirs, answered, rel, receipt])[1], [])

    def test_a_resubmitted_note_takes_its_drafts_causes(self) -> None:
        draft = "5e0c0e4e-0000-4000-8000-000000000001"
        kept_draft = made(
            "b",
            ["submit", "--id", draft, "--to", "a", "--kind", "note", "--cause", "a-1"],
            0,
            {"failure": {"code": "commons_unavailable"}},
            code=3,
        )
        sent = {"record": {"id": draft, "label": "b-1"}, "recipients": ["a"], "duplicate": False}
        again = made("b", ["resubmit", draft], 10, sent | {"still_owed": ["a-1"]})
        self.assertEqual(still_owed_lines([kept_draft, again])[1], [])
        kept, broken = still_owed_lines([again])  # the draft's submit not recorded
        self.assertEqual(broken, [])
        self.assertIn("shape only", kept[0])
        as_result = made(
            "b",
            ["submit", "--id", draft, "--to", "a", "--kind", "result", "--cause", "a-1"],
            0,
            {"failure": {"code": "commons_unavailable"}},
            code=3,
        )
        self.assertEqual(len(still_owed_lines([as_result, again])[1]), 1)

    def test_removing_a_signal_command_may_append_nothing(self) -> None:
        none = made(None, ["set-signal", "b", "--none"], 0, {"signals": False})
        self.assertEqual(events_of(none), (0, 1))
        setting = made(None, ["set-signal", "b", "--signal-command", '["true"]'], 0, {})
        self.assertEqual(events_of(setting), (1, 1))

    def test_a_signal_in_flight_moves_from_unknown_to_its_outcome(self) -> None:
        def parts(queued: int, unknown: int) -> dict[str, Any]:
            return {
                "a": {
                    "signals_to": counts(),
                    "signals_by": counts(queued, unknown),
                    "refusals": {"by_command": {}},
                },
                "c": {
                    "signals_to": counts(queued, unknown),
                    "signals_by": counts(),
                    "refusals": {"by_command": {}},
                },
            }

        sub = ["submit", "--to", "c", "--kind", "note", "--body", "x"]
        reply = {"record": {"id": "r"}, "recipients": ["c"], "signals": {"c": "queued"}}
        in_flight = made("a", sub, 0, reply, end=20)  # overlaps the first status (10-15)
        lines = status_count_lines(
            [status_of(10, parts(0, 1)), in_flight, status_of(30, parts(1, 0))]
        )
        self.assertEqual(lines[0][1], [])
        # One still in flight at the second status may be unknown there, though it replied queued.
        late = made("a", sub, 20, reply, end=40)  # overlaps the second status (30-35)
        lines = status_count_lines([status_of(10, parts(0, 0)), late, status_of(30, parts(0, 1))])
        self.assertEqual(lines[0][1], [])
        # Wholly between the snapshots, a decrease of unknown is still broken.
        later = made("a", sub, 20, reply)
        lines = status_count_lines([status_of(10, parts(0, 1)), later, status_of(30, parts(1, 0))])
        self.assertTrue(lines[0][1])

    def test_refusal_counts_allow_what_section_9_allows(self) -> None:
        def parts(n: int) -> dict[str, Any]:
            refused = {"by_command": {"submit": {"unknown_recipient": n}} if n else {}}
            return {"a": {"signals_to": counts(), "signals_by": counts(), "refusals": refused}}

        bad = ["submit", "--to", "zz", "--kind", "note", "--body", "x"]
        refusal = {"refusal": {"code": "unknown_recipient"}}
        noted = made("a", bad, 20, refusal, code=2)
        unnoted = made(
            "a",
            bad,
            20,
            refusal,
            code=2,
            stderr="axs: the refusal could not be noted: database is locked\n",
        )
        self.assertTrue(
            status_count_lines([status_of(0, parts(0)), noted, status_of(30, parts(0))])[1][1]
        )
        self.assertEqual(
            status_count_lines([status_of(0, parts(0)), unnoted, status_of(30, parts(0))])[1][1], []
        )
        stranger = made("a", ["whoami"], 20, {"refusal": {"code": "not_enrolled"}}, code=2)
        self.assertEqual(
            status_count_lines([status_of(0, parts(0)), stranger, status_of(30, parts(0))])[1],
            ([], []),
        )
        # At the commons' 4,096, counting refusals kept without a participant, nothing is judged.
        full = status_of(30, parts(0), recent={"not_enrolled": 4096})
        self.assertEqual(status_count_lines([status_of(0, parts(0)), noted, full])[1], ([], []))

    def test_every_command_that_sets_last_read_ends_a_cue(self) -> None:
        def submit(start: int, got: str) -> Call:
            reply = {"record": {"id": f"r{start}"}, "recipients": ["c"], "signals": {"c": got}}
            return made("a", ["submit", "--to", "c", "--kind", "note", "--body", "x"], start, reply)

        first = submit(0, "queued")
        for read in (
            made("c", ["pending"], 10, {"owed_by_me": [], "owed_to_me": []}),
            made("c", ["whoami"], 10, {"participant": "c"}),
            made("c", ["watch", "--seconds", "1"], 10, {"items": []}, code=1),
        ):
            with self.subTest(read=read.full[0]):
                self.assertEqual(g12([first, read, submit(20, "queued")]).verdict, KEPT)
        unset = made(
            "c",
            ["pending"],
            10,
            {"owed_by_me": []},
            stderr="axs: the last-read marker could not be set: denied\n",
        )
        self.assertNotEqual(g12([first, unset, submit(20, "skipped")]).verdict, BROKEN)

    def test_not_sent_is_no_evidence_about_a_cue(self) -> None:
        def submit(start: int, got: str) -> Call:
            reply = {"record": {"id": f"r{start}"}, "recipients": ["c"], "signals": {"c": got}}
            return made("a", ["submit", "--to", "c", "--kind", "note", "--body", "x"], start, reply)

        verdict = g12([submit(0, "queued"), submit(20, "not_sent")])
        self.assertEqual(verdict.verdict, KEPT)
        self.assertTrue(any("cue not checked" in line for line in verdict.events))

    def test_a_resubmit_may_reach_any_recipient(self) -> None:
        self.assertEqual(events_of(inherited(["resubmit", "d"], 74)), (0, 1 + 2 * 16))
        lost = made("a", ["resubmit", "d"], 20, None, code=74)

        def parts(n: int) -> dict[str, Any]:
            return {
                "c": {
                    "signals_to": counts(n),
                    "signals_by": counts(),
                    "refusals": {"by_command": {}},
                },
                "a": {
                    "signals_to": counts(),
                    "signals_by": counts(n),
                    "refusals": {"by_command": {}},
                },
            }

        lines = status_count_lines([status_of(0, parts(0)), lost, status_of(30, parts(1))])
        self.assertEqual(lines[0][1], [])


class EvidenceJudge(unittest.TestCase):
    tmp: tempfile.TemporaryDirectory[str]
    round: Round
    pristine: dict[Path, str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.round = Round(Path(cls.tmp.name))
        cls.round.play()
        cls.pristine = {
            p: p.read_text("utf-8") for p in (cls.round.evidence / "rounds" / "r1").glob("*.json")
        }

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def tearDown(self) -> None:
        for path, text in self.pristine.items():
            path.write_text(text, "utf-8")

    def verdicts(self) -> dict[str, str]:
        result = judge(self.round.evidence)
        return {name: row["verdict"] for name, row in result["guarantees"].items()}

    def test_the_round_keeps_what_it_exercises(self) -> None:
        verdicts = self.verdicts()
        # G2: the observer's receipt shows the request's admitted fingerprint and position.
        for name in ("G1", "G2", "G5", "G6", "G7", "G8", "G9", "G10", "G13"):
            self.assertEqual(verdicts[name], KEPT, name)
        for name in ("G3", "G4", "G12"):
            self.assertEqual(verdicts[name], NOT_EXERCISED, name)
        self.assertEqual(evidence_main([str(self.round.evidence)]), 0)

    def test_a_worklist_item_not_naming_its_reader_breaks_g1(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            reply["items"][0]["record"]["recipients"] = ["second"]

        self.round.edit(self.round.entry("worklist", "first"), plant)
        self.assertEqual(self.verdicts()["G1"], BROKEN)
        self.assertEqual(evidence_main([str(self.round.evidence)]), 1)

    def test_a_refusal_between_two_different_heads_breaks_g8(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            reply["journal"]["hash"] = "0" * 64

        self.round.edit(self.round.entry("status", None, 1), plant)
        self.assertEqual(self.verdicts()["G8"], BROKEN)

    def test_a_read_between_two_different_heads_breaks_g9(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            reply["journal"]["position"] += 1

        self.round.edit(self.round.entry("status", None, 3), plant)
        self.assertEqual(self.verdicts()["G9"], BROKEN)

    def test_reception_before_presentation_breaks_g7(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            first = reply["recipients"]["first"]
            first["received"]["position"] = first["presented"]["position"] - 1

        self.round.edit(self.round.entry("receipt", "observer"), plant)
        self.assertEqual(self.verdicts()["G7"], BROKEN)

    def test_a_result_by_a_non_recipient_breaks_g6(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            reply["items"][0]["record"]["recipients"] = ["second"]

        self.round.edit(self.round.entry("worklist", "first"), plant)
        self.assertEqual(self.verdicts()["G6"], BROKEN)

    def test_a_cause_admitted_later_breaks_g5(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            reply["record"]["position"] = 1

        self.round.edit(self.round.entry("submit", "first"), plant)
        self.assertEqual(self.verdicts()["G5"], BROKEN)

    def test_a_failed_audit_breaks_g10(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            reply["audit"] = "fail"

        self.round.edit(self.round.entry("audit", None), plant)
        self.assertEqual(self.verdicts()["G10"], BROKEN)

    def test_a_reply_not_indented_by_two_spaces_breaks_g13(self) -> None:
        path = self.round.entry("whoami", "observer")
        entry = json.loads(path.read_text("utf-8"))
        entry["stdout"] = json.dumps(json.loads(entry["stdout"])) + "\n"
        path.write_text(json.dumps(entry), "utf-8")
        self.assertEqual(self.verdicts()["G13"], BROKEN)

    def test_calls_the_monitor_does_not_list_are_still_read(self) -> None:
        # Two calls end after the monitor was written.
        monitor = self.round.evidence / "monitor"
        monitor.mkdir()
        try:
            files = sorted((self.round.evidence / "rounds" / "r1").glob("*.json"))
            line = {"v": 1, "call": str(files[0].relative_to(self.round.evidence)), "phase": "r1"}
            (monitor / "monitor.jsonl").write_text(json.dumps(line) + "\n", "utf-8")
            result = judge(self.round.evidence, "r1")
            self.assertEqual(result["calls"], len(files))
            self.assertEqual(result["guarantees"]["G8"]["verdict"], KEPT)
        finally:
            (monitor / "monitor.jsonl").unlink()
            monitor.rmdir()

    def test_a_closing_manifest_is_the_rounds_boundary(self) -> None:
        """A monitor that adds calls after the close does not move the boundary: the judge
        and its rates read only the calls the closing manifest lists, bytes unchanged."""
        folder = self.round.evidence / "rounds" / "r1"
        files = sorted(folder.glob("*.json"))
        late = files[-1]
        reports = folder / "reports"
        reports.mkdir()
        sums = reports / "SHA256SUMS"
        sums.write_text(
            "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in files[:-1])
            + "0" * 64
            + "  ../../memo.txt\n",
            "utf-8",
        )
        monitor = self.round.evidence / "monitor"
        monitor.mkdir()
        line = {"v": 1, "call": str(late.relative_to(self.round.evidence)), "phase": "r1"}
        (monitor / "monitor.jsonl").write_text(json.dumps(line) + "\n", "utf-8")
        try:
            result = judge(self.round.evidence, "r1")
            self.assertEqual(result["calls"], len(files) - 1)
            self.assertEqual(sum(r["calls"] for r in result["rates"].values()), len(files) - 1)
            self.assertEqual(
                result["after_close"], {"r1": [str(late.relative_to(self.round.evidence))]}
            )
            page = report(self.round.evidence, result)
            self.assertIn("closing manifest; 1 call file(s) after it left out.", page)
            first = files[0]
            first.write_text(first.read_text("utf-8").replace('"exit": 0', '"exit": 0 '), "utf-8")
            with self.assertRaisesRegex(ValueError, "differs from its closing manifest"):
                judge(self.round.evidence, "r1")
        finally:
            sums.unlink()
            reports.rmdir()
            (monitor / "monitor.jsonl").unlink()
            monitor.rmdir()

    def test_a_listed_call_missing_from_disk_is_unusable(self) -> None:
        """A call in the closing manifest that is gone must not pass unseen."""
        folder = self.round.evidence / "rounds" / "r1"
        files = sorted(folder.glob("*.json"))
        reports = folder / "reports"
        reports.mkdir()
        sums = reports / "SHA256SUMS"
        listed = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in files)
        sums.write_text(listed + "0" * 64 + "  1797000000000000000-a-gone.json\n", "utf-8")
        try:
            with self.assertRaisesRegex(
                ValueError, "1797000000000000000-a-gone.json is in the closing"
            ):
                judge(self.round.evidence, "r1")
        finally:
            sums.unlink()
            reports.rmdir()

    def test_the_report_and_judge_json_are_written_beside_the_monitor(self) -> None:
        out = self.round.evidence / "judge" / "r1"
        reports = self.round.evidence / "rounds" / "r1" / "reports"
        reports.mkdir()
        (reports / "session-a.md").write_text("unclear: nothing\n", "utf-8")
        try:
            self.assertEqual(
                evidence_main([str(self.round.evidence), "--phase", "r1", "--write"]), 0
            )
            page = (out / "report.md").read_text("utf-8")
            self.assertIn("| G8 | A refusal changes no state | kept |", page)
            self.assertIn("rounds/r1/reports/session-a.md", page)
            self.assertIn("not_presented", page)
            self.assertEqual(json.loads((out / "judge.json").read_text("utf-8"))["phase"], "r1")
            self.assertEqual(judge(self.round.evidence, "r2")["calls"], 0)
            self.assertIn("## Journal accounting between observed heads", page)
            (out / "report.md").write_text(page + "a finding\n", "utf-8")
            (self.round.evidence / "commit").write_text("build-two\n", "utf-8")
            self.assertEqual(
                evidence_main([str(self.round.evidence), "--phase", "r1", "--write"]), 0
            )
            again = (out / "report.md").read_text("utf-8")
            self.assertIn("build-two", again)
            self.assertTrue(again.endswith("a finding\n"))
        finally:
            (self.round.evidence / "commit").unlink(missing_ok=True)
            for path in (*out.iterdir(), *reports.iterdir()):
                path.unlink()
            out.rmdir()
            out.parent.rmdir()
            reports.rmdir()

    def writing_window(self) -> dict[str, Any]:
        rows = judge(self.round.evidence)["accounting"]
        self.assertTrue(rows)
        self.assertEqual({row["verdict"] for row in rows}, {"explained"})
        return next(row for row in rows if row["advance"] > 0)

    def test_every_advance_is_explained_by_the_calls_between(self) -> None:
        row = self.writing_window()
        self.assertEqual(row["expected"], [row["advance"], row["advance"]])

    def test_an_advance_no_call_explains_is_named(self) -> None:
        row = self.writing_window()
        self.round.edit(
            self.round.evidence / row["to"],
            lambda r: r["journal"].update(position=r["journal"]["position"] + 1),
        )
        changed = [r for r in judge(self.round.evidence)["accounting"] if r["to"] == row["to"]]
        self.assertEqual(changed[0]["verdict"], "unexplained")

    def test_a_missing_event_is_named(self) -> None:
        row = self.writing_window()
        self.round.edit(
            self.round.evidence / row["to"],
            lambda r: r["journal"].update(position=r["journal"]["position"] - 1),
        )
        changed = [r for r in judge(self.round.evidence)["accounting"] if r["to"] == row["to"]]
        self.assertEqual(changed[0]["verdict"], "short")

    def test_an_unrecorded_writer_leaves_its_advance_unexplained(self) -> None:
        row = self.writing_window()
        writer = row["writers"][0].split(" ")[0].rstrip(":")
        (self.round.evidence / writer).unlink()
        changed = [r for r in judge(self.round.evidence)["accounting"] if r["to"] == row["to"]]
        self.assertEqual(changed[0]["verdict"], "unexplained")

    def test_a_call_killed_after_its_commit_breaks_nothing(self) -> None:
        # A call dies with exit 137 and empty streams after its commit.
        path = self.round.entry("receive", "author")
        entry = json.loads(path.read_text("utf-8"))
        entry.update(exit=137, stdout="", stderr="")
        path.write_text(json.dumps(entry), "utf-8")
        result = judge(self.round.evidence)
        self.assertEqual(result["guarantees"]["G13"]["verdict"], KEPT)
        self.assertIn("exit 137", " ".join(result["guarantees"]["G13"]["events"]))
        self.assertEqual({row["verdict"] for row in result["accounting"]}, {"explained"})

    def test_help_is_a_read_not_the_command_it_names(self) -> None:
        # `help audit` and `audit --help` are reads, not failed audits.
        for full in (["help", "audit"], ["audit", "--help"], ["--help"]):
            call = Call("p", "p2", None, full, 0, 1, 0, '{"ok": true, "help": "usage"}', "", full)
            self.assertTrue(asks_help(full))
            self.assertEqual(call.command, "help")
            self.assertIsNone(call.head)
        self.assertFalse(asks_help(["submit", "--body", "--help"]))

    def test_a_receipt_with_another_fingerprint_breaks_g2(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            reply["record"]["fingerprint"] = "0" * 64

        self.round.edit(self.round.entry("receipt", "observer"), plant)
        self.assertEqual(self.verdicts()["G2"], BROKEN)

    def test_a_result_citing_a_note_breaks_g6(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            for item in reply["items"]:
                item["record"]["kind"] = "note"

        self.round.edit(self.round.entry("worklist", "first"), plant)
        self.assertEqual(self.verdicts()["G6"], BROKEN)

    def test_a_cause_in_another_exchange_breaks_g5(self) -> None:
        def plant(reply: dict[str, Any]) -> None:
            reply["record"]["exchange"] = "0" * 8 + "-0000-4000-8000-" + "0" * 12

        self.round.edit(self.round.entry("read", "author"), plant)
        self.assertEqual(self.verdicts()["G5"], BROKEN)

    def test_an_unknown_signal_outcome_breaks_g12(self) -> None:
        path = self.round.entry("whoami", "author")
        entry = json.loads(path.read_text("utf-8"))
        signal = {"to": "first", "nonce": "0123456789abcdef", "outcome": "delivered"}
        entry["argv"] = [sys.executable, "-P", "-m", "axs", "signal", "first"]
        entry["stdout"] = json.dumps({"signal": signal}, indent=2) + "\n"
        path.write_text(json.dumps(entry), "utf-8")
        self.assertEqual(self.verdicts()["G12"], BROKEN)
        signal["outcome"] = "unknown"
        entry["stdout"] = json.dumps({"signal": signal}, indent=2) + "\n"
        path.write_text(json.dumps(entry), "utf-8")
        self.assertEqual(self.verdicts()["G12"], KEPT)

    def test_an_unavailable_audit_is_not_a_broken_journal(self) -> None:
        path = self.round.entry("audit", None)
        entry = json.loads(path.read_text("utf-8"))
        failure = {"code": "commons_unavailable", "committed": "no", "next": "x"}
        entry.update(exit=3, stdout=json.dumps({"ok": False, "failure": failure}, indent=2) + "\n")
        path.write_text(json.dumps(entry), "utf-8")
        self.assertNotEqual(self.verdicts()["G10"], BROKEN)

    def test_a_malformed_worklist_item_is_a_framing_problem_not_a_crash(self) -> None:
        self.round.edit(self.round.entry("worklist", "first"), lambda r: r["items"].append(None))
        self.assertEqual(self.verdicts()["G13"], BROKEN)

    def test_a_deadline_reply_is_a_read(self) -> None:
        watch = Call("p", "r1", "a", ["watch"], 0, 1, 1, '{"ok": true}', "", ["watch"])
        self.assertTrue(is_read(watch))
        body = Call(
            "p", "r1", "a", ["read", "a-1", "--body"], 0, 1, 0, "x", "", ["read", "a-1", "--body"]
        )
        self.assertTrue(is_read(body))
        other = Call("p", "r1", "a", ["status"], 0, 1, 1, '{"ok": true}', "", ["status"])
        self.assertFalse(is_read(other))

    def test_two_worklists_showing_one_presentation_count_as_one_at_most(self) -> None:
        row = self.writing_window()
        first = self.round.entry("worklist", "author")
        entry = json.loads(first.read_text("utf-8"))
        twin = first.with_name(first.name.replace("worklist", "worklist-twin"))
        twin.write_text(json.dumps(entry), "utf-8")
        try:
            changed = [r for r in judge(self.round.evidence)["accounting"] if r["to"] == row["to"]]
            self.assertEqual(changed[0]["verdict"], "explained")
        finally:
            twin.unlink()

    def test_an_untimed_writer_may_explain_any_advance(self) -> None:
        path = self.round.entry("receive", "author")
        entry = json.loads(path.read_text("utf-8"))
        for key in ("start_ms", "end_ms", "start_ns", "end_ns", "exit"):
            del entry[key]
        path.write_text(json.dumps(entry), "utf-8")
        rows = judge(self.round.evidence)["accounting"]
        self.assertNotIn("unexplained", {row["verdict"] for row in rows})

    def page(self, *sizes: int) -> str:
        def plant(reply: dict[str, Any]) -> None:
            first = reply["items"][0]
            reply["items"] = [
                {**first, "record": {**first["record"], "body": "x" * size}} for size in sizes
            ]

        path = self.round.entry("worklist", "first")
        saved = path.read_text("utf-8")
        self.round.edit(path, plant)
        try:
            return self.verdicts()["G11"]
        finally:
            path.write_text(saved, "utf-8")

    def test_a_page_past_its_bodies_bound_breaks_g11(self) -> None:
        """AXS-1 section 12: at most 262,144 bytes of bodies a page, at least one record."""
        self.assertEqual(self.page(65_536, 65_536, 65_536, 65_536, 1), BROKEN)
        self.assertEqual(self.page(65_536, 65_536, 65_536, 65_536), KEPT)
        self.assertEqual(self.page(300_000), BROKEN)  # one body over 65,536
        self.assertEqual(self.page(65_537, 10), BROKEN)
        self.assertNotEqual(self.page(10, 10), BROKEN)

    def test_a_body_over_65536_bytes_must_be_refused(self) -> None:
        path = self.round.entry("submit", "author")
        entry = json.loads(path.read_text("utf-8"))
        argv = entry["argv"]
        at = argv.index("--body") + 1
        for size, verdict in ((65_537, BROKEN), (8_193, NOT_EXERCISED)):
            with self.subTest(size=size):
                argv[at] = "x" * size
                path.write_text(json.dumps(entry), "utf-8")
                self.assertEqual(self.verdicts()["G11"], verdict)

    def test_a_read_body_success_is_framed_as_the_body(self) -> None:
        path = self.round.entry("read", "author")
        entry = json.loads(path.read_text("utf-8"))
        entry["argv"] = [*entry["argv"], "--body"]
        entry["stdout"] = "the body alone, no newline"
        path.write_text(json.dumps(entry), "utf-8")
        self.assertEqual(self.verdicts()["G13"], KEPT)
        unexpected = [item["call"] for item in judge(self.round.evidence)["unexpected"]]
        self.assertNotIn(str(path.relative_to(self.round.evidence)), unexpected)
        entry["stdout"] = ""  # an empty body is not a legal body: listed, and G13 broken
        path.write_text(json.dumps(entry), "utf-8")
        unexpected = [item["call"] for item in judge(self.round.evidence)["unexpected"]]
        self.assertIn(str(path.relative_to(self.round.evidence)), unexpected)
        self.assertEqual(self.verdicts()["G13"], BROKEN)
        entry["argv"] = entry["argv"][:-1]
        path.write_text(json.dumps(entry), "utf-8")
        self.assertEqual(self.verdicts()["G13"], BROKEN)

    def test_a_reply_lost_at_74_is_framed_and_counted(self) -> None:
        """Section 10: a worklist whose reply is lost at 74 has
        still presented its records; standard output holds a part, standard error one line."""
        path = self.round.entry("worklist", "author")  # it presents between two heads
        saved = path.read_text("utf-8")
        entry = json.loads(saved)
        entry["exit"] = 74
        entry["stdout"] = entry["stdout"][:12]
        try:
            for err, verdict in (("axs: output not written whole\n", KEPT), ("one\ntwo\n", BROKEN)):
                with self.subTest(err=err):
                    entry["stderr"] = err
                    path.write_text(json.dumps(entry), "utf-8")
                    result = judge(self.round.evidence)
                    self.assertEqual(result["guarantees"]["G13"]["verdict"], verdict)
                    self.assertNotIn(
                        "unexplained", {row["verdict"] for row in result["accounting"]}
                    )
        finally:
            path.write_text(saved, "utf-8")

    def test_a_call_whose_standard_output_went_to_the_reader(self) -> None:
        """stdout_inherited, no bytes recorded. At exit 0 nothing is
        framed or compared; at 74 the one stderr line is still judged."""
        listing = json.loads(self.round.entry("worklist", "first").read_text("utf-8"))
        label = json.loads(listing["stdout"])["items"][0]["label"]
        path = self.round.entry("whoami", "author")
        saved = path.read_text("utf-8")
        entry = json.loads(saved)
        entry["argv"] = [sys.executable, "-P", "-m", "axs", "read", label, "--body"]
        entry |= {"stdout": "", "stdout_inherited": True}
        try:
            for status, err, verdict in (
                (0, "", KEPT),
                (74, "axs: output not written whole\n", KEPT),
                (74, "", BROKEN),
            ):
                with self.subTest(status=status, err=err):
                    entry |= {"exit": status, "stderr": err}
                    path.write_text(json.dumps(entry), "utf-8")
                    result = judge(self.round.evidence)
                    self.assertEqual(result["guarantees"]["G13"]["verdict"], verdict)
                    self.assertEqual(result["guarantees"]["G2"]["verdict"], KEPT)
                    unexpected = [item["call"] for item in result["unexpected"]]
                    listed = str(path.relative_to(self.round.evidence)) in unexpected
                    self.assertEqual(listed, status != 0)
        finally:
            path.write_text(saved, "utf-8")

    def test_a_counting_readers_record_is_compared_with_the_body(self) -> None:
        """The reader's count and digest decide what an inherited call delivered."""
        listing = json.loads(self.round.entry("worklist", "first").read_text("utf-8"))
        item = json.loads(listing["stdout"])["items"][0]
        body = item["record"]["body"].encode()
        path = self.round.entry("whoami", "author")
        saved = path.read_text("utf-8")
        entry = json.loads(saved)
        entry["argv"] = [sys.executable, "-P", "-m", "axs", "read", item["label"], "--body"]
        entry |= {"stdout": "", "stdout_inherited": True}

        def reader(part: bytes, end: str) -> dict[str, Any]:
            return {"bytes": len(part), "sha256": hashlib.sha256(part).hexdigest(), "end": end}

        cases = [
            (0, reader(body, "eof"), KEPT),
            (0, reader(body[:-1], "eof"), BROKEN),  # short at exit 0
            (0, {**reader(body, "eof"), "sha256": "0" * 64}, BROKEN),  # other bytes
            (0, reader(body[:1], "stopped"), KEPT),  # stopped early: a prefix is enough
            (0, reader(b"x", "stopped"), BROKEN),  # not a prefix
            (74, reader(body[:1], "eof"), KEPT),  # a lost reply: a prefix
            (0, {"bytes": "many"}, BROKEN),
        ]
        try:
            for status, counted, verdict in cases:
                with self.subTest(status=status, counted=counted):
                    err = "axs: output not written whole\n" if status else ""
                    entry |= {"exit": status, "stderr": err, "reader": counted}
                    path.write_text(json.dumps(entry), "utf-8")
                    self.assertEqual(verdict, self.verdicts()["G2"])
        finally:
            path.write_text(saved, "utf-8")

    def test_the_page_shows_calls_per_minute(self) -> None:
        """Detect loops and repeated polls without counting calls by hand."""
        result = judge(self.round.evidence)
        rates = result["rates"]
        self.assertEqual(sum(r["calls"] for r in rates.values()), result["calls"])
        self.assertEqual(rates["first"]["most"].split()[0], "worklist")
        page = report(self.round.evidence, result)
        self.assertIn("## Calls per minute, by participant", page)
        self.assertIn(f"| first | {rates['first']['calls']} |", page)

    def test_a_call_file_still_being_written_is_an_open_call(self) -> None:
        """An empty call file, still being written, does not make the evidence unusable."""
        first = json.loads(self.round.entry("whoami", "author").read_text("utf-8"))
        name = f"{first['start_ns'] + 1}-author-{'0' * 32}.json"
        path = self.round.evidence / "rounds" / "r1" / name
        try:
            for content in ("", "{", "[]"):
                with self.subTest(content=content):
                    path.write_text(content, "utf-8")
                    result = judge(self.round.evidence)
                    self.assertIn(f"rounds/r1/{name}", result["gaps"])
                    self.assertNotIn(
                        "unexplained", {row["verdict"] for row in result["accounting"]}
                    )
                    self.assertEqual(evidence_main([str(self.round.evidence)]), 0)
        finally:
            path.unlink(missing_ok=True)

    def test_a_read_body_must_print_the_whole_body(self) -> None:
        """A body printed short at exit 0 breaks G2."""
        listing = json.loads(self.round.entry("worklist", "first").read_text("utf-8"))
        item = json.loads(listing["stdout"])["items"][0]
        path = self.round.entry("whoami", "author")
        entry = json.loads(path.read_text("utf-8"))
        head = [sys.executable, "-P", "-m", "axs"]
        for argv in (["read", item["label"], "--body"], ["read", "--body", item["label"]]):
            for printed, verdict in (
                (item["record"]["body"], KEPT),
                (item["record"]["body"][:-1], BROKEN),
            ):
                with self.subTest(argv=argv, verdict=verdict):
                    entry["argv"] = [*head, *argv]
                    entry["stdout"] = printed
                    path.write_text(json.dumps(entry), "utf-8")
                    self.assertEqual(self.verdicts()["G2"], verdict)

    def test_a_body_shown_only_in_a_read_listing_is_compared(self) -> None:
        """A read --since page is enough to compare a read --body against."""
        lister = self.round.entry("worklist", "first")
        listed = json.loads(lister.read_text("utf-8"))
        item = json.loads(listed["stdout"])["items"][0]
        listed["argv"] = [sys.executable, "-P", "-m", "axs", "read", "--since", "0"]
        lister.write_text(json.dumps(listed), "utf-8")
        path = self.round.entry("whoami", "author")
        entry = json.loads(path.read_text("utf-8"))
        entry["argv"] = [sys.executable, "-P", "-m", "axs", "read", "--body", item["label"]]
        entry["stdout"] = item["record"]["body"][:-1]
        path.write_text(json.dumps(entry), "utf-8")
        g2 = judge(self.round.evidence)["guarantees"]["G2"]
        self.assertEqual(g2["verdict"], BROKEN)

    def test_a_gap_blocks_its_window_and_is_listed(self) -> None:
        path = self.round.entry("receive", "second")
        entry = json.loads(path.read_text("utf-8"))
        entry["exit"] = None
        path.write_text(json.dumps(entry), "utf-8")
        result = judge(self.round.evidence)
        self.assertEqual(result["gaps"], [str(path.relative_to(self.round.evidence))])
        self.assertEqual(result["guarantees"]["G8"]["verdict"], NOT_EXERCISED)

    def test_a_gap_without_times_withholds_kept_windows(self) -> None:
        path = self.round.entry("whoami", "author")
        entry = json.loads(path.read_text("utf-8"))
        for key in ("start_ms", "end_ms", "start_ns", "end_ns"):
            del entry[key]
        path.write_text(json.dumps(entry), "utf-8")
        self.assertEqual(judge(self.round.evidence)["guarantees"]["G9"]["verdict"], NOT_EXERCISED)

    def test_unusable_evidence_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(evidence_main([empty]), 2)


if __name__ == "__main__":
    unittest.main()
