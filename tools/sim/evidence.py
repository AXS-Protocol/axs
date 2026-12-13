from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from pathlib import Path

from tools.sim.invocation import arguments
from tools.sim.runner import CENSORED_STEPS, exit_matches, failures_for, strict_object, worklist_ids
from tools.sim.schedule import ARTIFACT, DIGEST, Operation


def digests(values: dict) -> None:
    if (
        not isinstance(values, dict)
        or not values
        or any(
            not name or not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value)
            for name, value in values.items()
        )
    ):
        raise ValueError("invalid source digest inventory")


def check_identity(header: dict) -> None:
    if "inputs" in header:
        expected = [
            {
                "filename": "sample.txt",
                "text": ARTIFACT.decode(),
                "generator": "literal",
                "size": len(ARTIFACT),
                "sha256": DIGEST,
            }
        ]
        if header["inputs"] != expected or type(header["inputs"][0]["size"]) is not int:
            raise ValueError("history inputs differ from the replay artifact")
    if "runner_sha256" in header:
        digests(header["runner_sha256"])
    if "source" not in header:
        return
    source = header["source"]
    if (
        not isinstance(source, dict)
        or type(source.get("dirty")) is not bool
        or not isinstance(source.get("head"), str)
        or not re.fullmatch("[0-9a-f]{40}([0-9a-f]{24})?", source["head"])
    ):
        raise ValueError("invalid source identity")
    digests(source.get("sha256"))
    recorded = {
        k.removeprefix("tools/sim/"): v
        for k, v in source["sha256"].items()
        if k.startswith("tools/sim/") and k.count("/") == 2 and k.endswith(".py")
    }
    if recorded and "runner_sha256" in header and recorded != header["runner_sha256"]:
        raise ValueError("runner digests disagree with recorded source")


def check_limits(limits: dict, count: int, passed: bool, maximum: int) -> None:
    if not isinstance(limits, dict):
        raise ValueError("invalid limits")
    if "max_commands" in limits:
        plan = limits["max_commands"]
        if type(plan) is not int or not count <= plan <= maximum or (passed and count != plan):
            raise ValueError("max_commands disagrees with retained history")
    for key in ("history_seconds", "command_seconds"):
        if key in limits:
            value = limits[key]
            if (
                type(value) not in (int, float)
                or value < 0
                or (isinstance(value, float) and not math.isfinite(value))
                or (key == "command_seconds" and value == 0)
            ):
                raise ValueError(f"invalid {key}")
    cap = limits.get("output_bytes", 1)
    if type(cap) is not int or cap <= 0:
        raise ValueError("invalid output_bytes")


def check_failures(failures: list, result: str, count: int) -> None:
    if not isinstance(failures, list) or bool(failures) != (result != "pass"):
        raise ValueError("footer failures disagree with result")
    for failure in failures:
        if not isinstance(failure, dict):
            raise ValueError("invalid footer failure")
        step, check = failure.get("step"), failure.get("check")
        if (
            type(step) is not int
            or not 0 <= step <= count
            or not isinstance(check, str)
            or not check.strip()
            or not isinstance(failure.get("detail", ""), str)
        ):
            raise ValueError("invalid footer failure")
        if check == "G10_final_audit" and step != count:
            raise ValueError("audit failure must follow the retained steps")
        if result == "fail" and check in (
            "runner_incomplete",
            "source_changed",
            "source_unverified",
            "after_observer_incomplete",
            "journal_observation_missing",
        ):
            raise ValueError("footer failure requires censorship")


