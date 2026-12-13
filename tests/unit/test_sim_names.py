from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.sim.paths import named, new_run


class ConfinedNames(unittest.TestCase):
    def test_files_in_place_of_root_components_are_refused(self):
        for component in (".local", ".local/sim"):
            with (
                self.subTest(component=component),
                TemporaryDirectory() as directory,
                patch("tools.sim.paths.ROOT", Path(directory)),
            ):
                occupied = Path(directory) / component
                occupied.parent.mkdir(exist_ok=True)
                occupied.write_bytes(b"keep")
                with self.assertRaises(ValueError) as refusal:
                    named("trial")
                self.assertIsInstance(refusal.exception.__cause__, OSError)
                self.assertEqual(occupied.read_bytes(), b"keep")

    def test_collision_refuses_to_reuse_the_existing_run(self):
        with (
            TemporaryDirectory() as directory,
            patch("tools.sim.paths.ROOT", Path(directory)),
            patch("tools.sim.paths.time.time_ns", return_value=123),
        ):
            previous = new_run("history")
            marker = previous / "summary.json"
            marker.write_bytes(b"keep")
            with self.assertRaises(ValueError) as refusal:
                new_run("history")
            self.assertIsInstance(refusal.exception.__cause__, FileExistsError)
            self.assertEqual(list(previous.iterdir()), [marker])
            self.assertEqual(marker.read_bytes(), b"keep")

    def test_names_reject_paths_and_external_links(self):
        with TemporaryDirectory() as directory, patch("tools.sim.paths.ROOT", Path(directory)):
            root = Path(directory) / ".local" / "sim"
            self.assertEqual(named("seed-1.jsonl"), root / "seed-1.jsonl")
            for invalid in ("", "..", "a/b", "a\\b", "/outside", "a" * 65):
                with self.subTest(name=invalid), self.assertRaises(ValueError):
                    named(invalid)
            (root / "escape").symlink_to(Path(directory))
            with self.assertRaises(ValueError):
                named("escape")
            with self.assertRaises(ValueError):
                named("child", root / "escape")

    def test_root_links_are_refused_and_runs_are_tool_named(self):
        with TemporaryDirectory() as directory, patch("tools.sim.paths.ROOT", Path(directory)):
            one, two = new_run("history"), new_run("history")
            self.assertNotEqual(one, two)
            self.assertTrue(one.is_dir() and two.is_dir())
            root = one.parent
            one.rmdir()
            two.rmdir()
            root.rmdir()
            root.symlink_to(Path(directory))
            with self.assertRaises(ValueError):
                named("history")
