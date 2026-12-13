from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.sim.replay import read_rows, replay_plan, schedule_from_rows
from tools.sim.test_cut_group import capture


def example(result="pass"):
    header, step, *_, footer = capture(2)
    header["limits"] = {
        "max_commands": 1,
        "history_seconds": 3,
        "command_seconds": 2,
        "output_bytes": 1024,
    }
    footer.update(result=result, censored=result == "censored", completed_commands=1)
    return [header, step, footer]


def audit(reply):
    return {
        "observation": "completed",
        "exit_status": 0,
        "reply": reply,
        "stdout": json.dumps(reply) + "\n",
    }


class HistoryEvidence(unittest.TestCase):
    def refuses(self, rows, reason):
        for exact in (True, False):
            with self.subTest(exact=exact), self.assertRaisesRegex(ValueError, reason):
                replay_plan(rows, exact=exact)

    def test_timing_samples_apply_even_without_a_complete_capture(self):
        for result in ("pass", "fail", "censored"):
            for key in ("elapsed_ms", "started_ms", "ended_ms"):
                for invalid in (-1, "x", True):
                    rows = example(result)
                    rows[1][key] = invalid
                    self.refuses(rows, key)

    def test_retained_count_checks_every_result(self):
        for result in ("pass", "fail", "censored"):
            for count in (0, 2, True, 1.0, None):
                with self.subTest(result=result, count=count):
                    rows = example(result)
                    rows[-1]["completed_commands"] = count
                    self.refuses(rows, "completed_commands")

    def test_pass_requires_the_whole_custom_schedule(self):
        rows = example()
        self.assertEqual(len(schedule_from_rows(rows)[2]), 1)
        for planned in (2, 0, True, 1.0, None, 1001):
            rows[0]["limits"]["max_commands"] = planned
            self.refuses(rows, "max_commands")

    def test_a_real_failure_can_stop_before_the_plan(self):
        for result in ("fail", "censored"):
            rows = example(result)
            rows[0]["limits"]["max_commands"] = 2
            self.assertEqual(len(replay_plan(rows, exact=result == "fail")[0][2]), 1)
            rows[0]["limits"]["max_commands"] = 0
            self.refuses(rows, "max_commands")

    def test_result_must_agree_with_censorship_and_failures(self):
        for change in (
            {"result": "maybe"},
            {"censored": 0},
            {"result": "censored"},
            {"censored": True},
            {"failures": {}},
            {"failures": [{"step": 0, "check": "test"}]},
        ):
            rows = example()
            rows[-1].update(change)
            self.refuses(rows, "footer")
        for failure in (
            [],
            [{}],
            [{"step": True, "check": "test"}],
            [{"step": 2, "check": "test"}],
            [{"step": 0, "check": ""}],
            [{"step": 0, "check": "test", "detail": []}],
        ):
            rows = example("fail")
            rows[-1]["failures"] = failure
            self.refuses(rows, "failure")

    def test_recorded_audit_must_agree_with_success_and_raw_output(self):
        reply = {"ok": True, "audit": "pass", "position": 1, "hash": "a" * 64}
        rows = example()
        rows[-1]["audit"] = audit(reply)
        schedule_from_rows(rows)
        for invalid in (
            None,
            {},
            audit(dict(reply, audit="fail")),
            audit(reply) | {"exit_status": False},
            audit(reply) | {"stdout": "{}\n"},
            audit(reply) | {"observation": "timeout"},
        ):
            rows[-1]["audit"] = invalid
            self.refuses(rows, "audit|reply|capture")

    def test_row_roles_and_seed(self):
        rows = example()
        for row in ({"type": "header"}, {"type": "discard"}, {"type": "observation", "index": 9}):
            self.refuses([rows[0], row, *rows[1:]], "row|observation")
        for change in ({"type": "step"}, {"seed": 2**63}, {"seed": -(2**63) - 1}):
            self.refuses([rows[0] | change, *rows[1:]], "header|seed")

    def test_limits_are_typed_and_finite(self):
        for key, value in (
            ("history_seconds", float("inf")),
            ("history_seconds", -1),
            ("command_seconds", 0),
            ("command_seconds", True),
            ("output_bytes", 0),
            ("output_bytes", 1.5),
        ):
            rows = example()
            rows[0]["limits"][key] = value
            self.refuses(rows, key)

    def test_source_and_artifact_metadata(self):
        rows = example()
        manifest = {"head": "b" * 40, "dirty": False, "sha256": {"tools/sim/run.py": "a" * 64}}
        rows[0].update(source=manifest, runner_sha256={"run.py": "a" * 64})
        schedule_from_rows(rows)
        for change in (
            {"head": "xyz"},
            {"dirty": 0},
            {"sha256": {"file": "!"}},
            {"sha256": {"tools/sim/run.py": "c" * 64}},
        ):
            self.refuses([rows[0] | {"source": manifest | change}, *rows[1:]], "source|digest")
        for change in (
            {"inputs": []},
            {"inputs": [{"filename": "other"}]},
            {"runner_sha256": []},
            {"runner_sha256": {"run.py": "z" * 64}},
        ):
            self.refuses([rows[0] | change, *rows[1:]], "inputs|digest")

    def test_fault_is_an_exact_pair_and_arguments_have_no_nul(self):
        rows = example()
        rows[1]["fault"] = {"kind": None, "env": "AXS_FAULT=None"}
        self.refuses(rows, "fault")
        rows[1].update(fault=None, command=["version", "\x00"])
        self.refuses(rows, "command")

    def test_non_json_numbers_never_reach_a_plan(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.jsonl"
            for value in ("NaN", "Infinity", "-Infinity", "1e999"):
                path.write_text('{"extra":' + value + "}\n", encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_rows(path)

    def test_reconstructed_launch_and_journal_must_match(self):
        rows = example()
        head = {"position": 1, "hash": "a" * 64}
        reply = {"ok": True}
        step = rows[1]
        step.update(
            audit(reply),
            injected_crash=False,
            journal_before=None,
            journal_after=head,
            bindings={"COMMONS": "/test/commons", "PYTHON": "/test/python"},
            argv=step["command"],
        )
        observed = audit({"ok": True, "journal": head}) | {
            "type": "observation",
            "role": "after",
            "index": 0,
        }
        rows.insert(1, observed)
        rows[-1].update(audit=audit({"ok": True, "audit": "pass", **head}), failures=[])
        schedule_from_rows(rows)
        self.refuses([rows[0] | {"limits": {"output_bytes": 1}}, *rows[1:]], "output_bytes")
        for state in ("timeout", "output_limit", "launch_error", "invalid_utf8"):
            changed = observed | {"observation": state}
            self.refuses([rows[0], changed, step, rows[-1]], "incomplete journal observation")
        self.refuses([*rows[:-1], example()[-1]], "lacks audit")
        for change, reason in (
            ({"argv": ["version"]}, "argv"),
            ({"bindings": {"COMMONS": "relative", "PYTHON": "/test/python"}}, "bindings"),
            ({"signal_capture": ["cue"]}, "signal_capture"),
            ({"elapsed_ms": True}, "elapsed_ms"),
            ({"journal_after": dict(head, position=True)}, "observations"),
            ({"stdout": "{}\n"}, "reply differs"),
            ({"injected_crash": True}, "unexpected crash"),
        ):
            with self.subTest(change=change):
                self.refuses([rows[0], observed, step | change, rows[-1]], reason)
        wrong = audit({"ok": True, "audit": "pass", "position": 2, "hash": head["hash"]})
        self.refuses([*rows[:-1], rows[-1] | {"audit": wrong}], "audited journal")
        self.refuses(
            [
                *rows[:-1],
                rows[-1]
                | {"result": "fail", "failures": [{"step": 1, "check": "G10_final_audit"}]},
            ],
            "audit",
        )

    def test_uncensored_footer_requires_completed_acquisition(self):
        for result in ("pass", "fail", "censored"):
            for state in ("timeout", "launch_error", "output_limit"):
                rows = example(result)
                rows[1]["observation"] = state
                if result == "censored":
                    self.assertEqual(replay_plan(rows, exact=False)[1]["source"], "censored")
                else:
                    self.refuses(rows, "incomplete")

    def test_audit_timeout_is_not_an_ordinary_failure(self):
        rows = example("fail")
        rows[-1]["failures"] = [{"step": 1, "check": "G10_final_audit"}]
        final = {"observation": "completed", "exit_status": 3, "reply": None, "stdout": ""}
        rows[-1]["audit"] = final
        schedule_from_rows(rows)
        for state in ("timeout", "launch_error", "output_limit", "invalid_utf8"):
            rows[-1]["audit"] = final | {"observation": state, "exit_status": -9}
            self.refuses(rows, "audit")
            censored = rows[-1] | {"result": "censored", "censored": True}
            self.assertEqual(
                replay_plan([*rows[:-1], censored], exact=False)[1]["source"], "censored"
            )

    def test_incomplete_run_cannot_be_described_as_an_early_failure(self):
        rows = example("fail")
        for problem in (
            {"step": 0, "check": "G10_final_audit"},
            {"step": 1, "check": "runner_incomplete"},
        ):
            rows[-1]["failures"] = [problem]
            self.refuses(rows, "failure")
