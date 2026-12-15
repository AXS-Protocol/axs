from __future__ import annotations

import errno
import json
import os
import re
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from axs import cli, enrollment

from .support import run_axs


class InitPublication(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.parent = Path(folder.name).absolute()
        self.target = self.parent / "team's $(space)"
        self.argv = ["init", "--commons", os.path.relpath(self.target), "--name", "team"]

    def check_published(self, ended, cause, code="file_error", *, staged_id=None):
        self.assertEqual(list(self.parent.iterdir()), [self.target])
        failure = ended.document()["failure"]
        self.assertEqual(
            (ended.exit_status(), failure["code"], failure["committed"]), (4, code, "unknown")
        )
        self.assertEqual(
            shlex.split(failure["next"]), ["axs", "status", "--commons", str(self.target)]
        )
        document = json.loads((self.target / "commons.json").read_bytes())
        self.assertEqual(document["name"], "team")
        actual = document["id"]
        if staged_id is not None:
            self.assertNotEqual(actual, staged_id)
            self.assertNotIn(actual, failure["detail"])
        ids = re.findall(
            r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", failure["detail"], re.IGNORECASE
        )
        self.assertEqual(ids, [staged_id or actual])
        self.assertEqual(failure["detail"].split(". ", 1)[0], f"Publication failed ({cause})")
        self.assertNotIn(str(self.parent), failure["detail"])
        self.assertIn("commons.json", failure["detail"])
        self.assertEqual(cli.run(self.argv).document()["refusal"]["code"], "commons_exists")

    def check_unpublished(self, ended):
        self.assertEqual(list(self.parent.iterdir()), [])
        failure = ended.document()["failure"]
        self.assertEqual(
            (ended.exit_status(), failure["code"], failure["committed"]), (3, "file_error", "no")
        )
        self.assertNotIn("next", failure)

    def test_parent_open_fails(self) -> None:
        real_open = os.open

        def fail_parent(path, *args, **kwargs):
            if path == str(self.parent):
                raise OSError(errno.EIO, "parent open", "44444444-1234-4321-a012-123456789abc")
            return real_open(path, *args, **kwargs)

        with (
            mock.patch.object(os, "open", fail_parent),
            mock.patch.object(os, "supports_dir_fd", os.supports_dir_fd | {fail_parent}),
        ):
            ended = cli.run(self.argv)
        self.check_published(ended, "OSError, EIO")
        self.assertNotIn("parent open", ended.document()["failure"]["detail"])

    def test_parent_close_fails(self) -> None:
        real_close = os.close

        def fail_parent(fd):
            parent = os.path.samestat(os.fstat(fd), self.parent.stat())
            real_close(fd)
            if parent:
                raise OSError("parent close")

        with mock.patch.object(os, "close", fail_parent):
            ended = cli.run(self.argv)
        self.check_published(ended, "OSError")
        self.assertNotIn("parent close", ended.document()["failure"]["detail"])

    def fail_sync(self, parent, error):
        real_sync = enrollment.sync

        def fail(fd):
            is_parent = os.path.samestat(os.fstat(fd), self.parent.stat())
            if is_parent == parent and (parent or any(self.parent.glob(".*/commons.sqlite"))):
                raise error
            real_sync(fd)

        with mock.patch.object(enrollment, "sync", fail):
            return cli.run(self.argv)

    def test_parent_sync_fails(self) -> None:
        ended = self.fail_sync(True, PermissionError(errno.EACCES, "sync"))
        self.check_published(ended, "PermissionError, EACCES")

    def test_setup_publication_failure_points_to_the_same_team(self) -> None:
        self.argv = ["setup", "a", "b", "--commons", str(self.target)]
        ended = self.fail_sync(True, PermissionError(errno.EACCES, "sync"))
        self.assertEqual(ended.exit_status(), 4)
        failure = ended.document()["failure"]
        command = shlex.split(failure["next"])
        self.assertEqual(command, ["axs", "status", "--commons", str(self.target)])
        status = cli.run(command[1:]).document()
        self.assertIn(status["commons"]["id"], failure["detail"])
        self.assertEqual(set(status["participants"]), {"a", "b"})

    def test_unmapped_errno_reports_only_the_exception_type(self) -> None:
        ended = self.fail_sync(True, OSError(987654, "sync error", str(self.parent)))
        self.check_published(ended, "OSError")
        detail = ended.document()["failure"]["detail"]
        self.assertNotIn("987654", detail.split("staged ID")[0])
        self.assertNotIn("sync error", detail)

    def test_staged_store_sync_fails_before_publication(self) -> None:
        self.check_unpublished(self.fail_sync(False, OSError("sync")))

    def fail_rename(self, interrupt):
        rename = os.rename

        def fail(src, dst, **kwargs):
            if dst != str(self.target):
                return rename(src, dst, **kwargs)
            if interrupt:
                rename(src, dst, **kwargs)
                raise KeyboardInterrupt
            raise OSError("rename failed")

        with (
            mock.patch.object(os, "rename", fail),
            mock.patch.object(os, "supports_dir_fd", os.supports_dir_fd | {fail}),
        ):
            return cli.run(self.argv)

    def test_rename_fails(self) -> None:
        self.check_unpublished(self.fail_rename(False))

    def test_interrupted_just_after_rename(self) -> None:
        self.check_published(self.fail_rename(True), "KeyboardInterrupt", "storage_error")

    def test_competing_init_publishes_the_same_name_before_rename(self) -> None:
        self.check_competitor(publish_first=True)

    def test_another_init_after_interruption_before_inspection(self) -> None:
        self.check_competitor(publish_first=False)

    def check_competitor(self, *, publish_first: bool) -> None:
        rename = os.rename
        staged_id = winner = None

        def compete(src, dst, **kwargs):
            nonlocal staged_id, winner
            if dst != str(self.target):
                return rename(src, dst, **kwargs)
            staged = json.loads((Path(src) / "commons.json").read_text(encoding="utf-8"))
            staged_id = staged["id"]
            if publish_first:
                winner = run_axs(self.argv)
            raise KeyboardInterrupt

        with (
            mock.patch.object(os, "rename", compete),
            mock.patch.object(os, "supports_dir_fd", os.supports_dir_fd | {compete}),
        ):
            ended = cli.run(self.argv)
        if not publish_first:
            self.assertEqual(list(self.parent.iterdir()), [])
            winner = run_axs(self.argv)
        self.assertIsNotNone(staged_id)
        status, document, _ = winner
        self.assertEqual(status, 0, document)
        self.assertNotEqual(staged_id, document["commons"]["id"])
        self.check_published(ended, "KeyboardInterrupt", "storage_error", staged_id=staged_id)
