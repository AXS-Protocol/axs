"""Exercise the standing monitor with a simulated clock and journal."""

import asyncio
import importlib.util
import unittest
from unittest.mock import patch

from .support import REPOSITORY


class EndOfRunError(Exception):
    pass


class Monitor(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.calls = []
        self.cues = []
        self.calls_at_cue = []

    def simulate(self, duration, arrivals=(), *, waiting=0, new=1, command="check"):
        path = REPOSITORY / "integrations/claude-code/hooks/session.py"
        spec = importlib.util.spec_from_file_location("session", path)
        session = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(session)

        async def call(action, *args):
            self.calls.append((self.now, action, *args))
            if action == "whoami":
                return {"participant": "reader", "worklist": waiting}
            if action == "help":
                self.assertEqual(args, ("check",))
                if command == "worklist":
                    return {"ok": False, "usage": "invalid choice: 'check'"}
                return {"ok": True, "help": "usage: axs check"}
            if action == "watch":
                if not new and args[-1] == "300":
                    raise EndOfRunError
                return {"new": new}
            if action == "status":
                return {"journal": {"position": 1}}
            self.assertEqual((action, args[0]), ("read", "--since"))
            since = int(args[1])
            rows = [
                {"record": {"recipients": [recipient]}}
                for position, (at, recipient) in enumerate(arrivals, 2)
                if position > since and at <= self.now
            ]
            return {"items": rows[:1], "next": since + len(rows[:1]), "more": len(rows) > 1}

        async def sleep(seconds):
            self.now += seconds
            if self.now >= duration:
                raise EndOfRunError

        def cue(message, *, flush):
            self.assertTrue(flush)
            self.assertEqual(message, f'AXS: run "$AXS_COMMAND" {command}')
            self.cues.append(self.now)
            self.calls_at_cue.append(self.calls[-1])

        session.call = call
        session.print = cue
        with patch.object(session.asyncio, "sleep", sleep), self.assertRaises(EndOfRunError):
            asyncio.run(session.watch())

    def test_legacy_monitor_probes_once_and_never_presents(self):
        self.simulate(37, [(15, "reader")], waiting=1, command="worklist")
        self.assertEqual(self.cues, [0, 30])
        self.assertEqual([c for c in self.calls if c[1] == "help"], [(0, "help", "check")])

    def test_one_unpresented_record_for_an_hour(self):
        self.simulate(3600)
        self.assertEqual(self.cues, [0])
        self.assertEqual(self.calls[2], (0, "watch", "--seconds", "300"))
        polls = [at for at, action, *args in self.calls if action == "watch" and args[-1] == "0"]
        self.assertEqual(polls[:5], [2, 6, 14, 30, 46])
        self.assertEqual(len(self.calls), 458)

    def test_later_arrival_is_cued_within_cap_and_resets_delay(self):
        self.simulate(37, [(15, "reader")])
        self.assertEqual(self.cues, [0, 30])
        self.assertIn((32, "read", "--since", "2"), self.calls)
        self.assertIn((36, "read", "--since", "2"), self.calls)

    def test_other_recipient_does_not_cue_or_delay_next_page(self):
        self.simulate(31, [(15, "other"), (16, "reader")])
        self.assertEqual(self.cues, [0, 30])
        self.assertEqual(
            self.calls[-2:], [(30, "read", "--since", "1"), (30, "read", "--since", "2")]
        )

    def test_unrelated_record_alone_never_cues(self):
        self.simulate(47, [(15, "other")])
        self.assertEqual(self.cues, [0])
        self.assertIn((46, "read", "--since", "2"), self.calls)

    def test_cue_on_first_matching_page_before_draining_the_rest(self):
        self.simulate(33, [(15, "reader"), (16, "other")])
        self.assertEqual(self.calls_at_cue[-1], (30, "read", "--since", "1"))
        self.assertIn((30, "read", "--since", "2"), self.calls)
        self.assertIn((32, "read", "--since", "3"), self.calls)

    def test_start_with_presented_work_cues_once_before_idle_watch(self):
        self.simulate(60, waiting=2, new=0)
        self.assertEqual(self.cues, [0])
        self.assertEqual(self.calls[-1][1:], ("watch", "--seconds", "300"))

    def test_start_with_unpresented_work_does_not_cue_twice(self):
        self.simulate(60, waiting=1)
        self.assertEqual(self.cues, [0])
        self.assertIn((2, "read", "--since", "1"), self.calls)

    def test_empty_start_is_silent(self):
        self.simulate(60, new=0)
        self.assertEqual(self.cues, [])
