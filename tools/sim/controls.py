from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.sim.paths import ROOT, named, new_run
from tools.sim.replay import load as replay
from tools.sim.replay import read_rows, schedule_from_rows
from tools.sim.runner import History, package_hashes
from tools.sim.schedule import generate


def verify_source(recorded: dict[str, str], root: Path) -> None:
    if not isinstance(recorded, dict):
        raise ValueError("baseline source inventory must be an object")
    actual = package_hashes(root)
    supplied = {name: digest for name, digest in recorded.items() if name.startswith("src/")}
    if not actual or supplied != actual:
        raise ValueError("baseline does not describe the complete current package")


def copy_for_control(source: Path, recorded: dict[str, str]) -> None:
    shutil.copytree(
        ROOT / "src", source / "src", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
    )
    verify_source(recorded, source)


def verify_summary(rows: list[dict]) -> None:
    if len(rows) < 3 or not all(isinstance(row, dict) for row in rows):
        raise ValueError("a completed green seed-1 baseline is required")
    header, footer = rows[0], rows[-1]
    steps = [row for row in rows if row.get("type") == "step"]
    audit = footer.get("audit")
    limits = header.get("limits")
    if (
        header.get("type") != "header"
        or header.get("format") != "axs-history-1"
        or type(header.get("seed")) is not int
        or header["seed"] != 1
        or footer.get("type") != "footer"
        or footer.get("result") != "pass"
        or footer.get("censored") is not False
        or footer.get("failures") != []
        or not steps
        or type(footer.get("completed_commands")) is not int
        or footer["completed_commands"] != len(steps)
        or not isinstance(limits, dict)
        or type(limits.get("max_commands")) is not int
        or limits["max_commands"] != len(steps)
        or not isinstance(audit, dict)
        or audit.get("exit_status") != 0
        or audit.get("observation") != "completed"
        or not isinstance(audit.get("reply"), dict)
        or audit["reply"].get("audit") != "pass"
    ):
        raise ValueError("a completed green seed-1 baseline is required")


def verify_baseline(rows: list[dict]) -> None:
    verify_summary(rows)
    verify_source(rows[0]["source"]["sha256"], ROOT)
    _, names, operations = schedule_from_rows(rows)
    if names != ["peer-0", "peer-1", "peer-2"] or operations[:60] != generate(1, 3, 60):
        raise ValueError("baseline must cover the same three-participant control schedule")
    if not all("argv" in r for r in rows if r["type"] == "step"):
        raise ValueError("baseline requires recorded command evidence")


async def run(baseline: Path) -> int:
    deadline = time.monotonic() + 120
    rows = read_rows(baseline)
    verify_baseline(rows)
    recorded = rows[0]["source"]["sha256"]
    output = new_run("control")
    print(json.dumps({"run": output.name, "directory": str(output)}), flush=True)
    with TemporaryDirectory(prefix="refusal-plant-", dir=output) as temporary:
        source = Path(temporary)
        copy_for_control(source, recorded)
        target = source / "src" / "axs" / "store.py"
        text = target.read_text(encoding="utf-8")
        anchor = '        conn.execute(\n            "DELETE FROM refusals WHERE id <= '
        if text.count(anchor) != 1:
            raise ValueError("refusal plant anchor changed")
        plant = (
            "        Store(conn, Progress()).append_event(\n"
            '            v.EVENT_SIGNAL_SET, {"name": "peer-1", "signals": True}, at_ms\n'
            "        )\n"
        )
        target.write_text(text.replace(anchor, plant + anchor), encoding="utf-8")
        first_path = named("seed-1.jsonl", output)
        first = await History(source, first_path, deadline).run(
            1, ["peer-0", "peer-1", "peer-2"], generate(1, 3, 60)
        )
        seed, names, prefix = replay(first_path)
        second = await History(source, named("seed-1-prefix.jsonl", output), deadline).run(
            seed, names, prefix
        )
        expected = [{"step": 17, "check": "G8_refusal_changed_journal"}]
        caught = all(
            result["result"] == "fail"
            and result["failures"] == expected
            and result["audit"]["reply"].get("audit") == "pass"
            for result in (first, second)
        )
        summary = {
            "control": "refusal_appends_event",
            "caught": caught,
            "reproduced": caught,
            "prefix_commands": len(prefix),
            "baseline": str(baseline),
            "runs": [first, second],
        }
        with named("control.json", output).open("x", encoding="utf-8") as stream:
            json.dump(summary, stream, indent=2)
        print(json.dumps(summary))
        return 0 if caught else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="One real refusal-write defect and its prefix replay."
    )
    parser.add_argument("--baseline", required=True, metavar="RUN")
    parser.add_argument("--history", default="seed-1.jsonl", metavar="NAME")
    args = parser.parse_args()
    try:
        baseline = named(args.history, named(args.baseline))
    except ValueError as error:
        parser.error(str(error))
    try:
        return asyncio.run(run(baseline))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        print(json.dumps({"result": "censored", "error": str(error)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
