from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from axs import enrollment

from .support import Commons


class ProtocolBoundary(unittest.TestCase):
    def test_unproven_file_never_opens_sqlite(self) -> None:
        c = Commons(self, "a")
        path = Path(c.enrollment("a"))
        original = path.read_bytes()
        path.unlink()
        cases = {
            "absent": None,
            "directory": None,
            "invalid UTF-8": b"\xff",
            "malformed": b"{",
            "null": b'{"axs":null}',
            "array": b"[]",
            "missing version": b"{}",
            "long": original.ljust(4097) + b"x",
        }
        for name, data in cases.items():
            with self.subTest(case=name), mock.patch("sqlite3.connect") as connect:
                if name == "directory":
                    path.mkdir()
                if data is not None:
                    path.write_bytes(data)
                result = c.as_("a", "whoami")
                if path.is_dir():
                    path.rmdir()
                connect.assert_not_called()
                self.assertEqual(result.exit_status(), 2)
                self.assertEqual(result.document()["refusal"]["code"], "not_enrolled")


class DurableWrite(unittest.TestCase):
    def test_rename_failure_removes_only_the_temporary_file(self) -> None:
        error = OSError("rename failed")
        with (
            tempfile.TemporaryDirectory() as root,
            enrollment.folder(root) as fd,
            mock.patch.object(os, "rename", side_effect=error),
        ):
            with self.assertRaises(OSError) as caught:
                enrollment.write_durably(fd, "record", b"data", enrollment.PRIVATE_FILE)
            self.assertIs(caught.exception, error)
            self.assertEqual(os.listdir(fd), [])

    def test_unlink_failure_preserves_the_rename_error(self) -> None:
        error = OSError("rename failed")
        with (
            tempfile.TemporaryDirectory() as root,
            enrollment.folder(root) as fd,
            mock.patch.object(os, "rename", side_effect=error) as rename,
            mock.patch.object(os, "unlink", side_effect=OSError("unlink failed")) as unlink,
        ):
            with self.assertRaises(OSError) as caught:
                enrollment.write_durably(fd, "record", b"data", enrollment.PRIVATE_FILE)
            self.assertIs(caught.exception, error)
            temporary = rename.call_args.args[0]
            unlink.assert_called_once_with(temporary, dir_fd=fd)
            self.assertEqual(os.listdir(fd), [temporary])
