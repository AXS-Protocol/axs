"""Framing, the exit-4 next, row addressing and selections refuse what they must."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.monitor.read import keeps_marker, observe
from tools.verify.judge import (
    Axs,
    Ledger,
    asks_body,
    body_matches_status,
    into_sink,
    newest_row,
    sql_with,
    submitted_id,
)
from tools.verify.judge import main as judge_main
from tools.verify.plants import main as plants_main
from tools.verify.sweeps import ROOT, SweepFailedError, sweep_dependencies
from tools.verify.sweeps import main as sweeps_main

ID = "0b6f4a52-2c37-4d47-9a51-3c8fb1d0e4a1"
OTHER = "5d0b1c39-8f0e-4b8a-b7a3-1f2e3d4c5b6a"


class Framing(unittest.TestCase):
    def framed(
        self, full: list[str], status: int, obj: object, *, indent: int | None = 2
    ) -> list[str]:
        x = Axs(ROOT / "src", ROOT)
        x.ledger = Ledger()
        x.frame(full, status, (json.dumps(obj, indent=indent) + "\n").encode(), b"")
        return x.ledger.framing

    def test_two_space_output_passes(self) -> None:
        self.assertEqual(self.framed(["version"], 0, {"ok": True, "axs": 1}), [])

    def test_compact_output_fails(self) -> None:
        self.assertTrue(self.framed(["version"], 0, {"ok": True, "axs": 1}, indent=None))
        self.assertTrue(self.framed(["version"], 0, {"ok": True, "axs": 1}, indent=4))

    def test_indentation_is_judged_not_escapes_or_spacing(self) -> None:
        x = Axs(ROOT / "src", ROOT)
        x.ledger = Ledger()
        for text in (
            '{\n  "ok": true,\n  "x": "a\\/b"\n}\n',
            '{\n  "ok":true,\n  "x":"\\u00e9"\n}\n',
        ):
            x.frame(["version"], 0, text.encode(), b"")
        self.assertEqual(x.ledger.framing, [])

    def test_nan_and_infinities_are_not_json(self) -> None:
        x = Axs(ROOT / "src", ROOT)
        x.ledger = Ledger()
        for constant in ("NaN", "Infinity", "-Infinity"):
            x.frame(["version"], 0, f'{{\n  "ok": true,\n  "x": {constant}\n}}\n'.encode(), b"")
        self.assertEqual(len(x.ledger.framing), 3)

    def test_read_body_success_is_the_body_alone(self) -> None:
        """Sections 6.1 and 7: the one success that is not JSON."""
        x = Axs(ROOT / "src", ROOT)
        x.ledger = Ledger()
        command = ["read", ID, "--body"]
        for body in (b"ends in a newline\n", b"\x01" * 65_536, "é".encode(), b"{}"):
            x.frame(command, 0, body, b"")
        self.assertEqual(x.ledger.framing, [])
        for body in (b"", b"\xff", b"x" * 65_537, b" \n", b"a\x00b"):
            x.ledger = Ledger()
            x.frame(command, 0, body, b"")
            self.assertEqual(len(x.ledger.framing), 1, body[:8])

    def test_read_body_refusal_and_plain_read_stay_json(self) -> None:
        refusal = {"ok": False, "refusal": {"code": "unknown_record", "detail": "x"}}
        self.assertEqual(self.framed(["read", ID, "--body"], 2, refusal), [])
        x = Axs(ROOT / "src", ROOT)
        x.ledger = Ledger()
        x.frame(["read", ID, "--body"], 2, b"not json", b"")
        x.frame(["read", ID], 0, b"the body", b"")
        self.assertEqual(len(x.ledger.framing), 2)

    def test_a_pipe_smaller_than_the_room_is_emptied_not_read_past(self) -> None:
        """P10's setup must not raise BlockingIOError on a pipe holding less than ROOM."""
        x = Axs(ROOT / "src", ROOT)
        with mock.patch("tools.verify.judge.ROOM", 10_000_000):  # more than any pipe holds
            reply, got = into_sink(x, ["version"], None, "default", "full")
        self.assertEqual(reply.exit, 0, reply.err)
        self.assertTrue(got.startswith(b"{"))

    def test_exit_74_is_a_part_and_one_line(self) -> None:
        """Section 10: any part on standard output, one stderr line."""
        x = Axs(ROOT / "src", ROOT)
        for full in (["read", ID, "--body"], ["worklist"], ["submit", "--body", "x"]):
            for part in (b"", b'{\n  "ok": tr', b"\xff\xfe"):
                x.ledger = Ledger()
                x.frame(full, 74, part, b"axs: output not written whole\n")
                self.assertEqual(x.ledger.framing, [], (full, part))
            for err in (b"", b"one\ntwo\n", b" \n"):
                x.ledger = Ledger()
                x.frame(full, 74, b"", err)
                self.assertEqual(len(x.ledger.framing), 1, (full, err))

    def test_help_and_upper_case_ids(self) -> None:
        """read --body --help prints help JSON; an --id is kept in lower case."""
        self.assertFalse(asks_body(["read", ID, "--body", "--help"]))
        self.assertTrue(asks_body(["read", ID, "--body"]))
        upper = "0B6F4A52-2C37-4D47-9A51-3C8FB1D0E4A1"
        for full in (["submit", f"--id={upper}"], ["submit", "--id", upper], ["resubmit", upper]):
            self.assertEqual(submitted_id(full), upper.lower(), full)

    def test_literal_options_are_not_evidence_of_a_marker_override_or_id(self) -> None:
        self.assertIsNone(submitted_id(["ask", "b", "--", f"--id={ID}"]))
        self.assertEqual(submitted_id(["resubmit", "--", ID]), ID)
        self.assertEqual(submitted_id(["ask", "b", "--id", ID, "--", "--id=body"]), ID)
        self.assertTrue(asks_body(["read", "--body", "--", "-h"]))
        self.assertFalse(asks_body(["read", "--", "--body"]))

    def test_monitor_distinguishes_expanded_help_and_literal_option_text(self) -> None:
        entry = {"participant": "b", "start_ms": 1, "end_ms": 2, "exit": 0}
        help_text = json.dumps({"ok": True, "help": "usage", "steps": ["read"]})
        help_call = observe("test", dict(entry, argv=["axs", "check", "-h"], stdout=help_text))
        self.assertEqual((help_call.outcome, help_call.notes), ("success", []))
        args = ["axs", "answer", "a-1", "--", "--commons"]
        body = observe("test", dict(entry, argv=args, stdout='{"ok":true}'))
        self.assertTrue(keeps_marker(body))
        operator = observe(
            "test", dict(entry, argv=["axs", "status", "--commons=x"], stdout='{"ok":true}')
        )
        self.assertFalse(keeps_marker(operator))

    def test_a_non_string_code_is_a_framing_failure_not_a_crash(self) -> None:
        refusal = {"ok": False, "refusal": {"code": [], "detail": "x"}}
        self.assertTrue(self.framed(["receive", "a-1"], 2, refusal))
        failure = {"ok": False, "failure": {"code": {}, "committed": "no", "detail": "x"}}
        self.assertTrue(self.framed(["status"], 3, failure))


