from __future__ import annotations

import json
import os
import re
import stat
import string
from collections import Counter
from io import BytesIO
from itertools import groupby
from pathlib import Path
from uuid import UUID

from tools.sim.evidence import check_evidence
from tools.sim.runner import finite_number
from tools.sim.schedule import GeneratedSchedule, Operation, generate

MAX_COMMANDS = 1000
MAX_ROWS = 2 + 3 * MAX_COMMANDS
Schedule = tuple[int, list[str], list[Operation]]
COMMANDS = frozenset(
    (
        "init",
        "enroll",
        "set-signal",
        "whoami",
        "submit",
        "resubmit",
        "drafts",
        "worklist",
        "receive",
        "receipt",
        "await",
        "watch",
        "read",
        "pending",
        "artifact",
        "signal",
        "status",
        "audit",
        "version",
    )
)


def validate(operation: Operation, names: list[str]) -> None:
    command = operation.command
    if (
        not isinstance(command, list)
        or not command
        or not all(isinstance(value, str) and "\x00" not in value for value in command)
        or command[0] not in COMMANDS
    ):
        raise ValueError("replay has no recognized AXS command")
    if operation.participant is not None and operation.participant not in names:
        raise ValueError("replay participant is outside the generated names")
    if not isinstance(operation.stdin, str) or len(operation.stdin.encode()) > 8193:
        raise ValueError("replay stdin exceeds the generated-input budget")
    for index, value in enumerate(command):
        option = value.split("=", 1)[0]
        if option == "--enrollment":
            raise ValueError("replay cannot supply an enrollment path")
        if option in ("--commons", "--signal-command"):
            required = "${COMMONS}" if option == "--commons" else "${SIGNAL_COMMAND}"
            if value != option or index + 1 == len(command) or command[index + 1] != required:
                raise ValueError("replay cannot supply external paths or signal programs")
    if operation.fault not in (None, "die_before_commit", "die_after_commit"):
        raise ValueError("unknown replay fault")
    if operation.fault is not None and command[0] not in ("submit", "resubmit"):
        raise ValueError("fault applies only to submission")
    if command[0] == "submit":
        if "--id" not in command:
            raise ValueError("every replay submission needs an explicit id")
        position = command.index("--id") + 1
        if position == len(command) or str(UUID(command[position])) != command[position]:
            raise ValueError("replay submission id is not canonical")


def history_object(pairs: list[tuple[str, object]]) -> dict:
    row = dict(pairs)
    if len(row) != len(pairs):
        raise ValueError("duplicate history member")
    return row


def read_rows(path: Path) -> list[dict]:
    return read_capture(path, allow_torn=False)[0]


def decode_row(text: str) -> dict:
    row = json.loads(
        text,
        object_pairs_hook=history_object,
        parse_constant=finite_number,
        parse_float=finite_number,
    )
    if not isinstance(row, dict):
        raise ValueError("history rows must be objects")
    return row


def possible_endings(text: str, *, quoted: bool, escaped: bool) -> list[str]:
    if quoted:
        partial = re.search(r"\\u[0-9a-fA-F]{0,3}$", text[-6:])
        fill = "0" * (6 - len(partial[0])) if partial else "n" if escaped else ""
        endings = [fill + '"', fill + '__unfinished_key":0']
    else:
        tail = text[-6:].removesuffix("\n")
        suffix = tail[len(tail.rstrip(string.ascii_lowercase)) :]
        endings = ["", "0", ":0", '"":0']
        if suffix:
            endings.extend(
                word[len(suffix) :] for word in ("true", "false", "null") if word.startswith(suffix)
            )
    return endings


