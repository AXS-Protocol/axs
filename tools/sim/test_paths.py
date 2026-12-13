from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools.sim.launch import launch
from tools.sim.paths import named, new_run
from tools.sim.schedule import Operation


class LaunchRequests(unittest.TestCase):
    def test_launcher_validates_saved_names_and_operations_before_writing(self):
        with TemporaryDirectory() as directory, patch("tools.sim.paths.ROOT", Path(directory)):
            run = new_run("history")
            request = named("launch.json", run)
            base = {
                "operation": Operation("peer-0", ["worklist"]).document(),
                "ready": "ready-1",
                "barrier": "barrier-1",
                "state": "state-1",
                "source_copy": None,
            }
            variants = [
                {**base, "ready": "../outside"},
                {**base, "barrier": "/outside"},
                {**base, "state": ".."},
                {**base, "source_copy": "../outside"},
                {
                    **base,
                    "operation": Operation(None, ["init", "--commons", "/outside"]).document(),
                },
            ]
            for data in variants:
                request.write_text(json.dumps(data), encoding="utf-8")
                with self.subTest(data=data), self.assertRaises(ValueError):
                    launch(run.name, request.name)
                self.assertFalse(named("ready-1", run).exists())
