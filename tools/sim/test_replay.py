from __future__ import annotations

import io
import json
import os
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from unittest.mock import patch

from tools.sim.paths import named, new_run
from tools.sim.process import Capture, capture
from tools.sim.recorder import recording, write_signal
from tools.sim.run import run
from tools.sim.runner import History, source_identity
from tools.sim.schedule import Operation

INIT = Operation(None, ["init", "--commons", "${COMMONS}", "--name", "test"])


async def replay(operations, *, shrink=False):
    source = new_run("test")
    path = named("seed-1.jsonl", source)
    header = {
        "type": "header",
        "format": "axs-history-1",
        "seed": 1,
        "participants": ["peer-0", "peer-1", "peer-2"],
    }
    with path.open("x", encoding="utf-8") as stream:
        print(json.dumps(header), file=stream)
        for index, op in enumerate(operations):
            print(json.dumps({"type": "step", "index": index, **op.document()}), file=stream)
    args = Namespace(replay=source.name, history=path.name, seconds=45, shrink=shrink, prefix=False)
    with redirect_stdout(io.StringIO()) as output:
        status = await run(args)
    messages = [json.loads(line) for line in output.getvalue().splitlines()]
    return status, named(messages[0]["run"]), messages[-1]


def rows(folder, name):
    return [
        json.loads(line) for line in named(name, folder).read_text(encoding="utf-8").splitlines()
    ]


