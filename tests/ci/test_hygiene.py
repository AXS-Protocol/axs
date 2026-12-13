"""Generated metadata may omit a final newline. Source files still need one."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.ci.support import REPO


class Hygiene(unittest.TestCase):
    def test_generated_sources_list_and_same_name_outside_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tools").mkdir()
            script = root / "tools" / "hygiene.py"
            shutil.copyfile(REPO / "tools" / "hygiene.py", script)
            metadata = root / "src" / "axs_protocol.egg-info"
            metadata.mkdir(parents=True)
            generated = metadata / "SOURCES.txt"
            generated.write_bytes(b"src/axs/cli.py")
            args = [sys.executable, "-I", "-B", str(script)]
            clean = subprocess.run(args, capture_output=True, text=True, check=False, timeout=30)
            self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
            generated.rename(root / "src" / "SOURCES.txt")
            bad = subprocess.run(args, capture_output=True, text=True, check=False, timeout=30)
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            self.assertIn("src/SOURCES.txt: no newline at the end of the file", bad.stdout)
