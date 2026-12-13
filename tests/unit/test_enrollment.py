from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from axs import enrollment

from .support import Commons


class ProtocolBoundary(unittest.TestCase):
    def test_parent_after_directory_link_uses_the_opened_commons(self) -> None:
        c = Commons(self, "alice")
        child = Path(c.folder, "child")
        child.mkdir()
        link = Path(c.temporary, "left", "link")
        link.parent.mkdir()
        link.symlink_to(child)
        alias = link / ".." / "enrollments" / "alice.json"
        self.assertTrue(alias.samefile(c.enrollment("alice")))
        result = c.run("whoami", "--enrollment", str(alias))
        self.assertEqual(result.exit_status(), 0, result.document())
        self.assertEqual(result.document()["commons"], c.ok_as("alice", "whoami")["commons"])

    def test_init_at_the_filesystem_basename_limit(self) -> None:
        c = Commons(self)
        maximum = os.pathconf(c.temporary, "PC_NAME_MAX")
        target = Path(c.temporary, "x" * maximum)
        target.mkdir()
        result = c.run("init", "--commons", str(target), "--name", "team")
        self.assertEqual(result.exit_status(), 0, result.document())
        self.assertTrue((target / "commons.sqlite").is_file())

    def test_enrollment_reuses_only_real_work_directories(self) -> None:
        for kind in ("file", "link"):
            with self.subTest(kind=kind):
                c = Commons(self)
                before = c.head()
                outgoing = Path(c.folder, "work", "bob", "outgoing")
                outgoing.parent.mkdir()
                if kind == "file":
                    outgoing.touch()
                else:
                    outgoing.symlink_to(c.temporary)
                result = c.run("enroll", "--commons", c.folder, "bob")
                self.assertEqual(result.exit_status(), 3, result.document())
                self.assertEqual(result.document()["failure"]["code"], "file_error")
                self.assertEqual(c.head(), before)
                self.assertFalse(Path(c.enrollment("bob")).exists())
                self.assertFalse(Path(c.folder, "bin", "bob").exists())
                outgoing.unlink()
                outgoing.mkdir()
                c.enroll("bob")
                self.assertEqual(c.ok_as("bob", "whoami")["participant"], "bob")

    def test_unproven_outside_commons_precedes_location(self) -> None:
        c = Commons(self, "a")
        path = Path(c.temporary, "misplaced.json")
        for content in (None, b"?", Path(c.enrollment("a")).read_bytes()):
            if content is not None:
                path.write_bytes(content)
            reply = c.run("whoami", "--enrollment", str(path))
            if content is not None and len(content) > 1:
                self.assertEqual(reply.exit_status(), 3)
                self.assertEqual(reply.document()["failure"]["code"], "commons_unavailable")
            else:
                self.assertEqual(reply.exit_status(), 2)
                self.assertEqual(reply.document()["refusal"]["code"], "not_enrolled")

    def test_record_bounds_do_not_hide_malformed_claims_from_store(self) -> None:
        c = Commons(self, "a")
        path = Path(c.enrollment("a"))
        self.addCleanup(sys.set_int_max_str_digits, sys.get_int_max_str_digits())
        sys.set_int_max_str_digits(640)
        for n, extra in enumerate(
            (b"9007199254740992", b"9" * 4000, b"[" * 7 + b"1" + b"]" * 7), 1
        ):
            with self.subTest(n=n):
                path.write_bytes(b'{"axs":1,"extra":' + extra + b"}")
                c.refused_as("a", "not_enrolled", "whoami")
                self.assertEqual(c.query("SELECT count(*) FROM refusals"), [(n,)])

    def test_unproven_file_never_opens_sqlite(self) -> None:
        c = Commons(self, "a")
        path = Path(c.enrollment("a"))
        original = path.read_bytes()
        path.unlink()
        cases = {
            "absent": None,
            "directory": None,
            "depth nine": b'{"axs":1,"x":' + b"[" * 8 + b"0" + b"]" * 8 + b"}",
            "depth two thousand": b'{"axs":1,"x":' + b"[" * 1999 + b"0" + b"]" * 1999 + b"}",
            "repeated": b'{"axs":1,"nested":{"n":0,"n":1}}',
            "nested null": b'{"axs":1,"extra":[null]}',
            "float": b'{"axs":1,"extra":1.0}',
            "nonfinite": b'{"axs":1,"extra":NaN}',
            "boolean protocol": b'{"axs":true}',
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


class ReadMarker(unittest.TestCase):
    def test_fifo_with_a_reader_is_never_touched(self):
        c = Commons(self, "alice")
        marker = Path(c.folder, "work", "alice", "last-read")
        os.mkfifo(marker)
        reader = os.open(marker, os.O_RDONLY | os.O_NONBLOCK)
        self.addCleanup(os.close, reader)
        os.utime(marker, (1, 1))
        with self.assertRaises(OSError):
            enrollment.touch_last_read(c.folder, "alice")
        self.assertEqual(marker.stat().st_mtime_ns, 1_000_000_000)
        self.assertIsNone(enrollment.last_read_ms(c.folder, "alice"))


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
