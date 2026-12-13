#!/usr/bin/env python3
"""Plant one-change defects in a repository copy; record whether judge and suites catch each."""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
JUDGE = ROOT / "tools" / "verify" / "judge.py"
COPIED = (
    "src",
    "tests",
    "spec",
    "tools",
    "integrations",
    ".agents",
    ".claude-plugin",
    "pyproject.toml",
)
JUDGE_LIMIT = 1500.0
SUITE_LIMIT = 3000.0


Done = subprocess.CompletedProcess[str]


@dataclass(frozen=True)
class Plant:
    id: str
    module: str
    old: str
    new: str
    what: str


PLANTS: list[Plant] = [
    Plant(
        "P01",
        "rules.py",
        "    if candidate.author in candidate.recipients:\n",
        "    if False:\n",
        "self-addressed records are admitted",
    ),
    Plant(
        "P02",
        "rules.py",
        "        if cause.exchange != exchange:\n",
        "        if False:\n",
        "causes from two exchanges are admitted",
    ),
    Plant(
        "P03",
        "rules.py",
        "asks(cause.kind) and author in cause.recipients for cause in causes",
        "asks(cause.kind) for cause in causes",
        "a result may answer a request not addressed to its author",
    ),
    Plant(
        "P04",
        "rules.py",
        "any(cause.author == author for cause in causes)",
        "any(True for cause in causes)",
        "a correction may cite another author's record",
    ),
    Plant(
        "P05",
        "rules.py",
        "        if ref.size != stored:\n",
        "        if False:\n",
        "a ref with the wrong size is admitted",
    ),
    Plant(
        "P06",
        "rules.py",
        "if facts.unreceived.get(name, 0) >= v.UNRECEIVED_MAX:",
        "if facts.unreceived.get(name, 0) > v.UNRECEIVED_MAX:",
        "capacity is 257, not 256",
    ),
    Plant(
        "P07",
        "rules.py",
        "    if target.state == v.STATE_ADMITTED:\n",
        "    if False:\n",
        "a record is received before it was presented",
    ),
    Plant(
        "P08",
        "rules.py",
        "if last is not None and now_ms - last < interval_ms:",
        "if last is not None and now_ms - last < 0:",
        "signals are not held a minute apart",
    ),
    Plant(
        "P09",
        "rules.py",
        "    return min(states, key=_STATE_ORDER.index)",
        "    return max(states, key=_STATE_ORDER.index)",
        "a record's state is its most advanced recipient's",
    ),
    Plant(
        "P10",
        "rules.py",
        "    if v.ANSWER_OPEN in answers:\n        return v.ANSWER_OPEN\n",
        "    if v.ANSWER_OPEN in answers and v.ANSWER_ANSWERED not in answers:\n"
        "        return v.ANSWER_OPEN\n",
        "a request is answered once any recipient answers",
    ),
    Plant(
        "P11",
        "rules.py",
        "return v.OUTCOME_QUEUED if returncode == 0 else v.OUTCOME_FAILED",
        "return v.OUTCOME_QUEUED if returncode != 1 else v.OUTCOME_FAILED",
        "a signal command ending 2 or more counts as queued",
    ),
    Plant(
        "P12",
        "rules.py",
        "    if size > v.ARTIFACT_BYTES:",
        "    if size > v.ARTIFACT_BYTES + 1:",
        "an artifact one byte over 8 MiB is stored",
    ),
    Plant(
        "P13",
        "rules.py",
        "for check in (_recipients, _causes, _kind_rule, _refs, _capacity):",
        "for check in (_causes, _recipients, _kind_rule, _refs, _capacity):",
        "causes are checked before recipients",
    ),
    Plant(
        "P14",
        "rules.py",
        "        and hmac.compare_digest(key_digest(claim.key), facts.key_sha256)\n",
        "",
        "an enrollment's key is not checked",
    ),
    Plant(
        "P15",
        "rules.py",
        'return f"{v.SIGNAL_TEXT_PREFIX}{nonce}"',
        'return f"{v.SIGNAL_TEXT_PREFIX}{nonce} "',
        "the signal text carries a trailing space",
    ),
    Plant(
        "P16",
        "record.py",
        "    if size > vocabulary.BODY_BYTES:",
        "    if size > vocabulary.BODY_BYTES + 1:",
        "a body of 8,193 bytes is admitted",
    ),
    Plant(
        "P17",
        "record.py",
        "if not 1 <= len(values) <= vocabulary.RECIPIENTS_MAX:",
        "if not 1 <= len(values) <= vocabulary.RECIPIENTS_MAX + 1:",
        "17 recipients are admitted",
    ),
    Plant(
        "P18",
        "canonical.py",
        "for index, name in enumerate(sorted(value, key=_utf16_key)):",
        "for index, name in enumerate(value):",
        "canonical objects keep insertion order",
    ),
    Plant(
        "P19",
        "canonical.py",
        "    return json.dumps(value, ensure_ascii=False)",
        "    return json.dumps(value)",
        "canonical strings escape every non-ASCII character",
    ),
    Plant(
        "P20",
        "journal.py",
        '            "at_ms": at_ms,\n',
        '            "at_ms": 0,\n',
        "an event's hash leaves out its time",
    ),
    Plant(
        "P21",
        "journal.py",
        "    if event.previous != expected_previous:\n",
        "    if False:\n",
        "the audit does not check that an event names its predecessor",
    ),
    Plant(
        "P22",
        "store.py",
        "        seq = (seq or 0) + 1\n",
        "        seq = (seq or 0) + 2\n",
        "labels count by two",
    ),
    Plant(
        "P23",
        "store.py",
        "        position = self.append_event(v.EVENT_RECORD_PRESENTED, payload, at_ms)\n",
        "        position = self.head()[0]\n",
        "a first presentation is not journalled",
    ),
    Plant(
        "P24",
        "store.py",
        "                (v.STATE_RECEIVED, position, at_ms, record_id, name),\n",
        "                (v.STATE_PRESENTED, position, at_ms, record_id, name),\n",
        "a reception leaves the record presented",
    ),
    Plant(
        "P25",
        "store.py",
        "ORDER BY p.record_position LIMIT ?",
        "ORDER BY p.record_position DESC LIMIT ?",
        "the worklist gives the newest records first",
    ),
    Plant(
        "P26",
        "store.py",
        "[(position, cause, record.author, *v.ASKING_KINDS) for cause in record.causes]",
        "[(position, cause, record.author, *v.ASKING_KINDS) for cause in record.causes[:0]]",
        "a result never marks its request answered",
    ),
    Plant(
        "P27",
        "store.py",
        "        position = self.append_event(v.EVENT_SIGNAL_OUTCOME, payload, at_ms)\n",
        "        position = self.head()[0]\n",
        "a signal's outcome is not journalled",
    ),
    Plant(
        "P28",
        "store.py",
        "                raise storage_failure(error, COMMITTED_NO) from error\n            "
        "raise storage_failure(error, COMMITTED_UNKNOWN) from error",
        "                raise storage_failure(error, COMMITTED_UNKNOWN) from error\n            "
        "raise storage_failure(error, COMMITTED_UNKNOWN) from error",
        "a commit that timed out on the lock reports committed unknown",
    ),
    Plant(
        "P29",
        "commons.py",
        "            reply = None if _fresh(items) else _worklist_reply(opened, name, items, {})\n",
        "            reply = _worklist_reply(opened, name, items, {})\n",
        "a worklist never records a first presentation",
    ),
    Plant(
        "P30",
        "commons.py",
        "        if fresh:\n            opened.present(name, fresh, at_ms)",
        "        if True:\n            opened.present(name, fresh, at_ms)",
        "a worklist with nothing new appends an event",
    ),
    Plant(
        "P31",
        "commons.py",
        "        fresh = [item.id for item in decided if not item.duplicate]\n",
        "        fresh = [item.id for item in decided]\n",
        "receiving again appends an event",
    ),
    Plant(
        "P32",
        "commons.py",
        "        except RefusalError:\n            _remove_draft(ctx, name, draft_id)\n"
        "            raise\n"
        "        ctx.progress.admitted_id = admission.id\n",
        "        except RefusalError:\n            raise\n"
        "        ctx.progress.admitted_id = admission.id\n",
        "a refused draft is kept",
    ),
    Plant(
        "P33",
        "audit.py",
        "            if left != right:\n",
        "            if False:\n",
        "the audit never finds a derived table different",
    ),
    Plant(
        "P34",
        "audit.py",
        "            if _file_digest(self.folder / ARTIFACTS, "
        "_str(digest), _int(size)) != digest:\n",
        "            if False:\n",
        "the audit does not re-hash artifact files",
    ),
    Plant(
        "P35",
        "audit.py",
        "        if hashlib.sha256(data).hexdigest() != admitted.fingerprint:\n",
        "        if False:\n",
        "the audit does not recompute fingerprints",
    ),
    Plant(
        "P36",
        "cli.py",
        'text = json.dumps(ending.document(), indent=2, ensure_ascii=False) + "\\n"',
        "text = json.dumps(ending.document(), indent=2, ensure_ascii=False)",
        "replies lack the final newline",
    ),
    Plant(
        "P37",
        "outcome.py",
        "        if self.committed == COMMITTED_NO:\n            return vocabulary.EXIT_FAILURE",
        "        if self.committed != COMMITTED_NO:\n            return vocabulary.EXIT_FAILURE",
        "exit statuses 3 and 4 are swapped",
    ),
    Plant(
        "P38",
        "store.py",
        "            self.conn.execute(\n"
        '                "UPDATE recipients SET state = ?, received_position = ?, '
        'received_at_ms = ? "\n'
        '                "WHERE record_id = ? AND recipient = ?",\n'
        "                (v.STATE_RECEIVED, position, at_ms, record_id, name),\n"
        "            )\n"
        "            if index == 0:\n"
        '                fault_point("die_after_first_receive_row")\n',
        "            if index == 0:\n"
        '                fault_point("die_after_first_receive_row")\n'
        "            self.conn.execute(\n"
        '                "UPDATE recipients SET state = ?, received_position = ?, '
        'received_at_ms = ? "\n'
        '                "WHERE record_id = ? AND recipient = ?",\n'
        "                (v.STATE_RECEIVED, position, at_ms, record_id, name),\n"
        "            )\n",
        "the receive fault point sits before the first row update",
    ),
]

