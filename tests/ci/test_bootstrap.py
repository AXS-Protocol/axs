"""The tool installer extracts safely or not at all, and a broken download exits 3."""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from tests.ci.support import TOOLS


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ci_bootstrap", TOOLS / "bootstrap.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Bootstrap(unittest.TestCase):
    def setUp(self) -> None:
        self.bootstrap = load()
        self.scratch = tempfile.TemporaryDirectory()
        self.root = Path(self.scratch.name)
        self.archive = self.root / "tool.tar"
        with tarfile.open(self.archive, "w") as bundle:
            data = b"#!/bin/sh\n"
            member = tarfile.TarInfo("tool/run")
            member.size = len(data)
            bundle.addfile(member, io.BytesIO(data))

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def test_baseline_a_plain_archive_unpacks(self) -> None:
        destination = self.root / "out"
        destination.mkdir()
        self.bootstrap.unpack(self.archive, destination)
        self.assertEqual((destination / "tool" / "run").read_bytes(), b"#!/bin/sh\n")

    def test_plant_python_without_tar_filters_refuses_before_extracting(self) -> None:
        destination = self.root / "out"
        destination.mkdir()
        with patch.dict(vars(tarfile)):
            del vars(tarfile)["data_filter"]
            with self.assertRaisesRegex(ValueError, "3.11.4"):
                self.bootstrap.unpack(self.archive, destination)
        self.assertEqual(list(destination.iterdir()), [])

    def test_plant_download_cut_short_exits_3(self) -> None:
        cut = http.client.IncompleteRead(b"part", 10)
        errors = io.StringIO()
        with (
            patch.object(self.bootstrap, "provision", side_effect=cut),
            patch.object(self.bootstrap, "tool_cache", return_value=self.root),
            patch("sys.argv", ["bootstrap.py", "actionlint"]),
            contextlib.redirect_stderr(errors),
        ):
            try:
                status: object = self.bootstrap.main()
            except http.client.HTTPException as error:
                status = error
        self.assertEqual(status, 3, errors.getvalue())
        self.assertIn("toolchain not installed", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
