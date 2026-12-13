from __future__ import annotations

import json
import sys
from pathlib import Path

from tools.sim.schedule import Operation

BARRIER_TIMEOUT = 75
BARRIER_MESSAGE = "simulation start barrier did not open"


def arguments(operation: Operation, commons: Path, python: str = sys.executable) -> list[str]:
    signal_command = json.dumps([python, "-B", "-m", "tools.sim.recorder"])
    args = operation.command.copy()
    for index, option in enumerate(operation.command[:-1], start=1):
        if option == "--commons" and args[index] == "${COMMONS}":
            args[index] = str(commons)
        elif option == "--signal-command" and args[index] == "${SIGNAL_COMMAND}":
            args[index] = signal_command
    if operation.participant is not None:
        position = args.index("--") if "--" in args else len(args)
        args[position:position] = [
            "--enrollment",
            str(commons / "enrollments" / f"{operation.participant}.json"),
        ]
    return args
