import unittest
from unittest.mock import patch

from axs import commons

from .support import Commons


class WaitArguments(unittest.TestCase):
    def test_explicit_zero_looks_once(self) -> None:
        self.check_wait("0", 0)

    def test_omitted_seconds_uses_thirty(self) -> None:
        self.check_wait(None, 30)

    def check_wait(self, text: str | None, seconds: int) -> None:
        c = Commons(self, "alice", "bob")
        rid = c.submit("alice", "bob")["id"]
        options = [] if text is None else ["--seconds", text]
        command = ["await", rid, "--until", "received"]
        with (
            patch.object(commons, "time") as clock,
            patch.object(commons, "_poll", return_value=({}, False)) as poll,
        ):
            clock.monotonic.return_value = 1000
            ending = c.as_("alice", *command, *options)
            self.assertEqual(ending.exit_status(), 1, ending.document())
            poll.assert_called_once()
            self.assertEqual(poll.call_args.args[1], 1000 + seconds)
