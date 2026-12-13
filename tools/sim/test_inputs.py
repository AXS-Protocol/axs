from __future__ import annotations

import asyncio
import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.sim import controls, run
from tools.sim.paths import named
from tools.sim.replay import load, read_rows
from tools.sim.runner import package_hashes


class SimulationInputs(unittest.TestCase):
    def test_history_does_not_follow_a_replacement_link(self):
        with TemporaryDirectory() as directory, patch("tools.sim.paths.ROOT", Path(directory)):
            target = named("other")
            target.write_bytes(b"{}\n")
            self.assertEqual(read_rows(target), [{}])
            history = named("history")
            history.symlink_to(target)
            with self.assertRaises(OSError):
                read_rows(history)

    def test_copy_must_match_the_checked_source_before_planting(self):
        with TemporaryDirectory() as directory, patch("tools.sim.controls.ROOT", Path(directory)):
            root = Path(directory)
            package = root / "src" / "axs"
            package.mkdir(parents=True)
            resource = package / "vocabulary.json"
            resource.write_bytes(b"{}")
            recorded = package_hashes(root)
            controls.verify_source(recorded, root)
            controls.copy_for_control(root / "clean", recorded)
            resource.write_bytes(b"{} ")
            with self.assertRaisesRegex(ValueError, "current package"):
                controls.copy_for_control(root / "changed", recorded)

    def test_control_and_replay_reject_oversize_before_parsing(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "seed-1.jsonl"
            with path.open("xb") as stream:
                stream.truncate(33 * (1 << 20) + 1)
            with self.assertRaisesRegex(ValueError, "history exceeds its byte limit"):
                load(path)
            with self.assertRaisesRegex(ValueError, "history exceeds its byte limit"):
                asyncio.run(controls.run(path))

    def test_history_must_be_a_regular_file_with_bounded_rows(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            with self.assertRaisesRegex(ValueError, "regular file"):
                read_rows(folder)
            path = folder / "seed-1.jsonl"
            path.write_bytes(b"{}\n" * 3002)
            self.assertEqual(len(read_rows(path)), 3002)
            with path.open("ab") as stream:
                stream.write(b"{}\n")
            with self.assertRaisesRegex(ValueError, "row limit"):
                read_rows(path)

    def assert_censored(self, main, *args):
        with patch("sys.argv", ["sim", *args]), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(), 2)
        reply = json.loads(output.getvalue())
        self.assertEqual(reply["result"], "censored")
        self.assertTrue(reply["error"])

    def test_file_in_place_of_root_is_preserved(self):
        with TemporaryDirectory() as directory, patch("tools.sim.paths.ROOT", Path(directory)):
            root = Path(directory) / ".local" / "sim"
            root.parent.mkdir()
            root.write_bytes(b"keep")
            for main, args in ((run.main, []), (controls.main, ["--baseline", "existing"])):
                with self.subTest(main=main), patch("sys.argv", ["sim", *args]):
                    with (
                        redirect_stderr(io.StringIO()) as errors,
                        self.assertRaises(SystemExit) as e,
                    ):
                        main()
                    self.assertEqual(e.exception.code, 2)
                    self.assertIn("cannot resolve simulation name", errors.getvalue())
                    self.assertEqual(root.read_bytes(), b"keep")

    def test_collision_cannot_reuse_evidence(self):
        with TemporaryDirectory() as directory, patch("tools.sim.paths.ROOT", Path(directory)):
            previous = named("history-123")
            previous.mkdir()
            marker = previous / "summary.json"
            marker.write_bytes(b"keep")
            with patch("tools.sim.paths.time.time_ns", return_value=123):
                self.assert_censored(run.main)
            self.assertEqual(list(previous.iterdir()), [marker])
            self.assertEqual(marker.read_bytes(), b"keep")
