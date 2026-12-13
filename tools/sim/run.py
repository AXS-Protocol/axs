from __future__ import annotations

import argparse
import asyncio
import json
import time

from tools.sim.paths import ROOT, named, new_run
from tools.sim.replay import read_capture, replay_plan
from tools.sim.runner import History
from tools.sim.schedule import generate


def outcome(result: str, prefix: bool) -> dict:
    if not prefix:
        return {"result": result}
    return {"prefix_result": "checks_satisfied" if result == "pass" else result}


async def run(args: argparse.Namespace) -> int:
    deadline = time.monotonic() + args.seconds
    scope = {}
    if args.replay:
        rows, torn = read_capture(named(args.history, named(args.replay)), allow_torn=args.prefix)
        schedule, notice = replay_plan(rows, exact=not args.prefix, torn=torn)
        cases = [schedule]
        if notice is not None:
            scope["replay_prefix"] = notice
    else:
        cases = [
            (
                seed,
                [f"peer-{i}" for i in range(args.participants)],
                generate(seed, args.participants, args.commands),
            )
            for seed in args.seeds
        ]
    output = new_run("history")
    run_key = "prefix_run" if args.prefix else "run"
    print(json.dumps({run_key: output.name, "directory": str(output), **scope}), flush=True)
    results = []
    for seed, names, ops in cases:
        path = named(f"seed-{seed}.jsonl", output)
        result = await History(ROOT, path, deadline).run(seed, names, ops)
        summary = {"seed": seed, "history": str(path), **result}
        if args.prefix:
            summary.update(outcome(summary.pop("result"), True))
        results.append(summary)
        print(
            json.dumps(
                {
                    "seed": seed,
                    **outcome(result["result"], args.prefix),
                    "history": str(path),
                    "failures": result["failures"],
                    **scope,
                }
            ),
            flush=True,
        )
        if result["result"] != "pass":
            if result["result"] == "fail" and args.shrink and time.monotonic() + 20 < deadline:
                prefix = ops[: result["completed_commands"]]
                shrunk = named(f"seed-{seed}-prefix.jsonl", output)
                repeated = await History(ROOT, shrunk, deadline).run(seed, names, prefix)
                print(
                    json.dumps(
                        {
                            "seed": seed,
                            "prefix": str(shrunk),
                            **outcome(repeated["result"], args.prefix),
                            "reproduced": repeated["result"] == "fail"
                            and repeated["failures"] == result["failures"],
                            **scope,
                        }
                    ),
                    flush=True,
                )
            break
    with named("summary.json", output).open("x", encoding="utf-8") as stream:
        json.dump(
            {"planned_seeds": [case[0] for case in cases], run_key + "s": results, **scope},
            stream,
            indent=2,
        )
    if args.prefix:
        return 1
    return 0 if len(results) == len(cases) and all(r["result"] == "pass" for r in results) else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Bounded scripted AXS histories; no native agents.", allow_abbrev=False
    )
    parser.add_argument("--seeds", type=int, nargs="+", default=[1, 7, 42])
    parser.add_argument("--participants", type=int, default=3)
    parser.add_argument("--commands", type=int, default=80)
    parser.add_argument("--seconds", type=float, default=270)
    parser.add_argument("--replay", metavar="RUN")
    parser.add_argument(
        "--prefix", action="store_true", help="replay only whole retained groups and return nonzero"
    )
    parser.add_argument("--history", default="seed-1.jsonl", metavar="NAME")
    parser.add_argument("--shrink", action="store_true")
    args = parser.parse_args()
    if args.prefix and args.replay is None:
        parser.error("--prefix requires --replay")
    if not 3 <= args.participants <= 16 or not 60 <= args.commands <= 1000:
        parser.error("participants must be 3..16 and commands 60..1000")
    if (
        not 0 < args.seconds <= 1800
        or len(args.seeds) > 32
        or len(set(args.seeds)) != len(args.seeds)
        or any(not -(1 << 63) <= seed < (1 << 63) for seed in args.seeds)
    ):
        parser.error("seconds must be 0..1800; at most 32 distinct signed 64-bit seeds")
    try:
        named(args.history, named(args.replay) if args.replay is not None else None)
    except ValueError as error:
        parser.error(str(error))
    try:
        return asyncio.run(run(args))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
        print(json.dumps({"result": "censored", "error": str(error)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
