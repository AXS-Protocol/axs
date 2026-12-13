from __future__ import annotations

import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.sim.controls import copy_for_control
from tools.sim.paths import ROOT, named, new_run
from tools.sim.runner import History, package_hashes
from tools.sim.schedule import Operation

RECORD = "50f146b8-66c7-4c1d-a67a-cbe0739e0907"
NAMES = ["peer-0", "peer-1", "peer-2"]
APPEND = (
    'opened.append_event(v.EVENT_SIGNAL_SET, {"name": "peer-1", "signals": False}, ctx.clock())'
)


def schedules():
    submit = Operation(
        "peer-0",
        ["submit", "--to", "peer-1", "--kind", "note", "--body", "hello", "--id", RECORD],
    )
    put = Operation("peer-0", ["artifact", "put", "sample.txt"])
    worklist = Operation("peer-1", ["worklist"])
    receive = Operation("peer-1", ["receive", RECORD])
    return {
        "artifact": [put, put],
        "submit": [submit, submit],
        "resubmit": [
            Operation("peer-0", submit.command, fault="die_after_commit"),
            Operation("peer-0", ["resubmit", RECORD]),
        ],
        "worklist": [submit, worklist, worklist],
        "receive": [submit, worklist, receive, receive],
    }


def plant(source: Path, case: str) -> None:
    if case == "worklist":
        anchor = "            reply = _present(ctx, opened, name, limit)"
        replacement = (
            f"{anchor}\n        else:\n            with opened.writing():\n                {APPEND}"
        )
    elif case in ("submit", "resubmit"):
        anchor = "        return decision.admission, True"
        replacement = f"        {APPEND}\n{anchor}"
    else:
        anchor = {
            "artifact": "            opened.store_artifact(digest, size, name, ctx.clock())",
            "receive": "            opened.receive(name, fresh, ctx.clock())",
        }[case]
        replacement = f"{anchor}\n        else:\n            {APPEND}"
    path = source / "src" / "axs" / "commons.py"
    text = path.read_text(encoding="utf-8")
    if text.count(anchor) != 1:
        raise ValueError(f"{case} plant anchor changed")
    path.write_text(text.replace(anchor, replacement), encoding="utf-8")


class StableJournal(unittest.IsolatedAsyncioTestCase):
    async def test_duplicate_appends_are_detected_even_when_the_audit_passes(self):
        folder = new_run("journal")
        args = ["--commons", "${COMMONS}"]
        setup = [Operation(None, ["init", *args, "--name", "test"])]
        setup.extend(Operation(None, ["enroll", *args, name]) for name in NAMES)
        inventory = package_hashes(ROOT)
        for case, commands in schedules().items():
            with self.subTest(case=case), TemporaryDirectory(dir=folder) as tmp:
                operations = setup + commands
                clean = History(ROOT, named(f"{case}.jsonl", folder), time.monotonic() + 30)
                baseline = await clean.run(1, NAMES, operations)
                self.assertEqual(baseline["result"], "pass", baseline)
                last = clean.steps[-1]
                self.assertEqual(last["exit_status"], 0)
                self.assertEqual(last["journal_before"], last["journal_after"])
                source = Path(tmp)
                copy_for_control(source, inventory)
                plant(source, case)
                trial = History(source, named(f"{case}-plant.jsonl", folder), time.monotonic() + 30)
                result = await trial.run(1, NAMES, operations)
                self.assertEqual(result["result"], "fail", result)
                self.assertEqual(
                    result["failures"],
                    [{"step": len(operations) - 1, "check": "G9_read_changed_journal"}],
                )
                changed = trial.steps[-1]
                self.assertEqual(changed["exit_status"], 0)
                self.assertEqual(
                    changed["journal_after"]["position"], changed["journal_before"]["position"] + 1
                )
                self.assertEqual(result["audit"]["reply"]["audit"], "pass")
        self.assertEqual(package_hashes(ROOT), inventory)