def check_footer(footer: dict, count: int) -> None:
    result = footer.get("result")
    if result not in ("pass", "fail", "censored") or footer.get("censored") is not (
        result == "censored"
    ):
        raise ValueError("footer result and censorship disagree")
    completed = footer.get("completed_commands", count)
    if type(completed) is not int or completed != count:
        raise ValueError("footer completed_commands disagrees with retained steps")
    if "failures" in footer:
        check_failures(footer["failures"], result, count)
    if "audit" in footer:
        audit = footer["audit"]
        if audit is None and result == "censored":
            return
        if not isinstance(audit, dict):
            raise ValueError("invalid footer audit")
        check_output(audit)
        if result != "censored" and audit.get("observation") != "completed":
            raise ValueError("incomplete final audit requires censorship")
        reply = audit.get("reply")
        passed = (
            audit.get("observation") == "completed"
            and audit.get("exit_status") == 0
            and exit_matches("audit", audit["exit_status"], reply)
            and reply.get("audit") == "pass"
        )
        if result == "pass" and (
            not passed
            or type(reply.get("position")) is not int
            or not isinstance(reply.get("hash"), str)
            or not re.fullmatch("[a-f0-9]{64}", reply["hash"])
        ):
            raise ValueError("footer pass contradicts closing audit")
        if "failures" in footer and passed == any(
            f["check"] == "G10_final_audit" for f in footer["failures"]
        ):
            raise ValueError("footer failures contradict closing audit")


def check_output(row: dict) -> dict | None:
    status = row.get("exit_status")
    if type(status) is not int and not (
        status is None and row.get("observation") == "launch_error"
    ):
        raise ValueError("invalid capture exit status")
    if not isinstance(row.get("stdout"), str) or not isinstance(row.get("stderr", ""), str):
        raise ValueError("invalid capture output")
    try:
        parsed = strict_object(row["stdout"])
    except ValueError:
        parsed = None
    if "reply" not in row or json.dumps(parsed, sort_keys=True) != json.dumps(
        row["reply"], sort_keys=True
    ):
        raise ValueError("recorded reply differs from stdout")
    return parsed


def check_arguments(row: dict, operation: Operation, bindings: dict) -> None:
    recorded = row.get("bindings")
    if (
        not isinstance(recorded, dict)
        or set(recorded) != {"COMMONS", "PYTHON"}
        or any(not isinstance(v, str) or not v.startswith("/") for v in recorded.values())
        or recorded != bindings
    ):
        raise ValueError("invalid or inconsistent bindings")
    folder = recorded["COMMONS"]
    python = recorded["PYTHON"]
    args = arguments(operation, Path(folder), python)
    normalized = [s.replace(folder, "${COMMONS}").replace(python, "${PYTHON}") for s in args]
    if row.get("argv") == normalized:
        return
    if operation.participant is not None and "--" in operation.command:
        index = operation.command.index("--")
        legacy = normalized[:index] + normalized[index + 2 :] + normalized[index : index + 2]
        if row.get("argv") == legacy:
            return
    raise ValueError("recorded argv differs from operation")


def completed_reply(row: dict) -> dict:
    if (
        row.get("observation") != "completed"
        or type(row.get("exit_status")) is not int
        or not isinstance(row.get("stdout"), str)
    ):
        raise ValueError("incomplete baseline capture")
    reply = check_output(row)
    if reply is None:
        raise ValueError("incomplete baseline capture")
    if row.get("type") != "step" and not exit_matches("status", row["exit_status"], reply):
        raise ValueError("baseline observer or audit contradicts exit status")
    return reply


def observed_head(records: Iterator[dict], index: int, role: str) -> dict:
    row = next(records, {})
    if (
        row.get("type") != "observation"
        or row.get("role") != role
        or type(row.get("index")) is not int
        or row["index"] != index
        or row.get("exit_status") != 0
    ):
        raise ValueError(f"missing {role} observation at step {index}")
    head = completed_reply(row).get("journal")
    if (
        not isinstance(head, dict)
        or type(head.get("position")) is not int
        or head["position"] < 0
        or not isinstance(head.get("hash"), str)
        or not re.fullmatch("[a-f0-9]{64}", head["hash"])
    ):
        raise ValueError(f"invalid {role} head at step {index}")
    return head


def verify_capture(step: dict) -> None:
    if step["fault"] is None:
        completed_reply(step)
        if step.get("injected_crash") is not False:
            raise ValueError("unexpected crash in baseline")
    elif (
        step.get("injected_crash") is not True
        or step.get("observation") != "injected_crash"
        or type(step.get("exit_status")) is not int
        or step["exit_status"] != 137
        or step.get("stdout") != ""
        or "reply" not in step
        or step["reply"] is not None
    ):
        raise ValueError("missing planned crash in baseline")
    else:
        check_output(step)


