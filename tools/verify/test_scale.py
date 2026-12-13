"""Tests of the scale run's harness (tools/verify/scale.py): its guard, probes and labels."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any, cast
from unittest import mock

from tools.verify import scale


class FakeAxs:
    """The in-process axs, as the build and the probes use it: each enrollment is its name, and
    each author's labels count from 1 (section 4.1), as the store gives them."""

    def __init__(self) -> None:
        self.labels: dict[str, int] = {}

    def __call__(self, argv: list[str]) -> dict[str, Any]:
        if argv[0] == "enroll":
            return {"enrollment": argv[-1]}
        if argv[0] == "submit":
            who = argv[argv.index("--enrollment") + 1]
            self.labels[who] = self.labels.get(who, 0) + 1
            return {"record": {"label": f"{who}-{self.labels[who]}"}}
        if argv[0] == "worklist":
            return {"items": []}
        if argv[0] == "status":
            return {"journal": {"position": 1}}
        return {}


class Ended:
    """A finished process: its output and its exit status."""

    def __init__(self, code: int) -> None:
        self.returncode = code

    def communicate(self) -> tuple[bytes, bytes]:
        return b"{}", b""


class Exits:
    """A runner whose processes end with the given exit statuses, one per start."""

    def __init__(self, *codes: int) -> None:
        self.codes = list(codes)

    def start(self, argv: list[str]) -> tuple[None, Ended]:
        return None, Ended(self.codes.pop(0))


class Scale(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.guard = mock.Mock()
        for name, value in (("axs", FakeAxs()), ("guard", self.guard)):
            patch = mock.patch.object(scale, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def build(self, records: int, count: int) -> dict[str, Any]:
        return scale.build(self.dir, records, count, max_mb=1, min_free_gb=0.0)

    def test_the_disk_is_guarded_before_and_after_every_batch(self) -> None:
        """A run under 300 records was never guarded; a longer one's last batch was not."""
        self.build(5, 4)
        self.assertEqual(self.guard.call_count, 2)
        self.guard.reset_mock()
        self.build(301, 4)
        self.assertEqual(self.guard.call_count, 3)  # before, at 300, after the last

    def test_the_late_receipt_names_a_label_the_build_was_given(self) -> None:
        """p1-{records // 9 - 1} assumed nine writers; with 3 participants p1 writes half."""
        built = self.build(5, 4)  # writers p0, p1, p2: p1 wrote records 2 and 5
        self.assertEqual(built["late"], "p1-2")
        seen: list[list[str]] = []

        def timed(runner: object, argv: list[str]) -> dict[str, Any]:
            seen.append(argv)
            return {"seconds": 0.1, "exit": 0, "exits": [0, 0, 0], "bytes": 1}

        with mock.patch.object(scale, "timed", timed), mock.patch.object(scale, "Axs"):
            scale.measure(built, 30_000)
        receipts = [argv for argv in seen if argv[0] == "receipt"]
        self.assertIn("p1-2", receipts[-1])

    def test_a_failed_repeat_is_the_probes_exit(self) -> None:
        """An audit that failed once, then passed twice, read as a success."""
        got = scale.timed(cast(Any, Exits(3, 0, 0)), ["audit"])
        self.assertEqual((got["exit"], got["exits"]), (3, [3, 0, 0]))
        self.assertEqual(scale.timed(cast(Any, Exits(0, 0, 0)), ["audit"])["exit"], 0)


if __name__ == "__main__":
    unittest.main()
