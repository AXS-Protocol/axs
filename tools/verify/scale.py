"""Scale trial on a commons of 30,000 records and ten participants, in scratch.

A busy commons takes about 900 records a working day, so a team's channel holds tens of
thousands of records within a month, far more than a test commons of a few hundred. This
builds one, then times what a session does there, each command a fresh process as a session
runs it:

    python -B -m tools.verify.scale DIR [--records 30000] [--participants 10]   (repository root)

The build goes through axs's own command path (`axs.cli.run`, in-process for speed): records of
a working commons' sizes and kinds, nine participants who read and receive as they go, and
one who never reads. Its worklist holds 250, just under section 9's bound of
256 unreceived records per recipient. Then it times: worklist, pending, status, page reads old
and new, a text search over everything, an author and kind
filter, a receipt of the oldest and newest records, for a reader and for the absent one, and
audit with its artifacts. Targets are under 1 s per read and under 60 s for the audit.

A disk guard stops the build when DIR passes --max-mb or the volume's free space falls under
--min-free-gb, so a full disk ends the build, not the machine's other work. Exit 0 when every
timing is within its bound, 1 when one is not, 2 when the run could not be made. DIR must not
exist, and --participants must be at least 3.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import shutil
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TypeVar

from tools.verify.judge import Axs

ROOT = Path(__file__).resolve().parents[2]
WORDS = (
    "round",
    "bundle",
    "verifier",
    "signal",
    "receipt",
    "worklist",
    "journal",
    "audit",
    "commons",
    "channel",
    "artifact",
    "decision",
    "request",
    "result",
    "note",
    "correction",
    "finding",
    "plugin",
    "monitor",
    "review",
    "merge",
    "branch",
    "release",
    "backup",
    "restore",
    "schema",
    "upgrade",
    "stale",
    "delivery",
    "identity",
    "marker",
    "owner",
    "channel",
)
READ_BOUND_S, AUDIT_BOUND_S = 1.0, 60.0
ABSENT_HOLDS = 250  # under section 9's 256 unreceived records per recipient


T = TypeVar("T")


class Draw:
    """Reproducible test data from SHA-256 of a seed and a counter: the same commons on every
    run, without a pseudo-random generator."""

    def __init__(self, seed: int) -> None:
        self.seed, self.count = seed, 0

    def unit(self) -> float:
        self.count += 1
        digest = hashlib.sha256(f"{self.seed}:{self.count}".encode()).digest()
        return int.from_bytes(digest[:8], "big") / 2**64

    def choice(self, items: Sequence[T]) -> T:
        return items[int(self.unit() * len(items))]

    def sample(self, items: Sequence[T], k: int) -> list[T]:
        pool = list(items)
        return [pool.pop(int(self.unit() * len(pool))) for _ in range(k)]

    def lognormal(self, mu: float, sigma: float) -> float:
        z = math.sqrt(-2 * math.log(1 - self.unit())) * math.cos(2 * math.pi * self.unit())
        return math.exp(mu + sigma * z)


class RunError(Exception):
    """The run could not be made."""


def axs(argv: list[str]) -> dict[str, Any]:
    """One command through axs's own path; anything but a success stops the build. axs is
    imported only here, once main has put src on the path."""
    ending = importlib.import_module("axs.cli").run(argv)
    reply = getattr(ending, "reply", None)
    if ending.exit_status() != 0 or not isinstance(reply, dict):
        raise RunError(f"axs {' '.join(argv[:3])}: exit {ending.exit_status()}: {ending}")
    return reply


def guard(folder: Path, max_mb: int, min_free_gb: float) -> None:
    used = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
    free = shutil.disk_usage(folder).free
    if used > max_mb * 2**20 or free < min_free_gb * 2**30:
        raise RunError(f"disk guard: {used / 2**20:.0f} MB used, {free / 2**30:.1f} GiB free")


def body_of(rng: Draw, n: int) -> str:
    """A working commons' sizes: median about 700 bytes, some to 3,600; one unique token each."""
    size = min(int(rng.lognormal(6.5, 0.6)), 3_600)
    words = [f"tok{n:05d}"]
    while sum(len(w) + 1 for w in words) < size:
        words.append(rng.choice(WORDS))
    return " ".join(words)


MIN_PARTICIPANTS = 3  # two who write and read, and the absent one