def torn_object(text: str) -> bool:
    """Only discard a fragment that can still end as a valid object with unique keys."""
    if not text.lstrip().startswith("{"):
        return False
    closing = []
    quoted = escaped = False
    for char in text:
        if escaped:
            escaped = False
        elif quoted and char == "\\":
            escaped = True
        elif char == '"':
            quoted = not quoted
        elif not quoted and char in "{[":
            closing.append("}" if char == "{" else "]")
            if len(closing) > 1000:
                return False
        elif not quoted and char in "}]" and (not closing or closing.pop() != char):
            return False
    if not closing:
        return False
    endings = possible_endings(text, quoted=quoted, escaped=escaped)
    suffix = "".join(reversed(closing))
    for ending in endings:
        try:
            decode_row(text + ending + suffix)
        except json.JSONDecodeError:
            continue
        return True
    return False


def read_capture(path: Path, *, allow_torn: bool) -> tuple[list[dict], bool]:
    limit = 33 * (1 << 20)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_NOCTTY)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("history must be a regular file")
        if info.st_size > limit:
            raise ValueError("history exceeds its byte limit")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
    finally:
        os.close(fd)
    if len(data) > limit:
        raise ValueError("history exceeds its byte limit")
    rows = []
    for line in BytesIO(data):
        if len(rows) >= MAX_ROWS:
            raise ValueError("history exceeds its row limit")
        try:
            row = decode_row(line.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            if (
                not allow_torn
                or line.endswith(b"\n")
                or not rows
                or rows[-1].get("type") == "footer"
            ):
                raise
            if isinstance(error, UnicodeDecodeError) and error.reason != "unexpected end of data":
                raise
            if not torn_object(line.decode("utf-8", errors="replace")):
                raise
            return rows, True
        rows.append(row)
    return rows, False


def load(path: Path) -> Schedule:
    return schedule_from_rows(read_rows(path))


def schedule_from_rows(rows: list[dict]) -> Schedule:
    schedule, _ = replay_plan(rows, exact=True)
    return schedule


def incomplete_source(rows: list[dict], *, torn: bool = False) -> str | None:
    last = rows[-1]
    if any(row.get("type") == "footer" for row in rows[:-1]):
        raise ValueError("history footer must be unique and last")
    if last.get("type") == "footer":
        if torn:
            raise ValueError("unexpected fragment after footer")
        if last.get("censored") is False and last.get("result") in ("pass", "fail"):
            return None
        return "censored"
    if torn:
        return "torn_final_row"
    header_keys = {"type", "format", "seed", "participants"}
    command_keys = {
        "type",
        "index",
        "command",
        "participant",
        "batch",
        "batch_size",
        "stdin",
        "fault",
    }
    if rows[0].keys() - header_keys or any(
        row.get("type") != "step" or row.keys() - command_keys for row in rows[1:]
    ):
        return "missing_footer"
    return None


def replay_plan(
    rows: list[dict], *, exact: bool, torn: bool = False
) -> tuple[Schedule, dict | None]:
    if not rows or not isinstance(rows[0], dict) or rows[0].get("format") != "axs-history-1":
        raise ValueError("unsupported history format")
    header = rows[0]
    names = header["participants"]
    if (
        not isinstance(names, list)
        or not 3 <= len(names) <= 16
        or names != [f"peer-{i}" for i in range(len(names))]
    ):
        raise ValueError("history participants differ from the generated names")
    if header.get("type", "header") != "header":
        raise ValueError("invalid history header")
    if type(header.get("seed")) is not int or not -(1 << 63) <= header["seed"] < (1 << 63):
        raise ValueError("history seed must be a signed 64-bit integer")
    if any(
        not isinstance(row, dict) or row.get("type") not in ("step", "observation", "footer")
        for row in rows[1:]
    ):
        raise ValueError("unknown history row")
    steps = [row for row in rows if row.get("type") == "step"]
    if not 1 <= len(steps) <= MAX_COMMANDS or any(
        type(row.get("index")) is not int or row["index"] != i for i, row in enumerate(steps)
    ):
        raise ValueError("history is empty, oversized or has nonconsecutive steps")
    ops = []
    for row in steps:
        fault = row["fault"]
        if fault is not None and (
            not isinstance(fault, dict)
            or set(fault) != {"env", "kind"}
            or not isinstance(fault["kind"], str)
            or fault["env"] != f"AXS_FAULT={fault['kind']}"
        ):
            raise ValueError("fault point and environment disagree")
        op = Operation(
            row["participant"],
            row["command"],
            None if fault is None else fault["kind"],
            row["batch"],
            row["stdin"],
        )
        validate(op, names)
        ops.append(op)
    source = incomplete_source(rows, torn=torn)
    widths = generated_widths(header, ops, rows[-1])
    omitted = validate_groups(steps, widths, incomplete=source is not None)
    check_evidence(rows, steps, ops, MAX_COMMANDS)
    if exact and source is None:
        return (header["seed"], names, ops), None
    notice = {"source": source or "complete", "retained_commands": len(ops)}
    if omitted is not None:
        batch, start = omitted
        if exact or not start:
            raise ValueError(
                f"incomplete capture ({source}): cannot establish complete final batch {batch}"
            )
        notice.update(omitted_batch=batch, retained_members=len(ops) - start)
        ops = ops[:start]
    if exact:
        raise ValueError(f"incomplete capture ({source}): use --prefix for retained commands")
    notice["replayed_commands"] = len(ops)
    return (header["seed"], names, ops), notice


def generated_widths(header: dict, operations: list[Operation], last: dict) -> dict[int, int]:
    if "generator" not in header:
        return {}
    if header["generator"] != GeneratedSchedule.generator:
        raise ValueError("unknown history generator")
    limits = header.get("limits")
    count = limits.get("max_commands") if isinstance(limits, dict) else None
    if type(count) is not int or not len(operations) <= count <= MAX_COMMANDS:
        raise ValueError("invalid generated command budget")
    if last.get("type") == "footer" and last.get("result") == "pass" and count != len(operations):
        raise ValueError("generated history reports success before its planned end")
    expected = generate(header["seed"], len(header["participants"]), count)
    for index, operation in enumerate(operations):
        if operation != expected[index]:
            raise ValueError(f"generated operation differs at step {index}")
    return Counter(op.batch for op in expected if op.batch is not None)


def group_width(batch: int, rows: list[dict], generated: int | None) -> int | None:
    declared = [row["batch_size"] for row in rows if "batch_size" in row]
    if not declared:
        return generated
    if len(declared) != len(rows) or any(
        type(size) is not int or not 2 <= size <= 16 or size != declared[0] for size in declared
    ):
        raise ValueError(f"missing, invalid or inconsistent batch_size in batch {batch}")
    if generated is not None and generated != declared[0]:
        raise ValueError(f"generated batch_size differs for batch {batch}")
    return declared[0]


def validate_groups(
    steps: list[dict], widths: dict[int, int], *, incomplete: bool
) -> tuple[int, int] | None:
    seen = set()
    for step in steps:
        batch = step["batch"]
        if batch is not None and (type(batch) is not int or batch < 0):
            raise ValueError("batch identity must be a nonnegative integer")
        if batch is None and "batch_size" in step:
            raise ValueError("serial command cannot declare batch_size")
    for batch, members in groupby(steps, key=lambda row: row["batch"]):
        if batch is None:
            continue
        if batch in seen:
            raise ValueError("batch members must be contiguous")
        seen.add(batch)
        group = list(members)
        tail = incomplete and group[-1] is steps[-1]
        minimum = 1 if tail else 2
        if not minimum <= len(group) <= 16:
            raise ValueError("concurrent group needs two to sixteen processes")
        if any(row["command"][0] in ("set-signal", "enroll") for row in group):
            raise ValueError("recorder configuration must be quiescent")
        width = group_width(batch, group, widths.get(batch))
        if tail and (width is None or len(group) < width):
            return batch, group[0]["index"]
        if width is not None and len(group) != width:
            raise ValueError(f"batch_size disagrees with retained rows in batch {batch}")
    return None
