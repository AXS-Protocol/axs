from __future__ import annotations

import argparse
import json
import runpy
import sys
import time

from tools.sim.invocation import BARRIER_MESSAGE, BARRIER_TIMEOUT, arguments
from tools.sim.paths import ROOT, named
from tools.sim.replay import validate
from tools.sim.schedule import Operation


def launch(run_name: str, request_name: str) -> None:
    run = named(run_name)
    request = named(request_name, run)
    if request.stat().st_size > 128 * 1024:
        raise ValueError("launch request exceeds its byte limit")
    data = json.loads(request.read_text(encoding="utf-8"))
    op = Operation(**data["operation"])
    validate(op, [f"peer-{i}" for i in range(16)])
    ready = named(data["ready"], run)
    barrier = named(data["barrier"], run)
    commons = named("commons", named(data["state"], run))
    source = ROOT if data["source_copy"] is None else named(data["source_copy"], run)
    wait = data["barrier_seconds"]
    if type(wait) not in (int, float) or not 0 < wait <= 1801:
        raise ValueError("invalid barrier wait")
    ready.touch(exist_ok=False)
    deadline = time.monotonic() + wait
    while not barrier.exists():
        if time.monotonic() >= deadline:
            named(ready.name + "-timeout", run).touch(exist_ok=False)
            print(BARRIER_MESSAGE, file=sys.stderr)
            raise SystemExit(BARRIER_TIMEOUT)
        time.sleep(0.005)
    sys.path.insert(0, str(source / "src"))
    sys.argv = ["axs", *arguments(op, commons)]
    runpy.run_module("axs", run_name="__main__")


def main() -> None:
    parser = argparse.ArgumentParser(description="Internal named simulation launch request.")
    parser.add_argument("run")
    parser.add_argument("request")
    args = parser.parse_args()
    try:
        launch(args.run, args.request)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
