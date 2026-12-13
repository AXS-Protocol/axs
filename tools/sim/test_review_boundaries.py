from __future__ import annotations

import asyncio
import io
import json
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tools.sim.evidence import check_arguments
from tools.sim.invocation import arguments
from tools.sim.paths import ROOT, named, new_run
from tools.sim.process import Capture
from tools.sim.replay import read_capture, replay_plan
from tools.sim.run import main
from tools.sim.runner import History, failures_for, source_identity, strict_object
from tools.sim.schedule import Operation
from tools.sim.test_cut_group import capture
from tools.sim.test_replay import INIT, replay, rows


class RowBoundaries(unittest.TestCase):
    def test_every_byte_cut_before_the_end_of_a_grouped_step(self):
        folder = new_run("splits")
        path = named("seed-1.jsonl", folder)
        header, *steps = capture(2, footer=False)
        row = steps[-1] | {"stdin": 'ä\\"}', "batch_size": 2, "reply": {"ok": True, "n": 1e-8}}
        data = json.dumps(row, ensure_ascii=False).encode()
        prefix = json.dumps(header).encode() + b"\n"
        for offset in range(1, len(data)):
            with self.subTest(offset=offset):
                path.write_bytes(prefix + data[:offset])
                self.assertEqual(read_capture(path, allow_torn=True), ([header], True))
        path.write_bytes(prefix + data)
        self.assertEqual(read_capture(path, allow_torn=True), ([header, row], False))

    def test_numeric_range(self):
        self.assertEqual(strict_object('{"n":1e308}\n'), {"n": 1e308})
        for text in ("1e309", "-1e309"):
            with self.assertRaises(ValueError):
                strict_object('{"n":' + text + "}\n")

    def test_enrollment_precedes_delimiter(self):
        op = Operation("peer-0", ["signal", "--", "peer-1"])
        self.assertEqual(
            arguments(op, Path("/commons")),
            ["signal", "--enrollment", "/commons/enrollments/peer-0.json", "--", "peer-1"],
        )
        self.assertEqual(op.command, ["signal", "--", "peer-1"])

    def test_historical_enrollment_position_is_read_only(self):
        bindings = {"COMMONS": "/old", "PYTHON": "/python"}
        pair = ["--enrollment", "${COMMONS}/enrollments/peer-0.json"]
        for tail in (["--", "peer-1"], ["peer-1"]):
            op = Operation("peer-0", ["signal", *tail])
            row = {"bindings": bindings, "argv": [*op.command, *pair]}
            check_arguments(row, op, bindings)
            with self.assertRaises(ValueError):
                check_arguments(row | {"argv": [*op.command, *pair, "peer-2"]}, op, bindings)

    def invoke(self, fragment, *, prefix=True):
        folder = new_run("fragment")
        path = named("seed-1.jsonl", folder)
        data = (
            b"".join(json.dumps(row).encode() + b"\n" for row in capture(1, footer=False))
            + fragment
        )
        path.write_bytes(data)
        argv = ["run", "--replay", folder.name, "--seconds", "15"]
        if prefix:
            argv.append("--prefix")
        with patch("sys.argv", argv), redirect_stdout(io.StringIO()) as output:
            status = main()
        self.assertEqual(path.read_bytes(), data)
        return status, [json.loads(s) for s in output.getvalue().splitlines()]

    def test_partial_last_step_requires_explicit_prefix(self):
        fragment = b'{"type":"step","index":4,"command":["sta'
        with patch("tools.sim.run.History") as history:
            self.assertEqual(self.invoke(fragment, prefix=False)[0], 2)
            history.assert_not_called()
        status, messages = self.invoke(fragment)
        self.assertEqual(status, 1)
        for message in messages:
            notice = message["replay_prefix"]
            self.assertEqual(notice["source"], "torn_final_row")
            self.assertEqual((notice["retained_commands"], notice["replayed_commands"]), (4, 3))
            self.assertEqual(notice["omitted_batch"], 6)

    def test_never_drop_a_malformed_line_or_duplicate_member(self):
        for fragment in (
            b'{"type":\n',
            b'{"type":\n{}',
            b'{"type":?}',
            b'{"type":"a","type":2}',
            b'{"type":"a","type":',
            b'{"type":"step","a":NaN}',
            b"bad",
        ):
            with self.subTest(fragment=fragment), patch("tools.sim.run.History") as history:
                self.assertEqual(self.invoke(fragment)[0], 2)
                history.assert_not_called()


