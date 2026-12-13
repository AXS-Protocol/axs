from __future__ import annotations

import asyncio
import os
import signal
import time
from contextlib import suppress
from dataclasses import dataclass


@dataclass(frozen=True)
class Capture:
    exit_status: int | None
    stdout: str
    stderr: str
    observation: str
    elapsed_ms: int
    started_ms: int
    ended_ms: int


async def _drain(reader: asyncio.StreamReader, target: bytearray, cap: int) -> None:
    while chunk := await reader.read(8192):
        space = cap - len(target)
        target.extend(chunk[:space])
        if len(chunk) > space:
            raise OverflowError("child output exceeded its byte budget")


def _stop(process: asyncio.subprocess.Process) -> None:
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)


async def capture(
    argv: list[str],
    environment: dict[str, str],
    seconds: float,
    output_bytes: int,
    stdin: str = "",
) -> Capture:
    started = time.monotonic()
    started_ms = time.time_ns() // 1_000_000
    stdout = bytearray()
    stderr = bytearray()
    status = "completed"
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            env=environment,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as error:
        return Capture(
            None, "", str(error), "launch_error", 0, started_ms, time.time_ns() // 1_000_000
        )
    assert process.stdout is not None and process.stderr is not None

    async def feed() -> None:
        assert process.stdin is not None
        try:
            process.stdin.write(stdin.encode("utf-8"))
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            process.stdin.close()

    tasks = [
        asyncio.create_task(feed()),
        asyncio.create_task(_drain(process.stdout, stdout, output_bytes)),
        asyncio.create_task(_drain(process.stderr, stderr, output_bytes)),
        asyncio.create_task(process.wait()),
    ]
    try:
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=seconds)
    except TimeoutError:
        status = "timeout"
    except OverflowError:
        status = "output_limit"
    finally:
        _stop(process)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.wait_for(process.communicate(), timeout=2)
    try:
        out = stdout.decode("utf-8")
        err = stderr.decode("utf-8")
    except UnicodeDecodeError:
        status = "invalid_utf8" if status == "completed" else status
        out = stdout.decode("utf-8", errors="replace")
        err = stderr.decode("utf-8", errors="replace")
    return Capture(
        process.returncode,
        out,
        err,
        status,
        int((time.monotonic() - started) * 1000),
        started_ms,
        time.time_ns() // 1_000_000,
    )