def verify_pass(rows: list[dict]) -> None:
    records = iter(rows[1:-1])
    seen: set[tuple[str, str]] = set()
    batch = before = after = None
    for index, step in enumerate(row for row in rows if row["type"] == "step"):
        if step["batch"] is None or step["batch"] != batch:
            batch = step["batch"]
            before = observed_head(records, index, "before") if after is not None else None
            if before != after:
                raise ValueError(f"baseline journal discontinuity at step {index}")
            if (
                before is not None
                or step.get("journal_after") is not None
                or (step["command"][0] == "init" and step.get("exit_status") == 0)
            ):
                after = observed_head(records, index, "after")
        if (
            next(records, None) is not step
            or type(step["index"]) is not int
            or step["index"] != index
            or "journal_before" not in step
            or step["journal_before"] != before
            or "journal_after" not in step
            or step["journal_after"] != after
            or any(
                isinstance(head, dict) and type(head.get("position")) is not int
                for head in (step["journal_before"], step["journal_after"])
            )
        ):
            raise ValueError(f"baseline step {index} disagrees with its observations")
        verify_capture(step)
        shown = worklist_ids(step)
        checks = failures_for(step, repeated_worklist=bool(shown) and shown <= seen)
        if checks:
            raise ValueError(f"baseline step {index} fails {checks}")
        seen.update(shown)
    audit = completed_reply(rows[-1].get("audit", {}))
    if (
        next(records, None) is not None
        or not after
        or type(audit.get("position")) is not int
        or any(audit.get(key) != after[key] for key in ("position", "hash"))
    ):
        raise ValueError("baseline does not close at the audited journal head")


def check_observations(rows: list[dict], count: int, cap: int | None) -> None:
    uncensored = rows[-1].get("type") == "footer" and rows[-1]["censored"] is False
    for row in rows:
        if uncensored and row.get("type") == "step" and row.get("observation") in CENSORED_STEPS:
            raise ValueError("incomplete baseline capture requires censorship")
        if row.get("type") == "observation":
            if uncensored and row.get("observation") != "completed":
                raise ValueError("incomplete journal observation requires censorship")
            index = row.get("index")
            if (
                type(index) is not int
                or not 0 <= index <= count
                or row.get("role") not in ("before", "after")
            ):
                raise ValueError("invalid observation row")
        captured = row.get("audit") if row.get("type") == "footer" else row
        if captured:
            for key in ("elapsed_ms", "started_ms", "ended_ms"):
                if key in captured and (type(captured[key]) is not int or captured[key] < 0):
                    raise ValueError(f"invalid {key}")
        if row.get("type") == "observation":
            check_output(row)
        if cap is not None and captured and captured.get("observation") == "completed":
            for stream in ("stdout", "stderr"):
                text = captured.get(stream)
                if isinstance(text, str) and len(text.encode()) > cap:
                    raise ValueError(f"{stream} exceeds recorded output_bytes")


def check_evidence(rows: list[dict], steps: list[dict], ops: list[Operation], maximum: int) -> None:
    header = rows[0]
    footer = rows[-1] if rows[-1].get("type") == "footer" else {}
    passed = footer.get("result") == "pass"
    check_identity(header)
    if footer:
        check_footer(footer, len(steps))
    limits = header.get("limits", {})
    check_limits(limits, len(steps), passed, maximum)
    check_observations(rows, len(steps), limits.get("output_bytes"))
    recorded = {
        "argv",
        "stdout",
        "bindings",
        "injected_crash",
        "exit_status",
        "reply",
        "journal_before",
        "journal_after",
    }
    if not any(recorded.intersection(step) for step in steps):
        if any(row.get("type") == "observation" for row in rows):
            raise ValueError("observation without recorded commands")
        return
    if footer and not {"audit", "failures"} <= footer.keys():
        raise ValueError("recorded footer lacks audit or failures")
    for step, operation in zip(steps, ops, strict=True):
        check_arguments(step, operation, steps[0].get("bindings"))
        lines = step.get("signal_capture")
        if lines is not None and (
            operation.command[0] != "signal"
            or not isinstance(lines, list)
            or not all(isinstance(line, str) for line in lines)
        ):
            raise ValueError("invalid signal_capture")
        if not passed:
            check_output(step)
    if passed:
        verify_pass(rows)
