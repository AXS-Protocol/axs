from __future__ import annotations

import os
import signal
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from tools.sim.paths import named


@contextmanager
def recording(output: Path, index: int, env: dict[str, str]) -> Iterator[list[str]]:
    pipe = named(f"{output.stem}-signal-{index}", output.parent)
    env["AXS_SIM_RUN"] = output.parent.name
    env["AXS_SIM_PIPE"] = pipe.name
    lines: list[str] = []
    os.mkfifo(pipe, 0o600)
    try:
        reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            if not stat.S_ISFIFO(os.fstat(reader).st_mode):
                raise ValueError("recording endpoint must be a pipe")
            yield lines
            with suppress(BlockingIOError):
                lines.extend(os.read(reader, 512).decode("utf-8").splitlines())
        finally:
            os.close(reader)
    finally:
        pipe.unlink(missing_ok=True)


def write_signal(run: str, name: str, text: str) -> None:
    pipe = named(name, named(run))
    writer = os.open(pipe, os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        if not stat.S_ISFIFO(os.fstat(writer).st_mode):
            raise ValueError("recording endpoint must be a pipe")
        line = (text + "\n").encode("utf-8")
        if len(line) > 512 or os.write(writer, line) != len(line):
            raise ValueError("incomplete signal recording")
    finally:
        os.close(writer)


if __name__ == "__main__":
    signal.alarm(5)
    write_signal(os.environ["AXS_SIM_RUN"], os.environ["AXS_SIM_PIPE"], sys.argv[1])
