from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from tools.sim.paths import named, new_run
from tools.sim.replay import replay_plan, schedule_from_rows
from tools.sim.run import main
from tools.sim.schedule import Operation


def capture(width, *, footer=True):
    init = Operation(None, ["init", "--commons", "${COMMONS}", "--name", "test"])
    ops = [init] + [
        Operation(None, ["status", "--commons", "${COMMONS}"], batch=batch)
        for batch in [4, 4] + [6] * width
    ]
    rows = [
        {
            "type": "header",
            "format": "axs-history-1",
            "seed": 1,
            "participants": ["peer-0", "peer-1", "peer-2"],
        }
    ]
    rows.extend(
        {"type": "step", "index": i, "observation": "completed", **op.document()}
        for i, op in enumerate(ops)
    )
    if footer:
        rows.append({"type": "footer", "result": "censored", "censored": True})
    return rows


class CutGroup(unittest.TestCase):
    def test_exact_reader_rejects_ambiguous_groups(self):
        for width in (1, 2, 10, 15, 16):
            for footer in (True, False):
                with (
                    self.subTest(width=width, footer=footer),
                    self.assertRaisesRegex(ValueError, "batch 6"),
                ):
                    schedule_from_rows(capture(width, footer=footer))

    def test_completed_capture_and_command_only_schedule_keep_groups(self):
        rows = capture(2, footer=False)
        authored = [{k: v for k, v in r.items() if k != "observation"} for r in rows]
        for result in ("pass", "fail"):
            complete = [*rows, {"type": "footer", "result": result, "censored": False}]
            self.assertEqual(schedule_from_rows(complete), schedule_from_rows(authored))
        self.assertEqual([o.batch for o in schedule_from_rows(authored)[2]], [None, 4, 4, 6, 6])

    def test_incomplete_capture_ending_in_a_serial_command_still_needs_prefix(self):
        for footer in (True, False):
            rows = capture(3, footer=footer)
            rows[6]["batch"] = None
            with self.subTest(footer=footer), self.assertRaisesRegex(ValueError, "incomplete"):
                schedule_from_rows(rows)
            schedule, notice = replay_plan(rows, exact=False)
            self.assertEqual([o.batch for o in schedule[2]], [None, 4, 4, 6, 6, None])
            self.assertEqual(notice["retained_commands"], 6)
            self.assertEqual(notice["replayed_commands"], 6)
            self.assertNotIn("omitted_batch", notice)

    def test_no_whole_prefix_refuses(self):
        header, *steps, footer = capture(2)
        tail = [dict(row, index=i) for i, row in enumerate(steps[-2:])]
        with self.assertRaisesRegex(ValueError, "batch 6"):
            replay_plan([header, *tail, footer], exact=False)

    def test_untrusted_tail_still_gets_full_input_checks(self):
        for change in (
            {"command": ["status", "--commons", "outside"]},
            {"batch": 6.0},
            {"batch": 4},
            {"command": ["enroll", "--commons", "${COMMONS}", "peer-1"]},
        ):
            rows = capture(2)
            rows[-2].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                replay_plan(rows, exact=False)
        with self.assertRaisesRegex(ValueError, "sixteen"):
            replay_plan(capture(17), exact=False)

    def test_partial_group_never_weakens_a_preceding_group(self):
        rows = capture(2)
        rows[2]["batch"] = None
        with self.assertRaisesRegex(ValueError, "two to sixteen"):
            replay_plan(rows, exact=False)

    def invoke(self, rows, *flags):
        folder = new_run("cut")
        path = named("seed-1.jsonl", folder)
        data = "".join(json.dumps(row) + "\n" for row in rows)
        path.write_text(data, encoding="utf-8")
        with (
            patch("sys.argv", ["run", "--replay", folder.name, "--seconds", "15", *flags]),
            redirect_stdout(io.StringIO()) as output,
        ):
            status = main()
        self.assertEqual(path.read_text(encoding="utf-8"), data)
        return status, [json.loads(s) for s in output.getvalue().splitlines()]

    def test_default_never_starts_a_partial_replay(self):
        with patch("tools.sim.run.History") as history:
            status, messages = self.invoke(capture(10))
            history.assert_not_called()
        self.assertEqual(status, 2)
        self.assertEqual(len(messages), 1)
        self.assertIn("batch 6", messages[-1]["error"])

    def test_prefix_shrink_summary_keeps_its_scope(self):
        failure = {"result": "fail", "completed_commands": 1, "failures": [{"step": 0}]}
        with patch("tools.sim.run.History.run", return_value=failure):
            status, messages = self.invoke(capture(10), "--prefix", "--shrink", "--seconds", "45")
        self.assertEqual(status, 1)
        self.assertEqual(len(messages), 3)
        self.assertTrue(messages[-1]["reproduced"])
        for message in messages:
            self.assertEqual(message["replay_prefix"]["retained_commands"], 13)
            self.assertEqual(message["replay_prefix"]["replayed_commands"], 3)
            self.assertNotIn("result", message)

    def test_cli_reports_prefix_without_replaying_cut_group(self):
        for width, footer in ((1, True), (10, True), (15, False)):
            with self.subTest(width=width, footer=footer):
                status, messages = self.invoke(capture(width, footer=footer), "--prefix")
                self.assertEqual(status, 1)
                folder = named(messages[0]["prefix_run"])
                summary = json.loads(named("summary.json", folder).read_text(encoding="utf-8"))
                notice = {
                    "omitted_batch": 6,
                    "retained_members": width,
                    "retained_commands": 3 + width,
                    "replayed_commands": 3,
                    "source": "censored" if footer else "missing_footer",
                }
                for message in [*messages, summary]:
                    self.assertEqual(message["replay_prefix"], notice)
                    self.assertTrue({"result", "runs", "run"}.isdisjoint(message))
                self.assertEqual(messages[-1]["prefix_result"], "checks_satisfied")
                self.assertNotIn('"pass"', json.dumps(messages))
                self.assertEqual(summary["prefix_runs"][0]["completed_commands"], 3)
                self.assertEqual(summary["prefix_runs"][0]["prefix_result"], "checks_satisfied")
                self.assertEqual(summary["prefix_runs"][0]["audit"]["reply"]["audit"], "pass")

    def test_wrong_count_stops_both_modes_before_launch(self):
        rows = capture(2)
        rows[-1]["completed_commands"] = 6
        for flags in ((), ("--prefix",)):
            with patch("tools.sim.run.History") as history:
                status, messages = self.invoke(rows, *flags)
                history.assert_not_called()
            self.assertEqual(status, 2)
            self.assertEqual(len(messages), 1)
            self.assertIn("completed_commands", messages[0]["error"])
