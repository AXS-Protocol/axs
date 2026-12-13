"""Run discovered scenario modules in parallel within one required check."""

from __future__ import annotations

import io
import multiprocessing
import os
import time
import unittest
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

WORKERS = 4


def run_module(suite: unittest.TestSuite | unittest.TestCase) -> tuple[int, int, bool, str]:
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    return result.testsRun, len(result.skipped), result.wasSuccessful(), stream.getvalue()


def main() -> int:
    start = time.monotonic()
    total = ran = skipped = 0
    passed = False
    try:
        suite = unittest.TestLoader().discover("tests/scenarios", top_level_dir=".")
        total = suite.countTestCases()
        if not total or os.environ.get("AXS_SCENARIOS_SKIP_SLOW") == "1":
            raise SystemExit("A full scenario suite is required")
        modules = sorted(suite, key=lambda group: group.countTestCases(), reverse=True)
        context = multiprocessing.get_context("spawn")
        with ProcessPoolExecutor(max_workers=WORKERS, mp_context=context) as pool:
            jobs = [pool.submit(run_module, group) for group in modules if group.countTestCases()]
            success = True
            for job in as_completed(jobs):
                count, omitted, ok, output = job.result()
                print(output, flush=True)
                ran += count
                skipped += omitted
                success &= ok
        passed = success and ran == total and skipped == 0
        return 0 if passed else 1
    finally:
        elapsed = time.monotonic() - start
        summary = (
            f"Scenarios {'passed' if passed else 'failed'} in {elapsed:.1f} seconds"
            f" ({ran}/{total} run, {skipped} skipped, {WORKERS} workers)."
        )
        print(summary)
        if target := os.environ.get("GITHUB_STEP_SUMMARY"):
            with Path(target).open("a", encoding="utf-8") as report:
                print(summary, file=report)


if __name__ == "__main__":
    raise SystemExit(main())
