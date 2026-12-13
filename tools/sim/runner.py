from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import shutil
import sys
import time
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from tools.sim.invocation import BARRIER_MESSAGE, BARRIER_TIMEOUT, arguments
from tools.sim.paths import ROOT, named
from tools.sim.process import capture
from tools.sim.recorder import recording
from tools.sim.schedule import ARTIFACT, DIGEST, GeneratedSchedule, Operation

READS = frozenset(
    ("whoami", "drafts", "receipt", "await", "watch", "read", "pending", "status", "audit")
)
EXITS = frozenset((0, 1, 2, 3, 4, 64))
CENSORED_STEPS = ("timeout", "output_limit", "launch_error")
VOCABULARY = json.loads((ROOT / "spec" / "vocabulary.json").read_text(encoding="utf-8"))
REFUSALS = frozenset(VOCABULARY["refusals"])
FAILURES = frozenset(VOCABULARY["failures"])
PRECOMMIT_ONLY = frozenset(
    ("commons_unavailable", "draft_error", "unsupported_platform", "audit_failed")
)


def finite_number(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("JSON number must be finite")
    return value


def strict_object(text: str) -> dict:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON member")
            result[key] = value
        return result

    def constant(value):
        raise ValueError(f"non-JSON constant: {value}")

    try:
        decoder = json.JSONDecoder(
            object_pairs_hook=pairs, parse_constant=constant, parse_float=finite_number
        )
        result, end = decoder.raw_decode(text)
    except RecursionError as error:
        raise ValueError("reply nesting exceeds the observer parser") from error
    if not isinstance(result, dict) or text[end:] != "\n":
        raise ValueError("reply must be one JSON object followed by newline")
    return result


def has_diagnostic(value: object, codes: frozenset[str]) -> bool:
    return (
        isinstance(value, dict)
        and isinstance(value.get("code"), str)
        and value["code"] in codes
        and isinstance(value.get("detail"), str)
    )


def failure_matches(command: str, status: int, failure: dict) -> bool:
    if not has_diagnostic(failure, FAILURES):
        return False
    code = failure["code"]
    if code == "audit_failed" and command != "audit":
        return False
    if status == 4:
        return (
            failure.get("committed") == "unknown"
            and code not in PRECOMMIT_ONLY
            and isinstance(failure.get("next"), str)
        )
    if failure.get("committed") != "no":
        return False
    return "next" not in failure or recovery_matches(command, code, failure["next"])


def recovery_matches(command: str, code: str, hint: object) -> bool:
    if not isinstance(hint, str):
        return False
    if code != "draft_error":
        return command in ("submit", "resubmit")
    if hint == "axs drafts":
        return command in ("discard", "submit")
    action, _, draft = hint.rpartition(" ")
    try:
        if str(UUID(draft)) != draft:
            return False
    except ValueError:
        return False
    return (action == "axs discard" and command in ("drafts", "resubmit", "submit")) or (
        action == "axs resubmit" and command == "submit"
    )


def success_matches(command: str, status: int, reply: dict) -> bool:
    if command == "await":
        return reply.get("satisfied") is (status == 0)
    if command == "watch":
        new = reply.get("new")
        return type(new) is int and (new > 0 if status == 0 else new == 0)
    return status == 0


def exit_matches(command: str, status: int, reply: dict | None) -> bool:
    if type(status) is not int or status not in EXITS or not isinstance(reply, dict):
        return False
    endings = reply.keys() & {"failure", "refusal", "usage"}
    if status in (0, 1):
        return reply.get("ok") is True and not endings and success_matches(command, status, reply)
    if reply.get("ok") is not False:
        return False
    if status == 2:
        return endings == {"refusal"} and has_diagnostic(reply["refusal"], REFUSALS)
    if status == 64:
        return endings == {"usage"} and isinstance(reply["usage"], str)
    return endings == {"failure"} and failure_matches(command, status, reply["failure"])


def expects_stable_head(step: dict) -> bool:
    args = step["command"]
    if args[0] in READS or args[0] == "discard" or args[:2] == ["artifact", "get"]:
        return True
    reply = step["reply"]
    if step["exit_status"] != 0 or not isinstance(reply, dict) or reply.get("ok") is not True:
        return False
    if args[0] == "worklist":
        return reply.get("items") == []
    if args[0] in ("submit", "resubmit") or args[:2] == ["artifact", "put"]:
        return reply.get("duplicate") is True
    received = reply.get("received")
    return (
        args[0] == "receive"
        and isinstance(received, list)
        and bool(received)
        and all(isinstance(item, dict) and item.get("duplicate") is True for item in received)
    )


def worklist_ids(step: dict) -> set[tuple[str, str]]:
    participant = step.get("participant")
    if (
        step["command"][0] != "worklist"
        or not isinstance(participant, str)
        or step["observation"] != "completed"
        or step["exit_status"] != 0
        or not isinstance(step["reply"], dict)
        or step["reply"].get("ok") is not True
    ):
        return set()
    items = step["reply"].get("items")
    if not isinstance(items, list):
        return set()
    observed = set()
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("record"), dict):
            return set()
        identity = item["record"].get("id")
        if not isinstance(identity, str) or not identity:
            return set()
        observed.add((participant, identity))
    return observed