class Deadlines(unittest.TestCase):
    def test_each_command_has_its_own_deadline_reply(self) -> None:
        watch = {"ok": True, "new": 0, "worklist": 2}
        waited = {"ok": True, "satisfied": False, "receipt": {}}
        self.assertEqual(body_matches_status(1, watch, ["watch"]), [])
        self.assertEqual(body_matches_status(1, waited, ["await", ID]), [])
        for full, obj in (
            (["watch"], {"ok": True, "satisfied": False}),
            (["watch"], {"ok": True, "new": False, "worklist": 2}),
            (["await", ID], {"ok": True, "new": 0, "worklist": 2}),
            (["await", ID], {"ok": True, "satisfied": False}),
            (["worklist"], watch),
        ):
            with self.subTest(full=full, obj=obj):
                self.assertTrue(body_matches_status(1, obj, full))


class ResubmitNext(unittest.TestCase):
    def failure(self, nxt: str) -> dict[str, object]:
        return {
            "ok": False,
            "failure": {
                "code": "storage_error",
                "committed": "unknown",
                "detail": "x",
                "next": nxt,
            },
        }

    def test_a_submission_must_name_its_own_resubmit(self) -> None:
        full = ["submit", "--to", "b", "--body", "x", "--id", ID]
        self.assertEqual(body_matches_status(4, self.failure(f"axs resubmit {ID}"), full), [])
        self.assertTrue(body_matches_status(4, self.failure("submit again"), full))
        self.assertEqual(body_matches_status(4, self.failure(f"Run axs resubmit {ID}."), full), [])
        both = f"axs resubmit {ID} or axs resubmit {OTHER}"
        self.assertTrue(body_matches_status(4, self.failure(both), full))
        for tail in ("-wrong", "0", "x", "_1"):
            wrong = self.failure(f"axs resubmit {ID}{tail}.")
            self.assertTrue(body_matches_status(4, wrong, full), tail)
        self.assertTrue(body_matches_status(4, self.failure(f"axs resubmit {OTHER}"), full))
        self.assertTrue(body_matches_status(4, self.failure(f"notaxs resubmit {ID}"), full))
        self.assertEqual(body_matches_status(4, self.failure(f"Run axs read {ID}."), full), [])
        for hint in (
            f"axs read {OTHER}",
            f"axs read {ID} or axs resubmit {ID}",
            f"axs read {ID}x",
        ):
            self.assertTrue(body_matches_status(4, self.failure(hint), full), hint)
        no_id = ["submit", "--to", "b", "--body", "x"]
        self.assertEqual(body_matches_status(4, self.failure(f"axs read {ID}"), no_id), [])
        self.assertTrue(body_matches_status(4, self.failure(f"axs read {ID.upper()}"), no_id))
        for two in (
            f"axs resubmit {ID} or axs resubmit {OTHER}",
            f"axs resubmit {ID}, not {OTHER}",
        ):
            no_id = ["submit", "--to", "b", "--body", "x"]
            self.assertTrue(body_matches_status(4, self.failure(two), no_id), two)
        no_id = ["submit", "--to", "b", "--body", "x"]
        self.assertTrue(body_matches_status(4, self.failure(f"axs resubmit {ID.upper()}"), no_id))
        self.assertEqual(body_matches_status(4, self.failure(f"(axs resubmit {ID})"), no_id), [])
        self.assertTrue(
            body_matches_status(4, self.failure(f"axs resubmit {OTHER}"), ["resubmit", ID])
        )

    def test_other_commands_keep_any_next(self) -> None:
        self.assertEqual(body_matches_status(4, self.failure("axs status, then"), ["worklist"]), [])

    def test_a_signal_next_says_status_shows_nothing_and_not_to_repeat(self) -> None:
        before = (
            "Check the commons with axs status. It shows no signal's intent or outcome. "
            "Do not repeat this signal: what waits is in the worklist "
            "whether or not a signal arrives."
        )
        self.assertTrue(body_matches_status(4, self.failure(before), ["signal", "b"]))
        said = (
            "axs status shows no signal's intent or outcome. Read axs receipt RECORD for the "
            "record the signal was about. Do not repeat this signal."
        )
        self.assertEqual(body_matches_status(4, self.failure(said), ["signal", "b"]), [])
        self.assertTrue(body_matches_status(4, self.failure("axs status, then"), ["signal", "b"]))
        # The current text: status shows the participant's signal totals.
        six = (
            "Check the commons with axs status. It shows totals, not the outcome of this "
            "attempt. Read the receipt of the record the signal was about with axs receipt "
            "RECORD. Do not repeat this signal: what waits is in the worklist whether or not a "
            "signal arrives."
        )
        self.assertEqual(body_matches_status(4, self.failure(six), ["signal", "b"]), [])
        half = six.replace("not the outcome", "and the outcome")
        self.assertTrue(body_matches_status(4, self.failure(half), ["signal", "b"]))

    def test_the_id_is_read_from_every_form_the_parser_takes(self) -> None:
        self.assertEqual(
            body_matches_status(4, self.failure(f"axs resubmit {ID}"), ["submit", f"--id={ID}"]),
            [],
        )
        self.assertTrue(
            body_matches_status(4, self.failure(f"axs resubmit {OTHER}"), ["submit", f"--id={ID}"])
        )
        with_enrollment = ["resubmit", "--enrollment", "/e.json", ID]
        self.assertEqual(
            body_matches_status(4, self.failure(f"axs resubmit {ID}"), with_enrollment), []
        )