EXPLAINED: dict[tuple[str, str], str] = {
    ("P38", "judge"): "AXS_FAULT is a test aid that AXS-1 does not specify; the judge drives "
    "only what the specification says",
}


def run(argv: list[str], timeout: float, cwd: Path, env: dict[str, str] | None = None) -> Done:
    """Run an argument list built here (no shell); output as text, the status unchecked."""
    return subprocess.run(
        argv, capture_output=True, text=True, timeout=timeout, cwd=str(cwd), env=env, check=False
    )


def tree_of(repo: Path) -> str:
    """The tree the run judged: a rebase merge gives the commit a new hash but keeps its tree."""
    git = shutil.which("git")
    if git is None:
        return "unknown (no git)"
    head = run([git, "-C", str(repo), "rev-parse", "HEAD^{tree}"], 60, repo).stdout.strip()
    head = head or "unknown"
    dirty = run([git, "-C", str(repo), "status", "--porcelain"], 60, repo).stdout
    return head + (" (with uncommitted changes)" if dirty.strip() else "")


def make_copy(target: Path) -> None:
    target.mkdir(parents=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".mypy_cache", ".ruff_cache")
    for name in COPIED:
        source = ROOT / name
        if source.is_dir():
            shutil.copytree(source, target / name, ignore=ignore)
        else:
            shutil.copy2(source, target / name)


