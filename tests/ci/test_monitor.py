"""The run monitor passes a clean round and flags each planted finding."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from tests.ci.support import REPO

TOOL = REPO / "tools" / "monitor" / "read.py"
HEAD = {"position": 3, "hash": "a" * 64}
HEAD4 = {"position": 4, "hash": "d" * 64}


def reply(document: dict[str, Any]) -> str:
    """The stdout of a call that printed a document."""
    return json.dumps(document) + "\n"


def call(participant: str, command: str, start: int, document: Any, **extra: Any) -> dict[str, Any]:
    """One call entry in the field engineer's form."""
    observer = extra.get("source") == "observer"
    entry = {
        "v": 1,
        "participant": participant,
        "source": "observer" if observer else "worker",
        "observer": observer,
        "command": command,
        "argv": [f"/example/bin/{participant}", command],
        "start_ms": start,
        "end_ms": start + 10,
        "start_ns": start * 1_000_000,
        "end_ns": (start + 10) * 1_000_000,
        "exit": 0,
        "stdout": document if isinstance(document, str) else reply(document),
        "stderr": "",
    }
    entry.update(extra)
    if "end_ms" in extra and "end_ns" not in extra:
        entry["end_ns"] = extra["end_ms"] * 1_000_000
    return entry


def clean_round() -> list[dict[str, Any]]:
    """A round in which nothing goes wrong."""
    status = {"ok": True, "journal": HEAD, "records": 1}
    later = {"ok": True, "journal": HEAD4, "records": 1}
    return [
        call("author", "submit", 100, {"ok": True, "id": "r1"}),
        call("operator", "status", 120, status, source="observer"),
        call("first", "receive", 200, {"ok": True, "received": [{"id": "r1", "label": "a-1"}]}),
        call("first", "drafts", 300, {"ok": True, "drafts": []}),
        call("operator", "status", 400, later, source="observer"),
        call("operator", "audit", 500, {"ok": True, "audit": "pass", **HEAD4}, source="observer"),
    ]