class Rows(unittest.TestCase):
    def test_a_without_rowid_row_is_addressed_by_its_key(self) -> None:
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.execute(
            "CREATE TABLE r (record TEXT, recipient TEXT, at INTEGER, "
            "PRIMARY KEY (record, recipient)) WITHOUT ROWID"
        )
        con.executemany("INSERT INTO r VALUES (?, ?, ?)", [("a", "x", 1), ("b", "y", 2)])
        found = newest_row(con, "r", "at")
        assert found is not None
        where, (value, *key) = found
        self.assertEqual((value, key), (2, ["b", "y"]))
        self.assertEqual(
            con.execute(sql_with("DELETE FROM {t} WHERE ", t="r") + where, key).rowcount, 1
        )
        self.assertEqual(con.execute("SELECT count(*) FROM r").fetchone()[0], 1)


class Selections(unittest.TestCase):
    def test_unknown_names_are_refused(self) -> None:
        self.assertEqual(judge_main(["--only", "G99"]), 2)
        with mock.patch("tools.verify.plants.tree_of", side_effect=AssertionError("ran on")):
            self.assertEqual(plants_main(["--only", "P99"]), 2)
        self.assertEqual(sweeps_main(["--only", "S9"]), 2)

    def test_s1_fails_without_a_package(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            (Path(tmp) / "pyproject.toml").write_text("[project]\ndependencies = []\n")
            with self.assertRaisesRegex(SweepFailedError, "no axs package"):
                sweep_dependencies(src)


if __name__ == "__main__":
    unittest.main()
