"""The pilot's audit line passes a fresh commons and fails each planted contradiction."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.ci.support import REPO

SCRIPT = REPO / "tools" / "pilot" / "audit.sh"


class PilotAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        root = Path(self.scratch.name)
        self.commons = root / "commons"
        self.log = root / "audit.jsonl"
        self.axs = root / "axs"
        self.axs.write_text(
            f'#!/bin/sh\nPYTHONPATH="{REPO / "src"}" exec "{sys.executable}" -B -m axs "$@"\n',
            encoding="utf-8",
        )
        self.axs.chmod(0o755)
        done = subprocess.run(
            [str(self.axs), "init", "--commons", str(self.commons), "--name", "pilot"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def audit(self, commons: Path | None = None) -> tuple[int, str]:
        done = subprocess.run(
            ["/bin/sh", str(SCRIPT), str(self.axs), str(commons or self.commons), str(self.log)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            env={**os.environ, "PYTHON": sys.executable},
        )
        return done.returncode, done.stdout + done.stderr

    def test_baseline_a_fresh_commons_passes_twice_in_one_line_each(self) -> None:
        status, out = self.audit()
        self.assertEqual(status, 0, out)
        self.assertEqual(len(out.splitlines()), 1, out)
        self.assertRegex(out, r"^pilot audit \S+: pass at position \d+ \(hash [0-9a-f]{16}\)")
        status, out = self.audit()
        self.assertEqual(status, 0, out)
        self.assertIn("+0 events since", out)
        self.assertEqual(len(self.log.read_text("utf-8").splitlines()), 2)

    def test_plant_a_log_ahead_of_the_commons_fails(self) -> None:
        status, out = self.audit()
        self.assertEqual(status, 0, out)
        entry = json.loads(self.log.read_text("utf-8"))
        entry["position"] += 5
        self.log.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        status, out = self.audit()
        self.assertEqual(status, 1, out)
        self.assertIn("FAILED position", out)
        self.assertIn("is below", out)

    def test_plant_a_changed_hash_at_the_same_position_fails(self) -> None:
        status, out = self.audit()
        self.assertEqual(status, 0, out)
        entry = json.loads(self.log.read_text("utf-8"))
        entry["hash"] = "0" * 64
        self.log.write_text(json.dumps(entry) + "\n", encoding="utf-8")
        status, out = self.audit()
        self.assertEqual(status, 1, out)
        self.assertIn("differs from the one seen", out)

    def test_plant_the_log_is_locked_from_the_reading_to_the_append(self) -> None:
        status, out = self.audit()
        self.assertEqual(status, 0, out)
        marker = self.axs.with_name("started")
        script = self.axs.read_text().replace("PYTHONPATH=", f'touch "{marker}"\nPYTHONPATH=')
        self.axs.write_text(script)
        with self.log.open("a", encoding="utf-8") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            waiting = subprocess.Popen(
                ["/bin/sh", str(SCRIPT), str(self.axs), str(self.commons), str(self.log)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                env={**os.environ, "PYTHON": sys.executable},
            )
            with self.assertRaises(subprocess.TimeoutExpired):
                waiting.wait(timeout=3)
            ran_while_locked = marker.exists()
            ahead = json.loads(self.log.read_text("utf-8"))
            ahead["position"] += 5
            held.write(json.dumps(ahead) + "\n")
        out, _ = waiting.communicate(timeout=60)
        self.assertTrue(marker.exists())
        self.assertFalse(ran_while_locked)
        self.assertEqual(waiting.returncode, 1, out)
        self.assertIn("is below", out)
        self.assertEqual(len(self.log.read_text("utf-8").splitlines()), 3)

    def test_plant_a_missing_commons_fails_with_the_code(self) -> None:
        status, out = self.audit(self.commons.with_name("absent"))
        self.assertEqual(status, 1, out)
        self.assertRegex(out, r"^pilot audit \S+: FAILED \w+ \(exit [1-9]")


if __name__ == "__main__":
    unittest.main()