class Monitor(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.folder = Path(self.scratch.name) / "evidence"

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def write(self, calls: list[dict[str, Any]], phase: str = "p1") -> None:
        folder = self.folder / "rounds" / phase
        folder.mkdir(parents=True, exist_ok=True)
        for n, entry in enumerate(calls):
            (folder / f"{n:03}.json").write_text(json.dumps(entry), encoding="utf-8")

    def check(self, *options: str) -> tuple[int, str]:
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(TOOL), *options, str(self.folder)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        return done.returncode, done.stdout + done.stderr

    def rows(self) -> list[dict[str, Any]]:
        text = (self.folder / "monitor" / "monitor.jsonl").read_text("utf-8")
        return [json.loads(line) for line in text.splitlines()]

    def test_baseline_a_clean_round_passes_with_one_row_per_call(self) -> None:
        self.write(clean_round())
        status, out = self.check()
        self.assertEqual(status, 0, out)
        rows = self.rows()
        self.assertEqual(len(rows), 6)
        self.assertEqual(rows[0]["call"], "rounds/p1/000.json")
        self.assertEqual(rows[0]["record_id"], "r1")
        self.assertEqual(rows[2]["record_id"], "r1")
        self.assertEqual(rows[1]["journal"], HEAD)
        self.assertEqual(
            set(rows[0]),
            {"v", "call", "phase", "source", "participant", "command", "argv", "start_ms"}
            | {"end_ms", "exit", "outcome", "record_id", "journal", "stderr_lines", "notes"},
        )
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("window 100 ms; through the last observation 400 ms", page)
        self.assertIn("observer calls inside 1", page)
        self.assertIn("| p1 | 3 | 4 | 1 | first receive |", page)
        self.assertIn("| author | submit | 1 | 10 | 10 |", page)

    def test_baseline_the_window_ends_at_the_last_reception_of_the_first_record(self) -> None:
        later = [
            call("first", "submit", 700, {"ok": True, "id": "r2"}),
            call("author", "receive", 900, {"ok": True, "received": [{"id": "r2"}]}),
        ]
        self.write([*clean_round(), *later])
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("window 100 ms", page)

    def test_baseline_a_first_presentation_accounts_for_one_event(self) -> None:
        items = [{"label": "a-1", "presented_at_ms": 155}, {"label": "a-2", "presented_at_ms": 155}]
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("first", "worklist", 150, {"ok": True, "items": items}),
                call("first", "worklist", 170, {"ok": True, "items": items}),
                call("operator", "status", 200, {"ok": True, "journal": HEAD4}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_baseline_an_artifact_put_is_one_event_and_a_get_none(self) -> None:
        stored = {"ok": True, "artifact": {"sha256": "c" * 64, "size": 6}, "duplicate": False}
        again = {**stored, "duplicate": True}
        got = {"ok": True, "artifact": stored["artifact"], "file": "/example/incoming/c"}
        head5 = {"position": 5, "hash": "e" * 64}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("author", "artifact", 150, stored, argv=["/x/author", "artifact", "put", "n"]),
                call(
                    "author",
                    "artifact",
                    170,
                    again,
                    argv=["/x/author", "artifact", "put", "n"],
                    end_ms=200,
                    end_ns=200_000_000,
                ),
                call("first", "artifact", 190, got, argv=["/x/first", "artifact", "get", "c" * 64]),
                call("author", "submit", 210, {"ok": True, "id": "r1"}),
                call("operator", "status", 300, {"ok": True, "journal": head5}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| p1 | 3 | 5 | 2 | author artifact put, author submit |", page)
        self.assertIn("| first | artifact get | 1 | 10 | 10 |", page)
        self.assertIn("| author | artifact put | 2 | 20 | 30 |", page)

    def test_baseline_a_receive_of_several_new_records_is_one_event(self) -> None:
        both = {"ok": True, "received": [{"id": "r1"}, {"id": "r2"}]}
        again = {"ok": True, "received": [{"id": "r1", "duplicate": True}]}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("first", "receive", 150, both),
                call("first", "receive", 170, again),
                call("operator", "status", 200, {"ok": True, "journal": HEAD4}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| p1 | 3 | 4 | 1 | first receive |", page)

    def test_baseline_a_signal_is_two_events_and_a_set_signal_one(self) -> None:
        sent = {"ok": True, "signal": {"to": "first", "nonce": "f" * 16, "outcome": "queued"}}
        set_ = {"ok": True, "participant": "first", "signals": True}
        enrolled = {"ok": True, "participant": "late"}
        head6 = {"position": 7, "hash": "e" * 64}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("operator", "set-signal", 150, set_, source="operator", observer=False),
                call("operator", "enroll", 160, enrolled, source="operator"),
                call("author", "signal", 170, sent),
                call("operator", "status", 200, {"ok": True, "journal": head6}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        writers = "operator set-signal, operator enroll, author signal"
        self.assertIn(f"| p1 | 3 | 7 | 4 | {writers} |", page)

    def test_baseline_repeated_writers_are_listed_once_with_their_count(self) -> None:
        head5 = {"position": 5, "hash": "e" * 64}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("author", "submit", 150, {"ok": True, "id": "r1"}),
                call("author", "submit", 170, {"ok": True, "id": "r2"}),
                call("operator", "status", 200, {"ok": True, "journal": head5}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| p1 | 3 | 5 | 2 | author submit (2) |", page)

    def test_baseline_a_help_reply_is_a_read(self) -> None:
        shown = {"ok": True, "help": "usage: axs signal NAME"}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("first", "signal", 150, shown, argv=["/x/first", "signal", "--help"]),
                call("first", "signal", 170, shown, argv=["/x/first", "help", "signal"]),
                call("operator", "status", 200, {"ok": True, "journal": HEAD}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| first | help | 2 |", page)

    def test_baseline_a_worklist_that_repeats_a_presentation_keeps_its_own(self) -> None:
        first = [{"label": "a-1", "presented_at_ms": 160}]
        both = [*first, {"label": "a-2", "presented_at_ms": 175}]
        head5 = {"position": 5, "hash": "e" * 64}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("first", "worklist", 150, {"ok": True, "items": first}, end_ms=170),
                call("first", "worklist", 155, {"ok": True, "items": both}, end_ms=185),
                call("operator", "status", 200, {"ok": True, "journal": head5}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| 3 | 5 | 2 | first worklist (2) |", page)

    def test_equal_presentation_times_on_different_pages_are_ambiguous(self) -> None:
        first = [{"label": "a-1", "presented_at_ms": 160}]
        both = [*first, {"label": "a-2", "presented_at_ms": 160}]
        head5 = {"position": 5, "hash": "e" * 64}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("first", "check", 150, {"ok": True, "items": first}, end_ms=170),
                call("first", "check", 155, {"ok": True, "items": both}, end_ms=185),
                call("operator", "status", 200, {"ok": True, "journal": head5}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| p1 | 3 | 5 | ? |", page)

    def test_baseline_one_presentation_seen_by_two_overlapping_worklists_is_one_event(self) -> None:
        items = [{"label": "a-1", "presented_at_ms": 160}]
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("first", "worklist", 150, {"ok": True, "items": items}, end_ms=170),
                call("first", "worklist", 155, {"ok": True, "items": items}, end_ms=175),
                call("operator", "status", 200, {"ok": True, "journal": HEAD4}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)

        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| p1 | 3 | 4 | 1 | first worklist |", page)

    def test_baseline_a_write_inside_a_head_call_leaves_the_count_unknown(self) -> None:
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD4}, end_ms=200),
                call("author", "submit", 120, {"ok": True, "id": "r1"}),
                call("operator", "status", 300, {"ok": True, "journal": HEAD4}),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| p1 | 4 | 4 | ? | author submit |", page)

    def test_baseline_overlapping_heads_may_read_in_either_order(self) -> None:
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD4}, end_ms=300),
                call("observer", "status", 150, {"ok": True, "journal": HEAD}, end_ms=200),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_a_draft_listed_after_a_listing_read_is_flagged(self) -> None:
        listed = {"ok": True, "items": [{"record": {"id": "r1"}, "label": "a-1"}], "more": False}
        self.write(
            [
                call("first", "read", 100, listed, argv=["/x/first", "read", "--since", "0"]),
                call("first", "drafts", 300, {"ok": True, "drafts": [{"id": "r1"}]}),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertEqual(self.rows()[1]["notes"], ["draft_after_read"], out)

    def test_plant_a_draft_listed_after_the_earlier_of_two_reads_is_flagged(self) -> None:
        one = {"ok": True, "record": {"id": "r1"}}
        self.write(
            [
                call("first", "read", 100, one, end_ms=400),
                call("first", "read", 200, one, end_ms=250),
                call("first", "drafts", 300, {"ok": True, "drafts": [{"id": "r1"}]}),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("draft_after_read", {n for row in self.rows() for n in row["notes"]}, out)

    def test_plant_an_unreadable_commit_file_leaves_both_outputs_unchanged(self) -> None:
        self.write(clean_round())
        status, out = self.check()
        self.assertEqual(status, 0, out)
        before = {f.name: f.read_bytes() for f in (self.folder / "monitor").iterdir()}
        self.write([*clean_round(), call("first", "drafts", 700, {"ok": True, "drafts": []})])
        (self.folder / "commit").write_bytes(b"\xff\xfe")
        status, out = self.check()
        self.assertEqual(status, 2, out)
        after = {f.name: f.read_bytes() for f in (self.folder / "monitor").iterdir()}
        self.assertEqual(after, before)

    def test_baseline_a_successful_read_body_prints_the_body_itself(self) -> None:
        argv = ["/x/first", "read", "r1", "--body"]
        failed = {"ok": False, "refusal": {"code": "unknown_record", "detail": ""}}
        self.write(
            [
                call("first", "read", 100, "Done: three answers.\n", argv=argv),
                call("first", "read", 200, failed, argv=argv, exit=2),
                call("first", "read", 300, "not json", argv=["/x/first", "read", "r1"]),
                call("first", "read", 400, "Traceback", argv=argv, exit=3),
                call("first", "read", 500, {"ok": True, "journal": HEAD4}, argv=argv),
                call("first", "read", 600, "9" * 60000, argv=argv),
                call("first", "status", 700, "9" * 60000),
                call("first", "status", 800, "[" * 100000),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 1, out)
        rows = self.rows()
        self.assertEqual(
            [r["outcome"] for r in rows],
            [
                "success",
                "refusal:unknown_record",
                "unreadable",
                "unreadable",
                "success",
                "success",
                "unreadable",
                "unreadable",
            ],
        )
        notes = [[], [], ["unreadable"], ["unreadable"], [], [], ["unreadable"], ["unreadable"]]
        self.assertEqual([r["notes"] for r in rows], notes)
        self.assertIsNone(rows[4]["journal"])

    def test_plant_lost_output_is_flagged_and_its_reply_never_read(self) -> None:
        lost = "axs: standard output could not be written\n"
        later = {"ok": True, "journal": {"position": 9, "hash": "f" * 64}}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("first", "status", 150, later, exit=74, stderr=lost),
                call("first", "artifact", 160, "", argv=["/x/first", "artifact", "get"], exit=74),
                call("operator", "status", 200, {"ok": True, "journal": HEAD}, source="observer"),
                call("author", "submit", 250, '{"ok": tr', exit=74, stderr=lost),
                call("operator", "status", 300, {"ok": True, "journal": HEAD4}, source="observer"),
                call("author", "submit", 350, "", exit=74, stderr="one\ntwo\n"),
                call("first", "submit", 400, {"ok": True, "id": "r2"}, exit=120),
                call("first", "status", 450, '{"ok"', exit=120),
                call("first", "signal", 500, {"ok": True, "help": "usage: axs signal"}, exit=74),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 1, out)
        rows = self.rows()
        lost_rows = ["output_lost", "output_lost", "success", "output_lost", "success"]
        lost_rows.append("output_lost")
        self.assertEqual(
            [r["outcome"] for r in rows],
            ["success", *lost_rows, "success", "unreadable", "output_lost"],
        )
        notes = [[], ["output_lost"], ["output_lost"], [], ["output_lost"], []]
        notes.append(["output_lost", "stderr"])
        ended = [["exit_mismatch"], ["unreadable"], ["output_lost"]]
        self.assertEqual([r["notes"] for r in rows], [*notes, *ended])
        self.assertIsNone(rows[1]["journal"])
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| 3 | 3 | 0 | - |", page)
        self.assertIn("| 3 | 4 | ? | author submit |", page)
        self.assertIn("| first | signal | 1 |", page)

    def test_plant_a_call_whose_stdout_went_to_the_pipe_is_read_by_its_exit(self) -> None:
        body = ["/x/first", "read", "r1", "--body"]
        piped = {"stdout_inherited": True, "stdout": None}
        lost = "axs: standard output incomplete. Discard partial output.\n"
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("first", "read", 150, "", argv=body, **piped),
                call("first", "status", 160, "", **piped),
                call("operator", "status", 200, {"ok": True, "journal": HEAD}, source="observer"),
                call("author", "submit", 250, "", **piped),
                call("operator", "status", 300, {"ok": True, "journal": HEAD4}, source="observer"),
                call("first", "read", 350, "", exit=2, **piped),
                call("first", "read", 400, "", exit=141, **piped),
                call("first", "read", 450, "", exit=4, **piped),
                call("first", "status", 500, ""),
                call("first", "read", 550, "", argv=body, exit=74, stderr=lost, **piped),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 1, out)
        rows = self.rows()
        self.assertEqual(
            [r["outcome"] for r in rows],
            ["success"] * 6 + ["refusal:?", "exit:141", "unknown:?", "unreadable", "output_lost"],
        )
        notes = [[]] * 7 + [["exit_mismatch"], ["unknown_outcome"], ["unreadable"]]
        self.assertEqual([r["notes"] for r in rows], [*notes, ["output_lost"]])
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| 3 | 3 | 0 | - |", page)
        self.assertIn("| 3 | 4 | ? | author submit |", page)
        for marker in ("yes", None):
            self.write([call("first", "status", 100, "", stdout_inherited=marker)])
            status, out = self.check()
            self.assertEqual(status, 2, out)
            self.assertIn("stdout_inherited is not true or false", out)

    def test_baseline_a_discard_adds_no_event_even_when_its_output_is_lost(self) -> None:
        dropped = {"ok": True, "discarded": "r1"}
        argv = ["/x/first", "discard", "r1"]
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("first", "discard", 150, dropped, argv=argv),
                {**call("first", "discard", 170, "", argv=argv, exit=74), "command": None},
                call("operator", "status", 200, {"ok": True, "journal": HEAD}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 1, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| 3 | 3 | 0 | - |", page)
        self.assertIn("| first | discard | 2 |", page)

    def test_baseline_a_help_reply_to_submit_admits_nothing(self) -> None:
        shown = {"ok": True, "help": "usage: axs submit"}
        received = {"ok": True, "received": [{"id": "r1", "label": "a-1"}]}
        self.write(
            [
                call("author", "submit", 100, shown, argv=["/x/author", "help", "submit"]),
                call("author", "submit", 150, {"ok": True, "id": "r1"}),
                call("author", "submit", 180, {"ok": True, "id": "r1", "duplicate": True}),
                call("first", "receive", 200, received),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| author | 3 | 1 | 0 | 0 | 0 |", page)
        self.assertIn("window 50 ms", page)

    def test_plant_a_piped_submit_is_neither_admitted_nor_the_window_start(self) -> None:
        received = {"ok": True, "received": [{"id": "r1", "label": "a-1"}]}
        self.write(
            [
                call("author", "submit", 100, "", stdout_inherited=True, stdout=None),
                call("author", "submit", 150, {"ok": True, "id": "r1"}),
                call("first", "receive", 200, received),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| author | 2 | 1 | 0 | 0 | 1 |", page)
        self.assertIn("window 50 ms", page)

    def test_baseline_an_admission_counts_the_cues_its_reply_lists(self) -> None:
        nine, ten = {"position": 9, "hash": "e" * 64}, {"position": 10, "hash": "f" * 64}
        sent = {"b": "queued", "c": "not_sent"}
        other = {"b": "skipped", "c": "failed"}
        lost = {"b": "unknown"}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("author", "submit", 150, {"ok": True, "id": "r1", "signals": sent}),
                call("author", "submit", 170, {"ok": True, "id": "r2", "signals": other}),
                call("author", "submit", 190, {"ok": True, "id": "r1", "duplicate": True}),
                call("operator", "status", 200, {"ok": True, "journal": nine}, source="observer"),
                call("author", "submit", 250, {"ok": True, "id": "r3", "signals": lost}),
                call("operator", "status", 300, {"ok": True, "journal": ten}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| 3 | 9 | 6 | author submit (2) |", page)
        self.assertIn("| 9 | 10 | ? | author submit |", page)

    def test_plant_events_by_type_are_compared_between_two_audits(self) -> None:
        before = {"record.admitted": 1}
        grown = {"record.admitted": 2, "signal.intended": 1, "signal.outcome": 1}
        grown |= {"record.presented": 1, "record.received": 1}
        shown = [{"record": {"id": "r2"}, "label": "a-2", "presented_at_ms": 205}]
        got = {"ok": True, "received": [{"id": "r2", "label": "a-2"}]}
        for kinds, findings in ((grown, 0), ({**grown, "signal.intended": 2}, 1)):
            eight = {"position": 8, "hash": "e" * 64}
            first = {"ok": True, "audit": "pass", **HEAD, "events_by_type": before}
            last = {"ok": True, "audit": "pass", **eight, "events_by_type": kinds}
            self.write(
                [
                    call("operator", "audit", 100, first, source="observer"),
                    call("a", "submit", 150, {"ok": True, "id": "r2", "signals": {"b": "queued"}}),
                    call("b", "worklist", 200, {"ok": True, "items": shown}),
                    call("b", "receive", 250, got),
                    call("operator", "audit", 300, last, source="observer"),
                ]
            )
            status, out = self.check()
            self.assertEqual(status, findings, out)
            page = (self.folder / "monitor" / "report.md").read_text("utf-8")
            said = "record.admitted 1, record.presented 1, record.received 1, "
            said += "signal.intended 1, signal.outcome 1"
            if not findings:
                self.assertIn(f"| events_by_type | {said} | {said} |", page)
            self.assertEqual(
                [r["notes"] for r in self.rows()][-1], ["types_unexplained"] if findings else []
            )

    def test_plant_signals_and_refusals_are_compared_between_two_status_replies(self) -> None:
        def people(to: int, by: int, kept: int) -> dict[str, Any]:
            tally = {"queued": 0, "failed": 0, "unknown": 0, "last_ms": None}
            refused = {"by_command": {"receive": {"not_presented": kept}} if kept else {}}
            return {
                "a": {"signals_to": dict(tally), "signals_by": {**tally, "queued": by}},
                "b": {"signals_to": {**tally, "queued": to}, "signals_by": dict(tally)}
                | {"refusals": refused},
            }

        no = {"ok": False, "refusal": {"code": "not_presented", "detail": ""}}
        six = {"position": 6, "hash": "e" * 64}
        for to, kept, findings in (
            (1, 1, []),
            (0, 1, ["signals_unexplained"]),
            (1, 0, ["refusals_unexplained"]),
        ):
            first = {"ok": True, "journal": HEAD, "participants": people(0, 0, 0)}
            last = {"ok": True, "journal": six, "participants": people(to, 1, kept)}
            self.write(
                [
                    call("operator", "status", 100, first, source="observer"),
                    call("a", "submit", 150, {"ok": True, "id": "r2", "signals": {"b": "queued"}}),
                    call("b", "receive", 200, no, exit=2),
                    call("operator", "status", 300, last, source="observer"),
                ]
            )
            status, out = self.check()
            self.assertEqual(status, 1 if findings else 0, out)
            self.assertEqual([r["notes"] for r in self.rows()][-1], findings)

    def test_plant_cues_are_counted_per_recipient_and_checked_against_the_reads(self) -> None:
        def shown(*pairs: tuple[str, int]) -> dict[str, Any]:
            items = [{"record": {"id": r}, "presented_at_ms": at} for r, at in pairs]
            return {"ok": True, "items": items}

        for third, findings in (("skipped", []), ("queued", ["skip_unexplained"])):
            self.write(
                [
                    call("a", "submit", 100, {"ok": True, "id": "r1", "signals": {"b": "queued"}}),
                    call("b", "worklist", 120, shown(("r1", 125))),
                    call("a", "submit", 150, {"ok": True, "id": "r2", "signals": {"b": "queued"}}),
                    call("a", "submit", 200, {"ok": True, "id": "r3", "signals": {"b": third}}),
                    call("b", "worklist", 250, shown(("r2", 255), ("r3", 255))),
                    call("a", "submit", 300, {"ok": True, "id": "r4", "signals": {"b": "queued"}}),
                    call("b", "worklist", 300, shown(("r4", 305))),
                ]
            )
            status, out = self.check()
            self.assertEqual(status, 1 if findings else 0, out)
            self.assertEqual([r["notes"] for r in self.rows()][3], findings)
            page = (self.folder / "monitor" / "report.md").read_text("utf-8")
            if not findings:
                self.assertIn("| b | 3 | 0 | 1 | 0 | 0 | 1 | 50 | 90 |", page)

    def test_baseline_a_read_overlapping_the_admission_leaves_its_cue_undecided(self) -> None:
        listed = {"ok": True, "items": [{"record": {"id": "r1"}, "presented_at_ms": 150}]}
        self.write(
            [
                call("a", "submit", 100, {"ok": True, "id": "r1", "signals": {"b": "queued"}}),
                call("b", "worklist", 145, listed),
                call("a", "submit", 150, {"ok": True, "id": "r2", "signals": {"b": "queued"}}),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        self.assertEqual([r["notes"] for r in self.rows()], [[], [], []])

    def test_plant_session_markers_are_compared_between_two_status_replies(self) -> None:
        def marks(a: list[int], b: list[int] | None) -> dict[str, Any]:
            first, last, events = a
            people: dict[str, Any] = {
                "a": {
                    "markers": [{"marker": "s1", "first": first, "last": last, "events": events}]
                },
                "b": {"markers": []},
            }
            if b is not None:
                people["b"]["markers"] = [
                    {"marker": "s2", "first": b[0], "last": b[1], "events": b[2]}
                ]
            return {"ok": True, "participants": people, "shared_markers": []}

        seven = {"position": 7, "hash": "f" * 64}
        shown = {"ok": True, "items": [{"record": {"id": "r2"}, "presented_at_ms": 255}]}
        for a, b, session, findings in (
            ([2, 6, 5], [7, 7, 1], {"session": "s2"}, []),
            ([2, 6, 4], [7, 7, 1], {"session": "s2"}, ["markers_unexplained"]),
            ([2, 6, 5], [3, 7, 1], {"session": "s2"}, ["markers_unexplained"]),
            ([2, 6, 5], None, {"session": "s2"}, ["markers_unexplained"]),
            ([2, 6, 5], [7, 7, 1], {"session": None}, ["markers_unexplained"]),
            ([2, 6, 5], [7, 7, 1], {}, []),
        ):
            with self.subTest(a=a, b=b, session=session):
                self.tearDown()
                self.setUp()
                self.write(
                    [
                        call("operator", "status", 100, marks([2, 3, 2], None) | {"journal": HEAD}),
                        call(
                            "a",
                            "submit",
                            150,
                            {"ok": True, "id": "r2", "signals": {"b": "queued"}},
                            session="s1",
                        ),
                        call("b", "worklist", 250, shown, **session),
                        call("operator", "status", 300, marks(a, b) | {"journal": seven}),
                    ]
                )
                status, out = self.check()
                self.assertEqual(status, 1 if findings else 0, out)
                self.assertEqual([r["notes"] for r in self.rows()][-1], findings)
                if not findings and session:
                    self.assertEqual([r.get("session") for r in self.rows()][1:3], ["s1", "s2"])
                    page = (self.folder / "monitor" / "report.md").read_text("utf-8")
                    self.assertIn("| b | s2 | 1 |", page)
                    self.assertIn(
                        "| p1 | rounds/p1/003.json | b | marker s2 | events 1 | events 1 |", page
                    )

    def test_plant_a_shared_marker_and_two_sessions_at_once_are_flagged(self) -> None:
        def status(at: int, shared: list[str], b: list[dict[str, Any]]) -> dict[str, Any]:
            people = {"a": {"markers": [{"marker": "s1", "first": 4, "last": 4, "events": 1}]}}
            document = {"ok": True, "participants": people | {"b": {"markers": b}}}
            return call("operator", "status", at, document | {"shared_markers": shared})

        one = {"ok": True, "received": [{"id": "r1", "label": "a-1"}]}
        s1 = [{"marker": "s1", "first": 5, "last": 5, "events": 1}]
        crossed = [
            {"marker": "s3", "first": 5, "last": 9, "events": 2},
            {"marker": "s2", "first": 6, "last": 6, "events": 1},
        ]
        for planted, findings in (
            (status(300, ["s1"], s1), ["shared_marker"]),
            (status(300, [], s1), ["markers_unexplained"]),
            (status(300, ["s1"], crossed), ["sessions_overlap", "shared_marker"]),
            (status(300, [], []), ["markers_unexplained"]),
            (call("b", "receive", 205, one, session="s9"), ["sessions_overlap"]),
        ):
            with self.subTest(findings=findings, at=planted["start_ms"]):
                self.tearDown()
                self.setUp()
                self.write(
                    [
                        call("a", "receive", 100, one, session="s1"),
                        call("b", "receive", 200, one, session="s1", end_ms=250),
                        planted,
                    ]
                )
                status_, out = self.check()
                self.assertEqual(status_, 1, out)
                self.assertEqual([r["notes"] for r in self.rows()][-1], findings, out)

    def test_baseline_each_phase_is_its_own_commons_when_asked(self) -> None:
        fork = {"position": 4, "hash": "b" * 64}
        self.write(clean_round(), phase="p1")
        self.write(
            [
                call("operator", "status", 110, {"ok": True, "journal": HEAD}, source="observer"),
                call("a", "artifact", 130, {"ok": True}, argv=["/x/a", "artifact", "put", "f"]),
                call("operator", "status", 450, {"ok": True, "journal": fork}, source="observer"),
            ],
            phase="p2",
        )
        status, out = self.check()
        self.assertEqual(status, 1, out)
        status, out = self.check("--each-phase")
        self.assertEqual(status, 0, out)
        self.assertEqual({n for row in self.rows() for n in row["notes"]}, set(), out)

    def test_plant_a_session_that_is_not_text_or_null_exits_2(self) -> None:
        entry = clean_round()[0]
        entry["session"] = 7
        self.write([entry])
        status, out = self.check()
        self.assertEqual(status, 2, out)
        self.assertIn("rounds/p1/000.json: session is not text or null", out)

    def test_baseline_a_successful_read_body_adds_no_event(self) -> None:
        argv = ["/x/first", "read", "r1", "--body"]
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("author", "submit", 150, {"ok": True, "id": "r1"}),
                call("first", "read", 170, "9" * 60000, argv=argv),
                call("operator", "status", 200, {"ok": True, "journal": HEAD4}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| 3 | 4 | 1 | author submit |", page)

    def test_plant_each_finding_is_flagged_on_its_call(self) -> None:
        moved = {"position": 4, "hash": "b" * 64}
        grown = {"position": 5, "hash": "d" * 64}
        jumped = {"position": 6, "hash": "e" * 64}
        back = {"position": 2, "hash": "c" * 64}
        failed = {"ok": False, "failure": {"code": "audit_failed", "committed": "no", "detail": ""}}
        unknown = {"ok": False, "failure": {"code": "storage_error", "committed": "unknown"}}
        signal = {"ok": True, "signal": {"to": "first", "nonce": "n", "outcome": "unknown"}}
        refusal = {"ok": False, "refusal": {"code": "not_enrolled", "detail": ""}}
        cases: dict[str, dict[str, Any]] = {
            "chain_hash_moved": call("operator", "status", 600, {"ok": True, "journal": moved}),
            "chain_hash_stuck": call("operator", "status", 600, {"ok": True, "journal": grown}),
            "chain_back": call("operator", "status", 600, {"ok": True, "journal": back}),
            "journal_invalid": call(
                "operator", "status", 600, {"ok": True, "journal": {"position": "x", "hash": "h"}}
            ),
            "journal_unexplained": call("operator", "status", 600, {"ok": True, "journal": jumped}),
            "audit_failed": call("operator", "audit", 600, failed, exit=3),
            "unknown_outcome": call("author", "submit", 600, unknown, exit=4),
            "signal_unknown": call("author", "signal", 600, signal),
            "exit_mismatch": call("author", "submit", 600, refusal, exit=0),
            "unreadable": call("author", "submit", 600, "Traceback (most recent call last)"),
            "usage": call("author", "submit", 600, {"ok": False, "usage": "x"}, exit=64),
            "stderr": call("author", "submit", 600, {"ok": True}, stderr="draft_error: x\n"),
            "draft_after_read": call(
                "first", "drafts", 600, {"ok": True, "drafts": [{"id": "r1"}]}
            ),
        }
        for code, planted in cases.items():
            with self.subTest(code=code):
                self.tearDown()
                self.setUp()
                self.write([*clean_round(), planted])
                status, out = self.check()
                self.assertEqual(status, 1, out)
                flagged = {n for row in self.rows() for n in row["notes"]}
                also = {"journal_unexplained"} if code == "chain_hash_stuck" else set()
                self.assertEqual(flagged, {code} | also, out)

    def test_plant_a_success_without_its_list_is_unreadable_never_a_crash(self) -> None:
        cases: dict[str, tuple[str, dict[str, Any]]] = {
            "items null": ("worklist", {"ok": True, "items": None}),
            "items object": ("worklist", {"ok": True, "items": {}}),
            "items missing": ("worklist", {"ok": True}),
            "received null": ("receive", {"ok": True, "received": None}),
            "drafts null": ("drafts", {"ok": True, "drafts": None}),
        }
        for name, (command, document) in cases.items():
            with self.subTest(case=name):
                self.tearDown()
                self.setUp()
                self.write([*clean_round(), call("first", command, 600, document)])
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertNotIn("Traceback", out)
                last = self.rows()[-1]
                self.assertEqual((last["outcome"], last["notes"]), ("unreadable", ["unreadable"]))

    def test_baseline_a_help_reply_needs_no_list_and_changes_no_state(self) -> None:
        listed = {"ok": True, "drafts": [{"id": "d1"}]}
        calls = [call("first", "drafts", 500, listed)]
        for n, command in enumerate(("worklist", "receive", "drafts")):
            shown = {"ok": True, "help": f"usage: axs {command}"}
            argv = ["/example/bin/first", command, "--help"]
            calls.append(call("first", command, 600 + 20 * n, shown, argv=argv))
        self.write([*clean_round(), *calls])
        status, out = self.check()
        self.assertEqual(status, 0, out)
        self.assertEqual([r["outcome"] for r in self.rows()[-3:]], ["success"] * 3)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| first | help | 3 |", page)
        self.assertIn("| first | 6 | 0 | 1 | 0 | 0 |", page)
        self.assertIn("- first: d1", page)

    def test_expanded_check_help_is_a_read(self) -> None:
        shown = {
            "ok": True,
            "help": "usage: axs check",
            "example": "check",
            "steps": ["Read each item."],
            "purpose": "Check direct work.",
            "limit": "Default 8",
        }
        argv = ["/example/bin/first", "check", "-h"]
        self.write([*clean_round(), call("first", "check", 600, shown, argv=argv)])
        status, out = self.check()
        self.assertEqual(status, 0, out)
        self.assertEqual(self.rows()[-1]["outcome"], "success")

    def test_plant_a_help_reply_with_a_malformed_list_stays_unreadable(self) -> None:
        cases = {
            "check": {"ok": True, "help": "usage: axs check", "steps": [], "items": {}},
            "worklist": {"ok": True, "help": "usage: axs worklist", "items": None},
            "receive": {"ok": True, "help": 1},
            "drafts": {"ok": True, "help": "usage: axs drafts", "drafts": {}},
        }
        for command, document in cases.items():
            with self.subTest(command=command):
                self.tearDown()
                self.setUp()
                self.write([*clean_round(), call("first", command, 600, document)])
                status, out = self.check()
                self.assertEqual(status, 1, out)
                last = self.rows()[-1]
                self.assertEqual((last["outcome"], last["notes"]), ("unreadable", ["unreadable"]))

    def test_baseline_a_reply_of_another_command_needs_no_list(self) -> None:
        reception = {"state": "received", "received": {"position": 2, "at_ms": 210}}
        receipt = {"ok": True, "record": {"id": "r1"}, "recipients": {"first": reception}}
        self.write([*clean_round(), call("first", "receipt", 600, receipt)])
        status, out = self.check()
        self.assertEqual(status, 0, out)
        self.assertEqual(self.rows()[-1]["outcome"], "success")

    def test_plant_an_incomplete_entry_exits_2_naming_it(self) -> None:
        entry = clean_round()[0]
        del entry["end_ms"]
        self.write([entry])
        status, out = self.check()
        self.assertEqual(status, 2, out)
        self.assertIn("rounds/p1/000.json: missing end_ms", out)

    def test_plant_a_source_that_is_not_text_exits_2_naming_it(self) -> None:
        for key in ("source", "command"):
            with self.subTest(key=key):
                self.tearDown()
                self.setUp()
                entry = clean_round()[0]
                entry[key] = []
                self.write([entry])
                status, out = self.check()
                self.assertEqual(status, 2, out)
                self.assertIn(f"rounds/p1/000.json: {key} is not text", out)

    def test_plant_an_empty_call_file_is_an_open_call_from_its_name(self) -> None:
        self.write(clean_round())
        later = {"ok": True, "journal": {"position": 5, "hash": "e" * 64}}
        folder = self.folder / "rounds" / "p1"
        (folder / "006.json").write_text(
            json.dumps(call("operator", "status", 900, later, source="observer")), "utf-8"
        )
        (folder / f"{450 * 1_000_000}-plugin-test-{'a' * 32}.json").write_text("", "utf-8")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        rows = {row["call"].rsplit("/", 1)[1]: row for row in self.rows()}
        opened = rows[f"{450 * 1_000_000}-plugin-test-{'a' * 32}.json"]
        self.assertEqual(opened["participant"], "plugin-test")
        self.assertEqual((opened["start_ms"], opened["end_ms"], opened["exit"]), (450, None, None))
        self.assertEqual((opened["outcome"], opened["notes"]), ("open", ["open_call"]))
        self.assertEqual(sum(1 for row in rows.values() if row["notes"]), 1, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| p1 | 3 | 4 | 1 | first receive |", page)
        self.assertIn("| p1 | 4 | 5 | ? | plugin-test - |", page)

    def test_plant_an_empty_call_file_without_a_start_in_its_name_exits_2(self) -> None:
        self.write(clean_round())
        (self.folder / "rounds" / "p1" / "late.json").write_text("", "utf-8")
        status, out = self.check()
        self.assertEqual(status, 2, out)
        self.assertIn("rounds/p1/late.json: empty, and its name gives no start", out)

    def test_plant_no_rounds_folder_exits_2(self) -> None:
        self.folder.mkdir()
        status, out = self.check()
        self.assertEqual(status, 2, out)
        self.assertIn("no rounds folder", out)

    def test_baseline_reports_are_not_calls_and_nanoseconds_order_the_rows(self) -> None:
        calls = clean_round()
        calls[1]["start_ns"] = calls[2]["start_ns"] + 1
        calls[1]["end_ns"] = calls[2]["end_ns"] + 1
        calls[1]["stdout"] = reply({"ok": True, "journal": HEAD4, "records": 1})
        self.write(calls)
        reports = self.folder / "rounds" / "p1" / "reports"
        reports.mkdir()
        (reports / "timing.json").write_text("not a call", encoding="utf-8")
        status, out = self.check()
        self.assertEqual(status, 0, out)
        rows = self.rows()
        self.assertEqual(len(rows), 6)
        self.assertEqual([r["command"] for r in rows[:3]], ["submit", "receive", "status"])

    def test_plant_a_gap_is_flagged_and_not_given_an_exit(self) -> None:
        gap = call("first", "receive", 600, "", exit=None, stdout=None, stderr=None)
        self.write([*clean_round(), gap])
        status, out = self.check()
        self.assertEqual(status, 1, out)
        last = self.rows()[-1]
        self.assertEqual((last["outcome"], last["exit"], last["notes"]), ("gap", None, ["gap"]))

    def test_baseline_a_set_signal_none_may_append_nothing(self) -> None:
        removed = {"ok": True, "participant": "first", "signals": False}
        self.write(
            [
                call("operator", "status", 100, {"ok": True, "journal": HEAD}, source="observer"),
                call("operator", "set-signal", 150, removed, source="operator", observer=False),
                call("operator", "status", 200, {"ok": True, "journal": HEAD}, source="observer"),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        self.assertEqual([r["notes"] for r in self.rows()], [[], [], []])

    def test_plant_only_a_refusal_after_the_enrollment_is_kept_under_the_caller(self) -> None:
        def people(kept: dict[str, Any]) -> dict[str, Any]:
            return {"b": {"refusals": {"by_command": kept}}}

        def refusal(code: str) -> dict[str, Any]:
            return {"ok": False, "refusal": {"code": code, "detail": ""}}

        for code, kept, findings in (
            ("not_enrolled", {}, []),
            ("invalid_argument", {}, ["refusals_unexplained"]),
            ("invalid_argument", {"receive": {"invalid_argument": 1}}, []),
        ):
            with self.subTest(code=code, kept=kept):
                self.tearDown()
                self.setUp()
                first = {"ok": True, "journal": HEAD, "participants": people({})}
                last = {"ok": True, "journal": HEAD, "participants": people(kept)}
                self.write(
                    [
                        call("operator", "status", 100, first, source="observer"),
                        call("b", "receive", 200, refusal(code), exit=2),
                        call("operator", "status", 300, last, source="observer"),
                    ]
                )
                status, out = self.check()
                self.assertEqual(status, 1 if findings else 0, out)
                self.assertEqual([r["notes"] for r in self.rows()][-1], findings)

    def test_baseline_a_lost_worklist_does_not_prove_a_shared_marker(self) -> None:
        one = {"ok": True, "received": [{"id": "r1", "label": "a-1"}]}
        a = {"markers": [{"marker": "s1", "first": 4, "last": 4, "events": 1}]}
        people = {"a": a, "b": {"markers": []}}
        document = {"ok": True, "participants": people, "shared_markers": []}
        self.write(
            [
                call("a", "receive", 100, one, session="s1"),
                call("b", "worklist", 200, "", exit=74, session="s1"),
                call("operator", "status", 300, document),
            ]
        )
        self.check()
        self.assertEqual([r["notes"] for r in self.rows()][-1], [])

    def test_baseline_the_text_null_and_an_unset_marker_are_two_rows(self) -> None:
        empty = {"ok": True, "items": []}
        self.write(
            [
                call("b", "worklist", 100, empty, session="null"),
                call("b", "worklist", 200, empty, session=None),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        page = (self.folder / "monitor" / "report.md").read_text("utf-8")
        self.assertIn("| b | null | 1 |\n| b | (unset) | 1 |", page)

    def test_baseline_signals_that_are_not_a_mapping_leave_the_cue_undecided(self) -> None:
        self.write(
            [
                call("a", "submit", 100, {"ok": True, "id": "r1", "signals": ["queued"]}),
                call("a", "submit", 200, {"ok": True, "id": "r2", "signals": {"b": "queued"}}),
            ]
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)
        self.assertEqual([r["notes"] for r in self.rows()], [[], []])

    def test_baseline_a_watch_that_found_nothing_new_is_a_read(self) -> None:
        sent = {"ok": True, "signal": {"to": "b", "nonce": "f" * 16, "outcome": "queued"}}
        for outcome, exit_, findings in (
            ({"ok": True, "new": 0, "worklist": 0}, 1, []),
            (
                {"ok": False, "refusal": {"code": "invalid_argument", "detail": ""}},
                2,
                ["skip_unexplained"],
            ),
        ):
            with self.subTest(exit=exit_):
                self.tearDown()
                self.setUp()
                self.write(
                    [
                        call("a", "signal", 100, sent),
                        call("b", "watch", 150, outcome, exit=exit_),
                        call(
                            "a", "submit", 200, {"ok": True, "id": "r2", "signals": {"b": "queued"}}
                        ),
                    ]
                )
                status, out = self.check()
                self.assertEqual(status, 1 if findings else 0, out)
                self.assertEqual([r["notes"] for r in self.rows()][-1], findings)

    def test_baseline_each_phase_groups_by_folder_not_by_the_phase_label(self) -> None:
        fork = {"position": 4, "hash": "b" * 64}
        self.write([entry | {"phase": "shared"} for entry in clean_round()], phase="p1")
        self.write(
            [
                call("operator", "status", 110, {"ok": True, "journal": HEAD}, source="observer"),
                call("a", "artifact", 130, {"ok": True}, argv=["/x/a", "artifact", "put", "f"]),
                call("operator", "status", 450, {"ok": True, "journal": fork}, source="observer"),
            ],
            phase="p2",
        )
        for entry in (self.folder / "rounds" / "p2").glob("*.json"):
            entry.write_text(
                json.dumps(json.loads(entry.read_text("utf-8")) | {"phase": "shared"}), "utf-8"
            )
        status, out = self.check("--each-phase")
        self.assertEqual(status, 0, out)
        self.assertEqual({n for row in self.rows() for n in row["notes"]}, set(), out)


if __name__ == "__main__":
    unittest.main()