class ReplayEvidence(unittest.IsolatedAsyncioTestCase):
    async def test_replay_keeps_literal_placeholders_in_bodies(self):
        enroll = [
            Operation(None, ["enroll", "--commons", "${COMMONS}", name])
            for name in ("peer-0", "peer-1")
        ]
        body = "literal ${COMMONS} and ${SIGNAL_COMMAND}"
        submit = Operation(
            "peer-0",
            [
                "submit",
                "--to",
                "peer-1",
                "--kind",
                "note",
                "--body",
                body,
                "--id",
                "a5808aa1-bcf7-4ae8-aab2-3d3e91aa7495",
            ],
        )
        read = Operation("peer-1", ["read", "--since", "0", "--all"])
        for _ in range(2):
            status, folder, result = await replay([INIT, *enroll, submit, read])
            self.assertEqual(status, 0, result)
            step = rows(folder, "seed-1.jsonl")[-2]
            self.assertEqual(step["reply"]["items"][0]["record"]["body"], body)

    async def test_missing_journal_censors_a_read(self):
        status, folder, _ = await replay(
            [Operation(None, ["status", "--commons", "${COMMONS}"]), INIT]
        )
        self.assertEqual(status, 1)
        footer = rows(folder, "seed-1.jsonl")[-1]
        self.assertEqual(footer["result"], "censored")
        self.assertIn({"step": 0, "check": "journal_observation_missing"}, footer["failures"])

    async def test_history_limit_counts_only_retained_steps(self):
        emit = History.emit

        def at_limit(history, row):
            if row["type"] == "step":
                history.written_bytes = 32 * (1 << 20)
            emit(history, row)

        with patch.object(History, "emit", at_limit):
            status, folder, _ = await replay([INIT])
        self.assertEqual(status, 1)
        history = rows(folder, "seed-1.jsonl")
        self.assertEqual(history[-1]["result"], "censored")
        self.assertEqual(history[-1]["completed_commands"], 0)
        self.assertFalse(any(r["type"] == "step" for r in history))

    async def test_closing_source_error_keeps_audit_and_censors(self):
        async def unavailable(root, deadline=None):
            if identity.await_count == 2:
                raise RuntimeError("git unavailable")
            return await source_identity(root)

        with patch("tools.sim.runner.source_identity", side_effect=unavailable) as identity:
            status, folder, _ = await replay([INIT])
        self.assertEqual(status, 1)
        footer = rows(folder, "seed-1.jsonl")[-1]
        self.assertEqual(footer["result"], "censored")
        self.assertEqual(footer["audit"]["reply"]["audit"], "pass")
        self.assertEqual(footer["failures"][0]["check"], "source_unverified")
        self.assertEqual(
            json.loads((folder / "summary.json").read_text())["runs"][0]["result"], "censored"
        )

    def test_recorder_cannot_create_a_missing_pipe_or_overwrite_a_file(self):
        folder = new_run("test")
        pipe = named("signal-0", folder)
        with self.assertRaises(FileNotFoundError):
            write_signal(folder.name, pipe.name, "late")
        self.assertFalse(pipe.exists())
        pipe.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            write_signal(folder.name, pipe.name, "late")
        self.assertEqual(pipe.read_bytes(), b"keep")

    def test_interrupted_recording_releases_the_reader(self):
        output = named("trial.jsonl", new_run("test"))
        env = {}
        with self.assertRaises(TimeoutError), recording(output, 1, env):
            pipe = named(env["AXS_SIM_PIPE"], output.parent)
            writer = os.open(pipe, os.O_WRONLY | os.O_NONBLOCK)
            self.addCleanup(os.close, writer)
            raise TimeoutError
        self.assertFalse(pipe.exists())
        with self.assertRaises(BrokenPipeError):
            os.write(writer, b"late\n")

    async def test_timed_out_signal_refuses_late_writer_and_stays_censored(self):
        options = ["--commons", "${COMMONS}", "peer-0", "--signal-command", "${SIGNAL_COMMAND}"]
        target = Operation(None, ["enroll", *options])
        sender = Operation(None, ["enroll", "--commons", "${COMMONS}", "peer-1"])
        sender_signal = Operation("peer-1", ["signal", "peer-0"])
        writers = []

        async def hold_writer(argv, env, *args):
            if argv[3:5] != ["axs", "signal"]:
                return await capture(argv, env, *args)
            pipe = named(env["AXS_SIM_PIPE"], named(env["AXS_SIM_RUN"]))
            writer = os.open(pipe, os.O_WRONLY | os.O_NONBLOCK)
            self.addCleanup(os.close, writer)
            writers.append(writer)
            return Capture(-9, "", "", "timeout", 1, 0, 1)

        with patch("tools.sim.runner.capture", new=hold_writer):
            status, folder, result = await replay([INIT, target, sender, sender_signal])
        self.assertEqual(status, 1)
        self.assertEqual(result["result"], "censored")
        self.assertEqual(len(writers), 1)
        with self.assertRaises(BrokenPipeError):
            os.write(writers[0], b"late\n")
        history = rows(folder, "seed-1.jsonl")
        sent = next(r for r in history if r.get("command") == sender_signal.command)
        self.assertEqual(sent["signal_capture"], [])
        self.assertEqual(sent["observation"], "timeout")
        self.assertTrue(history[-1]["censored"])

    async def test_concurrent_signals_retain_one_nonce_each(self):
        operations = [INIT]
        for target in ("peer-0", "peer-1"):
            args = [
                "enroll",
                "--commons",
                "${COMMONS}",
                target,
                "--signal-command",
                "${SIGNAL_COMMAND}",
            ]
            operations.append(Operation(None, args))
        operations.append(Operation(None, ["enroll", "--commons", "${COMMONS}", "peer-2"]))
        for target in ("peer-0", "peer-1"):
            operations.append(Operation("peer-2", ["signal", target], batch=1))
        status, folder, result = await replay(operations)
        self.assertEqual(status, 0, result)
        sent = [step for step in rows(folder, "seed-1.jsonl") if step.get("batch") == 1]
        self.assertEqual(len(sent), 2)
        for step in sent:
            reply = step["reply"]["signal"]
            self.assertEqual(reply["outcome"], "queued")
            self.assertEqual(reply["to"], step["command"][1])
            self.assertEqual(step["signal_capture"], [f"AXS: worklist {reply['nonce']}"])
        self.assertNotEqual(sent[0]["signal_capture"], sent[1]["signal_capture"])
        self.assertEqual(list(folder.glob("*-signal-*")), [])

    async def test_signal_registration_before_init_reaches_the_cli(self):
        options = ["--commons", "${COMMONS}", "peer-0", "--signal-command", "${SIGNAL_COMMAND}"]
        enroll = Operation(None, ["enroll", *options])
        configure = Operation(None, ["set-signal", *options])
        sender = Operation(None, ["enroll", "--commons", "${COMMONS}", "peer-1"])
        signal = Operation("peer-1", ["signal", "peer-0"])
        status, folder, result = await replay([enroll, configure, INIT, enroll, sender, signal])
        self.assertEqual(status, 0, result)
        history = rows(folder, "seed-1.jsonl")
        steps = [row for row in history if row["type"] == "step"]
        self.assertEqual([step["exit_status"] for step in steps], [3, 3, 0, 0, 0, 0])
        for step in steps[:2]:
            self.assertEqual(step["reply"]["failure"]["code"], "commons_unavailable")
        sent = steps[-1]
        nonce = sent["reply"]["signal"]["nonce"]
        self.assertEqual(sent["signal_capture"], [f"AXS: worklist {nonce}"])
        self.assertEqual(history[-1]["audit"]["reply"]["audit"], "pass")

    async def test_only_a_completed_repeat_can_reproduce_an_audit_failure(self):
        failed = Capture(
            3, '{"ok":false,"failure":{"code":"audit_failed"}}\n', "", "completed", 1, 0, 1
        )
        timeout = Capture(-9, "", "", "timeout", 1, 0, 1)
        for repeated, expected in ((failed, True), (timeout, False)):
            with self.subTest(observation=repeated.observation):
                audits = iter((failed, repeated))

                async def observe(argv, *args, audits=audits):
                    if argv[3:5] == ["axs", "audit"]:
                        return next(audits)
                    return await capture(argv, *args)

                with patch("tools.sim.runner.capture", new=observe):
                    status, folder, result = await replay([INIT], shrink=True)
                self.assertEqual(status, 1)
                first = rows(folder, "seed-1.jsonl")[-1]
                again = rows(folder, "seed-1-prefix.jsonl")[-1]
                self.assertEqual(first["result"], "fail")
                self.assertEqual(first["failures"], [{"step": 1, "check": "G10_final_audit"}])
                self.assertEqual(again["failures"], first["failures"])
                self.assertIs(again["censored"], not expected)
                self.assertIs(result["reproduced"], expected)