def apply(copy: Path, plant: Plant) -> None:
    path = copy / "src" / "axs" / plant.module
    text = path.read_text("utf-8")
    count = text.count(plant.old)
    if count != 1:
        raise SystemExit(
            f"{plant.id}: the planted text occurs {count} times in {plant.module}, not once"
        )
    changed = text.replace(plant.old, plant.new)
    if changed == text:
        raise SystemExit(f"{plant.id}: the plant changed nothing")
    path.write_text(changed, "utf-8")


def environment(copy: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AXS_") and k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(copy / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


@dataclass
class Verdict:
    caught: bool | None
    detail: str
    seconds: float
    clean: bool = False


def baseline_void(judge: Verdict, suites: Verdict | None) -> str | None:
    """Why an unplanted baseline is not green, or None: exit 0, no FAIL, no ERROR anywhere."""
    if not judge.clean:
        return f"judge: {judge.detail}"
    if suites is not None and not suites.clean:
        return f"suites: {suites.detail}"
    return None


def run_judge(copy: Path, fast: bool) -> Verdict:
    """Caught only by a row that FAILs a check; a row that did not run is a crash."""
    started = time.monotonic()
    argv = [sys.executable, "-I", "-B", str(JUDGE), "--src", str(copy / "src")] + (
        ["--fast"] if fast else []
    )
    try:
        done = run(argv, JUDGE_LIMIT, copy)
    except subprocess.TimeoutExpired:
        return Verdict(None, f"timed out after {JUDGE_LIMIT:.0f} s", time.monotonic() - started)
    return judge_verdict(done.returncode, done.stdout, done.stderr, time.monotonic() - started)


def judge_verdict(status: int, stdout: str, stderr: str, took: float) -> Verdict:
    """Read the judge's FAIL lines; clean only on exit 0 with no FAIL line of any kind."""
    rows = [line.split() for line in stdout.splitlines() if line.startswith("FAIL ")]
    lines = [line for line in stdout.splitlines() if line.startswith("FAIL ")]
    failed = [r[1] for r, line in zip(rows, lines, strict=True) if ": did not run: " not in line]
    crashed = [r[1] for r, line in zip(rows, lines, strict=True) if ": did not run: " in line]
    crash_note = f"; crashed, not counted: {','.join(crashed)}" if crashed else ""
    if failed:
        return Verdict(True, ",".join(failed) + crash_note, took)
    if status == 0 and not lines:
        return Verdict(False, "all rows PASS", took, clean=True)
    if crashed:
        return Verdict(None, f"no row failed a check{crash_note}", took)
    return Verdict(None, f"exit {status} without a FAIL row: {stderr.strip()[-200:]}", took)


TEST_LINE = re.compile(r"^(FAIL|ERROR): (\S+) \(([^)]+)\)", re.MULTILINE)


def run_suites(copy: Path) -> Verdict:
    """Caught only by a FAILed test; ERROR is a crash; scenarios skipped once unit caught it."""
    started = time.monotonic()
    parts = []
    clean = True
    for suite in ("tests/unit", "tests/scenarios"):
        argv = [sys.executable, "-B", "-m", "unittest", "discover", "-s", suite, "-t", "."]
        try:
            done = run(argv, SUITE_LIMIT, copy, environment(copy))
        except subprocess.TimeoutExpired:
            return Verdict(
                None, f"{suite} timed out after {SUITE_LIMIT:.0f} s", time.monotonic() - started
            )
        found = TEST_LINE.findall(done.stderr)
        clean = clean and done.returncode == 0 and not found
        fails = [where for kind, _name, where in found if kind == "FAIL"]
        errors = [where for kind, _name, where in found if kind == "ERROR"]
        short = suite.split("/")[1]
        if fails:
            more = f" and {len(fails) - 1} more" if len(fails) > 1 else ""
            note = f"; {len(errors)} in ERROR, not counted" if errors else ""
            parts.append(f"{short}: FAIL {fails[0]}{more}{note}")
            return Verdict(True, "; ".join(parts), time.monotonic() - started)
        if errors:
            parts.append(f"{short}: {len(errors)} in ERROR only, first {errors[0]}")
        elif done.returncode != 0:
            return Verdict(
                None,
                f"{short} exit {done.returncode} with no test line",
                time.monotonic() - started,
            )
    if any("in ERROR only" in part for part in parts):
        return Verdict(None, "; ".join(parts), time.monotonic() - started)
    return Verdict(
        False, "; ".join(parts) or "both suites OK", time.monotonic() - started, clean=clean
    )


def judge_plant(
    base: Path, plant: Plant | None, suites: bool, fast: bool
) -> tuple[str, Verdict, Verdict | None]:
    name = plant.id if plant else "baseline"
    copy = base / name
    make_copy(copy)
    if plant:
        apply(copy, plant)
    try:
        judge = run_judge(copy, fast)
        suite = run_suites(copy) if suites else None
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    return name, judge, suite


def cell(verdict: Verdict | None, plant_id: str, column: str) -> str:
    if verdict is None:
        return "not run (--no-suites)"
    if verdict.caught is None:
        return f"NOT RUN: {verdict.detail}"
    if verdict.caught:
        return f"CAUGHT ({verdict.detail})"
    reason = EXPLAINED.get((plant_id, column))
    return f"missed, explained: {reason}" if reason else "**MISSED**"


def table_path(name: str, folder: Path) -> Path | None:
    """The table's path: a plain file name, resolved directly in folder; else None."""
    leaf = os.path.basename(name)
    if leaf != name or leaf in {"", ".", ".."}:
        return None
    path = (folder / leaf).resolve()
    return path if path.parent == folder.resolve() and not path.is_dir() else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="The unplanted baseline runs first; it is green only when the judge exits 0 with "
        "no FAIL line and each suite exits 0 with no FAIL and no ERROR; otherwise the run is "
        "void (exit 2). A plant is caught only when a named check fails (ADR 0005): a judge "
        "row that did not run, or a test in ERROR, is a crash, not a catch. A miss not listed "
        "in EXPLAINED is a finding; exit 1 when one exists or a column did not run.",
    )
    parser.add_argument("--only", default="", help="comma-separated plant ids")
    parser.add_argument("--jobs", type=int, default=6, help="plants judged at once")
    parser.add_argument(
        "--table", default="", help="file name for the markdown table, in the current folder"
    )
    parser.add_argument("--no-suites", action="store_true", help="judge column only")
    parser.add_argument(
        "--fast", action="store_true", help="pass --fast to the judge (skips its slow rows)"
    )
    options = parser.parse_args(argv)
    only = {p for p in options.only.split(",") if p}
    if only - {p.id for p in PLANTS}:
        print(f"no such plants: {sorted(only - {p.id for p in PLANTS})}", file=sys.stderr)
        return 2
    plants = [p for p in PLANTS if not only or p.id in only]
    table = table_path(options.table, Path.cwd()) if options.table else None
    if options.table and table is None:
        print(
            f"--table takes a file name in the current folder: {options.table!r}", file=sys.stderr
        )
        return 2
    suites = not options.no_suites
    head = tree_of(ROOT)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="axs-plants-") as tmp:
        base = Path(tmp)
        for plant in plants:
            probe = base / f"probe-{plant.id}"
            probe.mkdir()
            shutil.copytree(
                ROOT / "src", probe / "src", ignore=shutil.ignore_patterns("__pycache__")
            )
            apply(probe, plant)
            shutil.rmtree(probe)
        _, judge0, suite0 = judge_plant(base, None, suites, options.fast)
        print(
            f"baseline: judge {judge0.detail} ({judge0.seconds:.0f} s); suites "
            f"{suite0.detail if suite0 else 'not run'}",
            flush=True,
        )
        void = baseline_void(judge0, suite0)
        if void is not None:
            print(f"VOID: the baseline is not green ({void}); no plant is judged")
            return 2
        results: dict[str, tuple[Verdict, Verdict | None]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, options.jobs)) as pool:
            futures = [
                pool.submit(judge_plant, base, plant, suites, options.fast) for plant in plants
            ]
            for future in concurrent.futures.as_completed(futures):
                name, judge, suite = future.result()
                results[name] = (judge, suite)
                print(
                    f"{name}: judge {cell(judge, name, 'judge')}; suites "
                    f"{cell(suite, name, 'suites')}",
                    flush=True,
                )
    lines = [
        "# Plant table",
        "",
        f"Tree: `{head}`. Python {platform.python_version()} on {platform.system()} "
        f"{platform.machine()}.",
        f"Ran {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}, {len(plants)} plants, "
        f"{options.jobs} at a time, "
        f"{time.monotonic() - started:.0f} s.{' Judge with --fast.' if options.fast else ''}",
        "",
        f"Baseline: judge {judge0.detail}; suites {suite0.detail if suite0 else 'not run'}.",
        "",
        "| Plant | Module | Defect | Judge | Suites |",
        "|---|---|---|---|---|",
    ]
    unexplained = 0
    notrun = 0
    for plant in plants:
        judge, suite = results[plant.id]
        for column, verdict in (("judge", judge), ("suites", suite)):
            if verdict is not None and verdict.caught is None:
                notrun += 1
            elif (
                verdict is not None
                and verdict.caught is False
                and (plant.id, column) not in EXPLAINED
            ):
                unexplained += 1
        lines.append(
            f"| {plant.id} | {plant.module} | {plant.what} | {cell(judge, plant.id, 'judge')} | "
            f"{cell(suite, plant.id, 'suites')} |"
        )
    lines += ["", f"Unexplained misses: {unexplained}. Not run: {notrun}."]
    text = "\n".join(lines) + "\n"
    print(text)
    if table is not None:
        table.write_text(text, "utf-8")
    return 1 if unexplained or notrun else 0


if __name__ == "__main__":
    sys.exit(main())