class LaunchBoundaries(unittest.IsolatedAsyncioTestCase):
    async def test_usage_before_successful_init_needs_no_store(self):
        status, folder, result = await replay([Operation(None, ["init"]), INIT])
        self.assertEqual(status, 0, result)
        captured = rows(folder, "seed-1.jsonl")
        header, rejected, after, created, footer = captured
        self.assertEqual(rejected["exit_status"], 64)
        self.assertIsNone(rejected["journal_after"])
        self.assertEqual(after["role"], "after")
        self.assertEqual(created["exit_status"], 0)
        self.assertEqual(len(replay_plan(captured, exact=True)[0][2]), 2)
        with patch("sys.argv", ["run", "--replay", folder.name]), redirect_stdout(io.StringIO()):
            self.assertEqual(await asyncio.to_thread(main), 0)
        erased = created | {"journal_after": None}
        with self.assertRaisesRegex(ValueError, "missing after observation"):
            replay_plan([header, rejected, erased, footer], exact=True)

    async def test_launcher_timeout_censors_without_charging_the_command(self):
        path = named("seed-1.jsonl", new_run("release"))
        history = History(ROOT, path, time.monotonic() + 25)
        dump, touch = json.dump, Path.touch

        def short_wait(data, stream, *args, **kwargs):
            if "barrier" in data:
                self.assertGreaterEqual(data["barrier_seconds"], history.command_seconds)
                data["barrier_seconds"] = 0.5
            return dump(data, stream, *args, **kwargs)

        def delay(target, *args, **kwargs):
            if "-barrier-" in target.name:
                time.sleep(0.8)
            return touch(target, *args, **kwargs)

        ops = [INIT, *([Operation(None, ["version"], batch=1)] * 2)]
        with patch("tools.sim.runner.json.dump", short_wait), patch.object(Path, "touch", delay):
            result = await history.run(1, ["peer-0", "peer-1", "peer-2"], ops)
        self.assertEqual(result["result"], "censored", result)
        self.assertEqual(len(history.steps), 3)
        for row in history.steps[1:]:
            self.assertEqual(row["observation"], "launch_error")
            self.assertEqual(failures_for(row), ["observation_incomplete"])
        self.assertEqual({f["check"] for f in result["failures"]}, {"observation_incomplete"})

    async def test_overflow_keeps_raw_output_without_a_parsed_reply(self):
        text = '{"ok":true,"value":1e309}\n'
        result = Capture(0, text, "", "completed", 1, 1, 2)
        path = named("seed-1.jsonl", new_run("overflow"))
        history = History(ROOT, path, time.monotonic() + 10)
        with patch("tools.sim.runner.capture", return_value=result):
            step = await history.execute(Operation(None, ["version"]), 0)
        self.assertEqual(step["stdout"], text)
        self.assertIsNone(step["reply"])
        self.assertEqual(failures_for(step), ["G13_framing_or_exit"])
        json.dumps(step, allow_nan=False)

    async def test_closing_git_calls_share_remaining_time(self):
        success = Capture(0, "a" * 40, "", "completed", 0, 0, 0)
        with (
            patch("tools.sim.runner.capture", return_value=success) as call,
            patch("tools.sim.runner.time") as clock,
        ):
            clock.monotonic.side_effect = [1, 8, 9, 10]
            await source_identity(ROOT, 10)
            self.assertEqual([c.args[2] for c in call.await_args_list], [5, 2])
            call.reset_mock()
            with self.assertRaises(TimeoutError):
                await source_identity(ROOT, 10)
            self.assertEqual([c.args[2] for c in call.await_args_list], [1])

    async def test_enrolled_signal_reaches_the_cli(self):
        setup = [
            Operation(None, ["enroll", "--commons", "${COMMONS}", name])
            for name in ("peer-0", "peer-1")
        ]
        command = Operation("peer-0", ["signal", "--", "peer-1"])
        status, folder, result = await replay([INIT, *setup, command])
        self.assertEqual(status, 0, result)
        step = rows(folder, "seed-1.jsonl")[-2]
        self.assertEqual(step["exit_status"], 2, step)
        self.assertEqual(step["reply"]["refusal"]["code"], "signal_unsupported")

    async def test_completed_child_with_ready_marker_blocks_release(self):
        folder = new_run("early")
        history = History(ROOT, named("seed-1.jsonl", folder), time.monotonic() + 10)

        async def exited(op, index, barrier):
            named(f"seed-1-ready-{index}", folder).touch()
            return {}

        ops = [Operation(None, ["version"], batch=1)] * 2
        with (
            patch.object(history, "observe", return_value=None),
            patch.object(history, "execute", exited),
            patch.object(history, "record_group"),
            self.assertRaises(TimeoutError),
        ):
            await history.group(ops, 0)
        self.assertFalse(named("seed-1-barrier-0", folder).exists())

    async def test_source_check_finishing_after_deadline_censors(self):
        folder = new_run("late")
        path = named("seed-1.jsonl", folder)
        history = History(ROOT, path, time.monotonic() + 15)

        async def identity(*args, **kwargs):
            if check.await_count == 2:
                history.deadline = time.monotonic() - 1
            return {"head": "a" * 40, "dirty": False, "sha256": {"fixture": "b" * 64}}

        with patch("tools.sim.runner.source_identity", side_effect=identity) as check:
            result = await history.run(1, ["peer-0", "peer-1", "peer-2"], [INIT])
        self.assertEqual(result["result"], "censored")
        self.assertTrue(result["censored"])
        self.assertEqual(result["audit"]["reply"]["audit"], "pass")
        self.assertIn("source_unverified", [f["check"] for f in result["failures"]])
