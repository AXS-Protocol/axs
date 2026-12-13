"""Running a signal command (section 8): an argument list, no shell, a time limit.

Standard input is closed and output is discarded; the outcome is ``queued`` for status 0,
``failed`` for any other status or a command that cannot start, ``unknown`` past the limit.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence

from axs import vocabulary as v
from axs.rules import SIGNAL_CLEANUP_SECONDS, signal_outcome

# The sender's enrollment and the crash test aid are not handed to another runtime.
_WITHHELD = ("AXS_ENROLLMENT", "AXS_SESSION", "AXS_FAULT")


def _completed(
    processes: Mapping[str, subprocess.Popen[bytes]], until: float
) -> Iterator[tuple[str, str]]:
    pending = dict(processes)
    while pending:
        for target, process in list(pending.items()):
            if time.monotonic() >= until:
                return
            try:
                status = process.poll()
                if status is None:
                    continue
            except OSError:
                status = None
            del pending[target]
            yield target, signal_outcome(status)
        remaining = until - time.monotonic()
        if pending and remaining > 0:
            time.sleep(min(remaining, 0.005))


def _stop(processes: Mapping[str, subprocess.Popen[bytes]], deadline: float) -> None:
    for process in processes.values():
        with contextlib.suppress(OSError):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
    for process in processes.values():
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            process.wait(timeout=max(0.0, deadline - time.monotonic()))


def run(
    commands: Mapping[str, Sequence[str]],
    deadline: float,
    *,
    on_outcome: Callable[[str, str], None] | None = None,
) -> dict[str, str]:
    """Report completions as they arrive, within one absolute monotonic deadline."""
    environment = {key: value for key, value in os.environ.items() if key not in _WITHHELD}
    processes: dict[str, subprocess.Popen[bytes]] = {}
    until = deadline - SIGNAL_CLEANUP_SECONDS
    outcomes: dict[str, str] = {}

    def report(target: str, outcome: str) -> None:
        if time.monotonic() < until:
            outcomes[target] = outcome
            if on_outcome is not None:
                on_outcome(target, outcome)

    try:
        for target, argv in commands.items():
            if time.monotonic() >= until:
                break
            try:
                processes[target] = subprocess.Popen(
                    list(argv),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=environment,
                    start_new_session=True,
                    close_fds=True,
                )
            except (OSError, ValueError):
                report(target, v.OUTCOME_FAILED)
        for target, outcome in _completed(processes, until):
            report(target, outcome)
    finally:
        _stop(processes, deadline)
    for target in commands:
        if target not in outcomes:
            outcomes[target] = v.OUTCOME_UNKNOWN
            if on_outcome is not None and time.monotonic() < deadline:
                on_outcome(target, v.OUTCOME_UNKNOWN)
    return outcomes
