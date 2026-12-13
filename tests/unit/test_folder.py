"""Directory descriptor ownership under interruption."""

from __future__ import annotations

import errno
import inspect
import os
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import FrameType
from unittest.mock import patch

from axs.enrollment import folder


class InterruptedFolder(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.parts = ("work", "alice", "drafts")
        self.root.joinpath(*self.parts).mkdir(parents=True)

    @contextmanager
    def track(self, expected: int) -> Iterator[set[int]]:
        live: set[int] = set()
        real_open, real_close = os.open, os.close

        def acquire(*args, **kwargs) -> int:
            fd = real_open(*args, **kwargs)
            self.assertNotIn(fd, live)
            live.add(fd)
            self.assertLessEqual(len(live), 2)
            return fd

        def release(fd: int) -> None:
            self.assertIn(fd, live)
            real_close(fd)
            live.remove(fd)

        try:
            with patch.object(os, "open", acquire), patch.object(os, "close", release):
                yield live
        finally:
            for fd in live:
                real_close(fd)
            self.assertEqual(len(live), expected)

    def exercise(
        self, parts: tuple[str, ...], route: str, stop: int | str | None = None
    ) -> list[str]:
        code = inspect.unwrap(folder).__code__
        visits: list[str] = []
        interrupt = KeyboardInterrupt()
        caller_error = RuntimeError("caller")

        def trace(frame: FrameType, event: str, value: object) -> object:
            if frame.f_code is not code:
                return None
            if event == "return" and value is not None:
                event = "yield"
            elif event == "call" and route == "throw" and "yield" in visits:
                event = "throw"
            visits.append(event)
            if stop == len(visits) or stop == event:
                raise interrupt
            return trace

        # CPython 3.11 bypasses finally if a tracer raises on yield-return or throw-resume.
        synthetic = stop in ("yield", "throw") and sys.version_info[:2] == (3, 11)
        with self.track(expected=int(synthetic)) as live:
            previous = sys.gettrace()
            try:
                sys.settrace(trace)
                with folder(str(self.root), *parts) as fd:
                    self.assertEqual(live, {fd})
                    self.assertTrue(
                        os.path.samestat(os.fstat(fd), self.root.joinpath(*parts).stat())
                    )
                    if stop == "body":
                        raise interrupt
                    if route == "throw":
                        raise caller_error
            except KeyboardInterrupt as error:
                self.assertIs(error, interrupt)
                self.assertIsNotNone(stop)
            except RuntimeError as error:
                self.assertIs(error, caller_error)
                self.assertIsNone(stop)
            except FileNotFoundError:
                self.assertEqual(route, "missing")
                self.assertIsNone(stop)
            else:
                self.assertEqual(route, "normal")
                self.assertIsNone(stop)
            finally:
                sys.settrace(previous)
        return visits

    def test_each_interruption(self) -> None:
        for route, parts in (
            ("normal", ()),
            ("normal", self.parts),
            ("throw", self.parts),
            ("missing", (*self.parts, "missing")),
        ):
            visits = self.exercise(parts, route)
            self.assertEqual(visits.count("yield"), int(route != "missing"))
            self.assertEqual(visits.count("throw"), int(route == "throw"))
            for index, event in enumerate(visits, 1):
                if event not in ("yield", "throw"):
                    with self.subTest(route=route, parts=parts, visit=index, event=event):
                        self.exercise(parts, route, index)

    def test_interrupted_caller(self) -> None:
        self.exercise(self.parts, "normal", "body")

    def test_synthetic_yield_return(self) -> None:
        for parts in ((), self.parts):
            with self.subTest(parts=parts):
                self.exercise(parts, "normal", "yield")

    def test_synthetic_throw_resume(self) -> None:
        self.exercise(self.parts, "throw", "throw")

    def test_symlink_refused(self) -> None:
        (self.root / "work" / "link").symlink_to("alice")
        with self.assertRaises(OSError) as caught:
            self.exercise(("work", "link", "drafts"), "normal")
        self.assertIn(caught.exception.errno, (errno.ELOOP, errno.ENOTDIR, errno.EMLINK))
