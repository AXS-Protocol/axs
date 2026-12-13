from __future__ import annotations

import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.sim.controls import copy_for_control, verify_baseline
from tools.sim.paths import ROOT, named, new_run
from tools.sim.replay import read_rows, replay_plan
from tools.sim.runner import History, package_hashes
from tools.sim.schedule import Operation, generate


class ControlEvidence(unittest.IsolatedAsyncioTestCase):
    def check_footer_trust(self, rows, steps):
        count = 28
        self.assertIsNotNone(steps[count]["batch"])
        prefix = rows[: rows.index(steps[count - 1]) + 1]
        audit = rows[-1]["audit"]
        reply = audit["reply"] | steps[count - 1]["journal_after"]
        footer = rows[-1] | {
            "completed_commands": count,
            "audit": audit | {"reply": reply, "stdout": json.dumps(reply) + "\n"},
        }
        failed = footer | {"result": "fail", "failures": [{"step": 27, "check": "claimed"}]}
        self.assertEqual(len(replay_plan([*prefix, failed], exact=True)[0][2]), count)
        with self.assertRaisesRegex(ValueError, "planned end"):
            replay_plan([*prefix, footer], exact=True)
        header = prefix[0].copy()
        del header["generator"]
        header["limits"] = header["limits"] | {"max_commands": count}
        rewritten = [header, *prefix[1:], footer]
        self.assertEqual(len(replay_plan(rewritten, exact=True)[0][2]), count)

    async def test_section_10_malformed_endings_fail_live(self) -> None:
        names = ["peer-0", "peer-1", "peer-2"]
        ops = [*generate(1, 3, 60)[:2], Operation(names[0], ["worklist", "--limit", "0"])]
        output = new_run("ending")
        inventory = package_hashes(ROOT)
        anchor = 'return {"ok": False, "refusal": refusal}'
        for case, ending in (
            ("F3_invented_code", '{"code": "made_up", "detail": self.detail}'),
            (
                "F3_source_widens_spec",
                '{"code": next(c for c in vocabulary.REFUSALS if c == "made_up"), '
                '"detail": self.detail}',
            ),
            ("F4_missing_code", '{"detail": self.detail}'),
            ("F5_incomplete_failure", None),
        ):
            with self.subTest(case=case), TemporaryDirectory(dir=output) as tmp:
                source = Path(tmp)
                copy_for_control(source, inventory)
                if case == "F3_source_widens_spec":
                    vocabulary = source / "src" / "axs" / "vocabulary.json"
                    spec = json.loads(vocabulary.read_text(encoding="utf-8"))
                    spec["refusals"]["made_up"] = "invented by the package under test"
                    vocabulary.write_text(json.dumps(spec), encoding="utf-8")
                target = source / "src" / "axs" / "outcome.py"
                text = target.read_text(encoding="utf-8")
                self.assertEqual(text.count(anchor), 1)
                if ending is None:
                    text = text.replace("return vocabulary.EXIT_REFUSAL", "return 3")
                    replacement = 'return {"ok": False, "failure": {"committed": "no"}}'
                else:
                    replacement = 'return {"ok": False, "refusal": ' + ending + "}"
                target.write_text(text.replace(anchor, replacement), encoding="utf-8")
                history = History(source, named(case + ".jsonl", output), time.monotonic() + 20)
                result = await history.run(1, names, ops)
                last = history.steps[-1]
                self.assertEqual(last["exit_status"], 3 if ending is None else 2)
                if case.startswith("F3"):
                    self.assertEqual(last["reply"]["refusal"]["code"], "made_up")
                elif ending is None:
                    self.assertEqual(last["reply"]["failure"], {"committed": "no"})
                else:
                    self.assertNotIn("code", last["reply"]["refusal"])
                self.assertEqual(last["journal_before"], last["journal_after"])
                self.assertEqual(result["audit"]["reply"]["audit"], "pass")
                self.assertEqual(result["failures"], [{"step": 2, "check": "G13_framing_or_exit"}])
                self.assertEqual(result["result"], "fail")
        self.assertEqual(package_hashes(ROOT), inventory)

    async def test_green_summary_cannot_replace_observations(self) -> None:
        output = named("seed-1.jsonl", new_run("test"))
        names = ["peer-0", "peer-1", "peer-2"]
        result = await History(ROOT, output, time.monotonic() + 90).run(
            1, names, generate(1, 3, 60)
        )
        self.assertEqual(result["result"], "pass", result)
        rows = read_rows(output)
        verify_baseline(rows)
        self.assertEqual(rows[0]["generator"], "tools.sim.schedule.generate")
        steps = [row for row in rows if row["type"] == "step"]
        self.assertEqual([s["batch_size"] for s in steps if s["batch"] is not None], [2, 2])
        self.assertFalse(any("batch_size" in s for s in steps if s["batch"] is None))
        self.assertEqual(steps[17]["exit_status"], 2)
        self.assertTrue(steps[24]["injected_crash"])
        self.check_footer_trust(rows, steps)
        for step in (steps[0], steps[17], steps[24]):
            for field, value in (("elapsed_ms", -1), ("started_ms", "x"), ("ended_ms", True)):
                changed = [row | {field: value} if row is step else row for row in rows]
                with (
                    self.subTest(index=step["index"], field=field),
                    self.assertRaisesRegex(ValueError, field),
                ):
                    replay_plan(changed, exact=True)
        self.assertEqual(rows[1]["type"], "observation")
        for case, status, reply in (
            (
                "C1_invented_code",
                2,
                {"ok": False, "refusal": {"code": "made_up", "detail": "test"}},
            ),
            ("C2_incomplete_failure", 3, {"ok": False, "failure": {"committed": "no"}}),
            ("C3_missing_code", 2, {"ok": False, "refusal": {"detail": "test"}}),
        ):
            change = {"exit_status": status, "reply": reply, "stdout": json.dumps(reply) + "\n"}
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, "G13_framing_or_exit"):
                verify_baseline([r | change if r is steps[17] else r for r in rows])
        for name, removed, error in (
            ("missing footer", rows[-1:], "completed green"),
            ("missing step", steps[-1:], "completed green"),
            ("no observations", [r for r in rows if r["type"] == "observation"], "missing after"),
        ):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, error):
                verify_baseline([r for r in rows if r not in removed])
        success = {
            "injected_crash": False,
            "observation": "completed",
            "exit_status": 0,
            "stdout": '{"ok":true}\n',
            "reply": {"ok": True},
        }
        mismatch = "disagrees with its observations"
        raw = "reply differs from stdout"
        for name, target, change, error in (
            ("timeout", steps[10], {"observation": "timeout"}, "incomplete baseline capture"),
            ("no before", steps[17], {"journal_before": None}, mismatch),
            ("refusal", steps[17], {"journal_after": steps[1]["journal_after"]}, mismatch),
            ("stdout", steps[17], {"stdout": "{}\n"}, raw),
            ("missed crash", steps[24], success, "missing planned crash"),
            ("status", rows[1], {"reply": {}}, raw),
            ("group member", steps[29], {"journal_after": None}, mismatch),
            ("exit", steps[10], {"exit_status": 99}, "G13_framing_or_exit"),
            ("lost refusal", steps[17], {"exit_status": 0}, "G13_framing_or_exit"),
            ("deadline", steps[10], {"exit_status": 1}, "G13_framing_or_exit"),
            ("audit", rows[-1], {"audit": {**rows[-1]["audit"], "stdout": "{}\n"}}, raw),
        ):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, error):
                verify_baseline([r | change if r is target else r for r in rows])


class RecordedUsageErrors(unittest.IsolatedAsyncioTestCase):
    async def test_short_commands_keep_a_completed_history(self):
        output = named("seed-1.jsonl", new_run("test"))
        names = [f"peer-{index}" for index in range(3)]
        operations = [Operation(None, ["init", "--commons", "${COMMONS}", "--name", "test"])]
        operations.extend(
            Operation(None, ["enroll", "--commons", "${COMMONS}", name]) for name in names
        )
        operations.extend(
            Operation("peer-0", [command]) for command in ("artifact", "signal", "set-signal")
        )
        result = await History(ROOT, output, time.monotonic() + 30).run(1, names, operations)
        self.assertEqual(result["result"], "pass", result)
        rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
        steps = [row for row in rows if row["type"] == "step"]
        self.assertEqual([row["exit_status"] for row in steps[-3:]], [64, 64, 64])
        self.assertEqual(rows[-1]["type"], "footer")