def build(
    folder: Path, records: int, count: int, max_mb: int, min_free_gb: float
) -> dict[str, Any]:
    commons = folder / "commons"
    axs(["init", "--commons", str(commons), "--name", "scale"])
    # Before any record, then every 300 and after the last, so a run under 300 records and a
    # longer one's final partial batch are guarded too.
    guard(folder, max_mb, min_free_gb)
    names = [f"p{i}" for i in range(count)]
    enrollment = {}
    for name in names:
        reply = axs(["enroll", "--commons", str(commons), "--runtime", "claude-code", name])
        enrollment[name] = str(reply["enrollment"])
    active, absent = names[:-1], names[-1]
    rng = Draw(1)
    asked: dict[str, list[str]] = {name: [] for name in names}  # requests each must answer
    owed_absent = 0
    late = ""  # the latest label the second writer was given, for the late-receipt probe
    started = time.monotonic()
    for n in range(records):
        author = active[n % len(active)]
        args = ["submit", "--enrollment", enrollment[author], "--body", body_of(rng, n)]
        if asked[author] and rng.unit() < 0.3:
            cause = asked[author].pop()
            args += ["--kind", "result", "--cause", cause, "--to", cause.rsplit("-", 1)[0]]
        else:
            # G11: 256 unreceived records per recipient; past it every record to the absent
            # one is refused (the first 30,000 run stopped there at 1,200 records).
            room = owed_absent < ABSENT_HOLDS
            others = [p for p in names if p != author and (p != absent or room)]
            # Never more recipients than there are others (a 3-participant run asked for 3).
            to = rng.sample(others, min(len(others), rng.choice((1, 1, 2, 3))))
            kind = "request" if rng.unit() < 0.08 and len(to) == 1 else "note"
            args += ["--kind", kind, "--to", ",".join(to)]
        label = str(axs(args)["record"]["label"])
        if author == active[1] or not late:
            late = label
        owed_absent += absent in args[args.index("--to") + 1].split(",")
        if "request" in args:
            asked[args[args.index("--to") + 1]].append(label)
        if n % 300 == 299:
            for reader in active:
                while items := axs(["worklist", "--enrollment", enrollment[reader]])["items"]:
                    labels = [str(i["label"]) for i in items]
                    axs(["receive", "--enrollment", enrollment[reader], *labels])
            guard(folder, max_mb, min_free_gb)
            print(f"{n + 1} records, {time.monotonic() - started:.0f} s", flush=True)
    guard(folder, max_mb, min_free_gb)
    return {
        "commons": str(commons),
        "enrollment": enrollment,
        "reader": active[0],
        "absent": absent,
        "late": late,
    }


def timed(runner: Axs, argv: list[str], repeats: int = 3) -> dict[str, Any]:
    """The slowest of REPEATS fresh processes, started by the scenario judge's runner. Every
    repeat's exit is kept and the first that failed is the probe's, so an audit that timed out on
    the store lock and then passed twice is not read as a success."""
    worst, exits, size = 0.0, [], 0
    for _ in range(repeats):
        begin = time.monotonic()
        _, proc = runner.start(argv)
        out, _ = proc.communicate()
        worst = max(worst, time.monotonic() - begin)
        exits.append(proc.returncode)
        size = len(out)
    status = next((e for e in exits if e != 0), 0)
    return {"seconds": round(worst, 3), "exit": status, "exits": exits, "bytes": size}


def measure(built: dict[str, Any], records: int) -> list[dict[str, Any]]:
    who = built["enrollment"]
    reader, absent = who[built["reader"]], who[built["absent"]]
    commons = built["commons"]
    runner = Axs(ROOT / "src", Path(commons).parent)
    head = int(axs(["status", "--enrollment", reader])["journal"]["position"])
    probes = {
        "worklist (reader)": ["worklist", "--enrollment", reader],
        "worklist (absent, 250 owed)": ["worklist", "--enrollment", absent],
        "pending (reader)": ["pending", "--enrollment", reader],
        "pending (absent)": ["pending", "--enrollment", absent],
        "status": ["status", "--enrollment", reader],
        "read oldest page": [
            "read",
            "--enrollment",
            reader,
            "--since",
            "0",
            "--all",
            "--limit",
            "64",
        ],
        "read newest page": [
            "read",
            "--enrollment",
            reader,
            "--since",
            str(head - 300),
            "--all",
            "--limit",
            "64",
        ],
        "text search, all records": [
            "read",
            "--enrollment",
            reader,
            "--since",
            "0",
            "--all",
            "--text",
            "tok00042",
        ],
        "author and kind filter": [
            "read",
            "--enrollment",
            reader,
            "--since",
            "0",
            "--all",
            "--author",
            "p3",
            "--kind",
            "request",
            "--limit",
            "64",
        ],
        "receipt of the first record": ["receipt", "--enrollment", reader, "p0-1"],
        # A label the build was given, not one computed from an assumed number of writers.
        "receipt of a late record": ["receipt", "--enrollment", reader, built["late"]],
        "audit --artifacts": ["audit", "--commons", commons, "--artifacts"],
    }
    rows = []
    for name, argv in probes.items():
        bound = AUDIT_BOUND_S if name.startswith("audit") else READ_BOUND_S
        got = timed(runner, argv)
        rows.append(
            {
                "probe": name,
                **got,
                "bound": bound,
                "within": got["exit"] == 0 and got["seconds"] < bound,
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("dir", type=Path, help="a scratch folder that does not exist yet")
    parser.add_argument("--records", type=int, default=30_000)
    parser.add_argument("--participants", type=int, default=10)
    parser.add_argument("--max-mb", type=int, default=2_000)
    parser.add_argument("--min-free-gb", type=float, default=30.0)
    args = parser.parse_args(argv)
    if args.participants < MIN_PARTICIPANTS:  # with 2, the one author has nobody left to address
        parser.error(f"--participants must be at least {MIN_PARTICIPANTS}")
    sys.path.insert(0, str(ROOT / "src"))
    try:
        args.dir.mkdir(parents=True)
        built = build(args.dir, args.records, args.participants, args.max_mb, args.min_free_gb)
        rows = measure(built, args.records)
    except (RunError, OSError, KeyError, TypeError) as error:
        print(json.dumps({"ok": False, "not_made": str(error)}))
        return 2
    store = Path(built["commons"]) / "commons.sqlite"
    result = {
        "ok": True,
        "records": args.records,
        "participants": args.participants,
        "store_mb": round(store.stat().st_size / 2**20, 1),
        "probes": rows,
    }
    (args.dir / "report.json").write_text(json.dumps(result, indent=2) + "\n", "utf-8")
    print(json.dumps(result, indent=2))
    return 0 if all(r["within"] for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