def failures_for(step: dict, *, repeated_worklist: bool = False) -> list[str]:
    if step["observation"] != "completed":
        return [] if step["observation"] == "injected_crash" else ["observation_incomplete"]
    failures = []
    if not exit_matches(step["command"][0], step["exit_status"], step["reply"]):
        failures.append("G13_framing_or_exit")
    if step["batch"] is None and (
        step["exit_status"] == 2 or repeated_worklist or expects_stable_head(step)
    ):
        if step["journal_before"] is None or step["journal_after"] is None:
            failures.append("journal_observation_missing")
        elif step["journal_before"] != step["journal_after"]:
            failures.append(
                "G8_refusal_changed_journal"
                if step["exit_status"] == 2
                else "G9_read_changed_journal"
            )
    return failures


class History:
    def __init__(self, source: Path, output: Path, deadline: float, command_seconds: float = 15):
        self.source = source
        self.output = output
        self.deadline = deadline
        self.command_seconds = command_seconds
        self.output_bytes = 1 << 20
        self.failures: list[dict] = []
        self.censored = False
        self.steps: list[dict] = []
        self.stream = None
        self.commons = Path()
        self.signal_targets: set[str] = set()
        self.presentations: set[tuple[str, str]] = set()
        self.written_bytes = 0

    def emit(self, row: dict) -> None:
        assert self.stream is not None
        line = json.dumps(row, ensure_ascii=True) + "\n"
        self.written_bytes += len(line.encode("utf-8"))
        if self.written_bytes > 32 * (1 << 20) and row["type"] != "footer":
            raise OverflowError("history output exceeded 32 MiB")
        self.stream.write(line)
        self.stream.flush()

    def seconds(self) -> float:
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("history budget exhausted")
        return min(self.command_seconds, remaining)

    def environment(self, fault: str | None = None) -> dict[str, str]:
        env = dict(
            os.environ,
            PYTHONPATH=os.pathsep.join((str(ROOT), str(self.source / "src"))),
            PYTHONDONTWRITEBYTECODE="1",
        )
        env["HOME"] = str(self.commons.parent / "home")
        env["XDG_CONFIG_HOME"] = str(self.commons.parent / "home" / ".config")
        env.pop("AXS_ENROLLMENT", None)
        env.pop("AXS_FAULT", None)
        if fault is not None:
            env["AXS_FAULT"] = fault
        return env

    def normalize(self, value: str) -> str:
        return value.replace(str(self.commons), "${COMMONS}").replace(sys.executable, "${PYTHON}")

    async def observe(self, role: str, index: int) -> dict | None:
        if not (self.commons / "commons.sqlite").exists():
            return None
        result = await capture(
            [sys.executable, "-B", "-m", "axs", "status", "--commons", str(self.commons)],
            self.environment(),
            self.seconds(),
            self.output_bytes,
        )
        reply = None
        with suppress(ValueError, TypeError):
            reply = strict_object(result.stdout)
        self.emit(
            {"type": "observation", "role": role, "index": index, **asdict(result), "reply": reply}
        )
        if (
            result.observation != "completed"
            or result.exit_status != 0
            or reply is None
            or not exit_matches("status", result.exit_status, reply)
        ):
            raise RuntimeError("journal observer did not complete")
        journal = reply.get("journal")
        if (
            not isinstance(journal, dict)
            or not isinstance(journal.get("position"), int)
            or not isinstance(journal.get("hash"), str)
        ):
            raise RuntimeError("journal observer returned no head")
        return journal

    def prepare(self, op: Operation) -> None:
        if op.command[:2] == ["artifact", "put"]:
            target = self.commons / "work" / str(op.participant) / "outgoing" / "sample.txt"
            if target.parent.is_dir() and not target.exists():
                target.write_bytes(ARTIFACT)

    async def execute(self, op: Operation, index: int, barrier: Path | None = None) -> dict:
        args = arguments(op, self.commons)
        argv = [sys.executable, "-B", "-m", "axs", *args]
        if barrier is not None:
            request = named(f"{self.output.stem}-launch-{index}.json", self.output.parent)
            with request.open("x", encoding="utf-8") as stream:
                json.dump(
                    {
                        "operation": op.document(),
                        "ready": f"{self.output.stem}-ready-{index}",
                        "barrier": barrier.name,
                        "barrier_seconds": self.command_seconds + 1,
                        "state": self.commons.parent.name,
                        "source_copy": None if self.source == ROOT else self.source.name,
                    },
                    stream,
                )
            argv = [
                sys.executable,
                "-B",
                "-m",
                "tools.sim.launch",
                self.output.parent.name,
                request.name,
            ]
        env = self.environment(op.fault)
        if op.command[0] == "signal":
            with recording(self.output, index, env) as lines:
                result = await capture(argv, env, self.seconds(), self.output_bytes, op.stdin)
        else:
            lines = []
            result = await capture(argv, env, self.seconds(), self.output_bytes, op.stdin)
        reply = None
        with suppress(ValueError, TypeError):
            reply = strict_object(result.stdout)
        observation = result.observation
        if (
            barrier is not None
            and result.exit_status == BARRIER_TIMEOUT
            and not result.stdout
            and (
                result.stderr == BARRIER_MESSAGE + "\n"
                or named(f"{self.output.stem}-ready-{index}-timeout", self.output.parent).exists()
            )
        ):
            observation = "launch_error"
        injected = (
            op.fault is not None
            and result.observation == "completed"
            and result.exit_status == 137
            and not result.stdout
        )
        if injected:
            observation = "injected_crash"
        if op.fault is not None and not injected and observation != "launch_error":
            self.failures.append({"step": index, "check": "fault_point_not_reached"})
        row = {
            "type": "step",
            "index": index,
            **op.document(),
            **asdict(result),
            "fault": None
            if op.fault is None
            else {"kind": op.fault, "env": f"AXS_FAULT={op.fault}"},
            "injected_crash": injected,
            "observation": observation,
            "argv": [self.normalize(value) for value in args],
            "bindings": {"COMMONS": str(self.commons), "PYTHON": sys.executable},
            "reply": reply,
        }
        row["signal_capture"] = self.signal_evidence(row, lines)
        return row

    async def group(self, ops: list[Operation], index: int) -> None:
        before = await self.observe("before", index)
        for op in ops:
            self.prepare(op)
        if len(ops) == 1:
            rows = [await self.execute(ops[0], index)]
        else:
            barrier = named(f"{self.output.stem}-barrier-{index}", self.output.parent)
            tasks = [
                asyncio.create_task(self.execute(op, index + offset, barrier))
                for offset, op in enumerate(ops)
            ]
            try:
                ready = [
                    barrier.with_name(f"{self.output.stem}-ready-{index + offset}")
                    for offset in range(len(ops))
                ]
                until = time.monotonic() + self.seconds()
                while not all(path.exists() for path in ready):
                    if time.monotonic() >= until or any(task.done() for task in tasks):
                        raise TimeoutError("children did not reach start barrier")
                    await asyncio.sleep(0.005)
                if any(task.done() for task in tasks) or time.monotonic() >= until:
                    raise TimeoutError("children no longer waiting at start barrier")
                barrier.touch()
                rows = list(await asyncio.gather(*tasks))
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        try:
            after = await self.observe("after", index)
        except (OSError, ValueError, RuntimeError, TimeoutError):
            after = None
            self.censored = True
            self.failures.append({"step": index, "check": "after_observer_incomplete"})
        self.record_group(rows, len(ops), before, after)

    def record_group(
        self, rows: list[dict], width: int, before: dict | None, after: dict | None
    ) -> None:
        for row in rows:
            row.update(journal_before=before, journal_after=after)
            if width > 1:
                row["batch_size"] = width
            self.emit(row)
            self.steps.append(row)
            shown = worklist_ids(row)
            repeated = bool(shown) and shown <= self.presentations
            self.presentations.update(shown)
            for check in failures_for(row, repeated_worklist=repeated):
                if check == "journal_observation_missing":
                    self.censored = True
                self.failures.append({"step": row["index"], "check": check})
            if row["observation"] in CENSORED_STEPS:
                self.censored = True

    def signal_evidence(self, row: dict, lines: list[str]) -> list[str] | None:
        command = row["command"]
        reply = row["reply"] or {}
        if command[0] in ("set-signal", "enroll") and row["exit_status"] == 0:
            target = reply.get("participant")
            if isinstance(target, str):
                if reply.get("signals") is True or (
                    command[0] == "enroll" and "--signal-command" in command
                ):
                    self.signal_targets.add(target)
                elif command[0] == "set-signal":
                    self.signal_targets.discard(target)
        if command[0] != "signal":
            return None
        if lines or isinstance(reply.get("signal"), dict):
            return lines
        targets = [argument for argument in command[1:] if argument != "--"]
        if len(targets) == 1 and targets[0] in self.signal_targets:
            return []
        return None

    async def audit(self) -> dict:
        result = await capture(
            [
                sys.executable,
                "-B",
                "-m",
                "axs",
                "audit",
                "--commons",
                str(self.commons),
                "--artifacts",
            ],
            self.environment(),
            self.seconds(),
            self.output_bytes,
        )
        reply = None
        with suppress(ValueError, TypeError):
            reply = strict_object(result.stdout)
        if result.observation != "completed":
            self.censored = True
        if (
            result.exit_status != 0
            or reply is None
            or not exit_matches("audit", result.exit_status, reply)
            or reply.get("audit") != "pass"
        ):
            self.failures.append({"step": len(self.steps), "check": "G10_final_audit"})
        return {**asdict(result), "reply": reply}

    async def run(self, seed: int, names: list[str], operations: list[Operation]) -> dict:
        with (
            self.output.open("x", encoding="utf-8") as stream,
            TemporaryDirectory(prefix="state-", dir=self.output.parent) as temporary,
        ):
            self.stream = stream
            self.commons = Path(temporary) / "commons"
            (Path(temporary) / "home").mkdir()
            source = await source_identity(self.source)
            provenance = (
                {"generator": operations.generator}
                if isinstance(operations, GeneratedSchedule)
                else {}
            )
            self.emit(
                {
                    "type": "header",
                    "format": "axs-history-1",
                    **provenance,
                    "seed": seed,
                    "participants": names,
                    "source": source,
                    "runner_sha256": {
                        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in sorted(Path(__file__).parent.glob("*.py"))
                    },
                    "inputs": [
                        {
                            "filename": "sample.txt",
                            "size": len(ARTIFACT),
                            "sha256": DIGEST,
                            "generator": "literal",
                            "text": ARTIFACT.decode(),
                        }
                    ],
                    "limits": {
                        "history_seconds": max(0, self.deadline - time.monotonic()),
                        "command_seconds": self.command_seconds,
                        "output_bytes": self.output_bytes,
                        "max_commands": len(operations),
                    },
                }
            )
            final_audit = None
            index = 0
            try:
                while index < len(operations) and not self.failures:
                    group = [operations[index]]
                    if group[0].batch is not None:
                        while (
                            index + len(group) < len(operations)
                            and operations[index + len(group)].batch == group[0].batch
                        ):
                            group.append(operations[index + len(group)])
                    await self.group(group, index)
                    index += len(group)
                final_audit = await self.audit()
            except (OSError, ValueError, RuntimeError, TimeoutError, OverflowError) as error:
                self.censored = True
                self.failures.append(
                    {"step": index, "check": "runner_incomplete", "detail": str(error)}
                )
            try:
                final_source = await source_identity(self.source, self.deadline)
                self.seconds()
            except (OSError, ValueError, RuntimeError) as error:
                self.censored = True
                self.failures.append(
                    {"step": index, "check": "source_unverified", "detail": str(error)}
                )
            else:
                if final_source != source:
                    self.censored = True
                    self.failures.append({"step": index, "check": "source_changed"})
            footer = {
                "type": "footer",
                "result": "censored" if self.censored else "fail" if self.failures else "pass",
                "censored": self.censored,
                "failures": self.failures,
                "audit": final_audit,
                "completed_commands": len(self.steps),
            }
            self.emit(footer)
            self.stream = None
            return footer


async def source_identity(root: Path, deadline: float | None = None) -> dict:
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git unavailable for source identity")
    values = []
    for args in (["rev-parse", "HEAD"], ["status", "--porcelain"]):
        seconds = 5 if deadline is None else min(5, deadline - time.monotonic())
        if seconds <= 0:
            raise TimeoutError("source verification deadline exhausted")
        result = await capture([git, "-C", str(root), *args], dict(os.environ), seconds, 1 << 20)
        if result.exit_status != 0 or result.observation != "completed":
            raise RuntimeError("source identity unavailable")
        values.append(result.stdout.strip())
    hashes = package_hashes(root) | {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted((root / "tools" / "sim").rglob("*.py"))
    }
    return {"head": values[0], "dirty": bool(values[1]), "sha256": hashes}


def package_hashes(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted((root / "src").rglob("*"))
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.suffix not in (".pyc", ".pyo")
    }
