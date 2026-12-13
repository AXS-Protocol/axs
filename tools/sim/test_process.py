from __future__ import annotations

import asyncio
import os
import sys
import unittest

from tools.sim.process import capture


class BoundedProcess(unittest.TestCase):
    def run_child(self, code: str, seconds: float = 2, cap: int = 1024):
        return asyncio.run(
            capture([sys.executable, "-B", "-c", code], dict(os.environ), seconds, cap)
        )

    def test_exit_and_both_streams(self):
        result = self.run_child(
            "import sys; print('out'); print('err', file=sys.stderr); sys.exit(2)"
        )
        self.assertEqual((result.observation, result.exit_status), ("completed", 2))
        self.assertEqual((result.stdout, result.stderr), ("out\n", "err\n"))

    def test_timeout_is_not_success(self):
        result = self.run_child("import time; time.sleep(30)", seconds=0.1)
        self.assertEqual(result.observation, "timeout")
        self.assertNotEqual(result.exit_status, 0)

    def test_output_is_capped_without_waiting_for_exit(self):
        result = self.run_child("import os;\nwhile True: os.write(1, b'x'*8192)")
        self.assertEqual(result.observation, "output_limit")
        self.assertEqual(len(result.stdout), 1024)

    def test_non_utf8_is_not_silently_repaired(self):
        result = self.run_child("import os; os.write(1, b'\\xff')")
        self.assertEqual(result.observation, "invalid_utf8")

    def test_missing_program_is_not_a_protocol_refusal(self):
        result = asyncio.run(capture(["/nonexistent-axs-simulation-child"], {}, 1, 1024))
        self.assertEqual(result.observation, "launch_error")
        self.assertIsNone(result.exit_status)


if __name__ == "__main__":
    unittest.main()
