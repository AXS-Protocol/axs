"""The staleness rule, on status replies shaped as a working commons'."""

import contextlib
import io
import json
import unittest
from typing import Any
from unittest import mock

from tools.verify.stale import findings, main

NOW = 1_797_099_000_000
MINUTE = 60_000


def row(last_read: int | None, oldest: int | None, worklist: int = 0) -> dict[str, Any]:
    return {
        "runtime": "codex",
        "signals": True,
        "worklist": worklist,
        "oldest_unreceived_ms": oldest,
        "owed": 0,
        "last_wrote_ms": None,
        "last_read_ms": last_read,
    }


def status(**participants: dict[str, Any]) -> dict[str, Any]:
    return {"ok": True, "participants": participants}


class StalenessRule(unittest.TestCase):
    def test_never_read_and_long_unreceived(self) -> None:
        """One participant never read; another had a record unreceived for 31 minutes."""
        got = findings(
            status(
                absent=row(None, NOW - 300 * MINUTE, worklist=21),
                behind=row(NOW - 32 * MINUTE, NOW - 31 * MINUTE, worklist=4),
                current=row(NOW - MINUTE, NOW - 29 * MINUTE, worklist=2),
                reader=row(NOW, None),
            ),
            NOW,
            30,
        )
        self.assertEqual(
            [(f["participant"], f["rule"]) for f in got],
            [("absent", "never read"), ("behind", "oldest unreceived")],
        )
        self.assertEqual(got[1]["minutes"], 31.0)
        self.assertEqual(got[0]["worklist"], 21)

    def test_the_bound_is_strict(self) -> None:
        at_bound = status(behind=row(NOW, NOW - 30 * MINUTE))
        self.assertEqual(findings(at_bound, NOW, 30), [])
        self.assertEqual(len(findings(at_bound, NOW, 29.9)), 1)

    def test_near_capacity_is_a_finding_of_its_own(self) -> None:
        """Section 9's 256 unreceived records per recipient; at 192 the rule says so, even for a
        participant that reads and is not late."""
        got = findings(status(owner=row(NOW, NOW - MINUTE, worklist=192)), NOW, 30)
        self.assertEqual([f["rule"] for f in got], ["near capacity (192 of 256)"])
        self.assertEqual(findings(status(owner=row(NOW, NOW - MINUTE, worklist=191)), NOW, 30), [])
        both = findings(status(absent=row(None, None, worklist=250)), NOW, 30)
        self.assertEqual([f["rule"] for f in both], ["near capacity (250 of 256)", "never read"])

    def run_main(self, text: str, *argv: str) -> tuple[int, dict[str, Any]]:
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(text)), contextlib.redirect_stdout(out):
            code = main(list(argv))
        result: dict[str, Any] = json.loads(out.getvalue())
        return code, result

    def test_exit_status_names_the_outcome(self) -> None:
        quiet = json.dumps(status(current=row(NOW, None)))
        stale = json.dumps(status(current=row(None, None)))
        self.assertEqual(self.run_main(quiet, "--now-ms", str(NOW))[0], 0)
        code, result = self.run_main(stale, "--now-ms", str(NOW))
        self.assertEqual((code, result["findings"][0]["rule"]), (1, "never read"))
        for bad in ("", "[]", '{"ok": false}', '{"ok": true, "participants": []}'):
            with self.subTest(bad=bad):
                self.assertEqual(self.run_main(bad)[0], 2)


if __name__ == "__main__":
    unittest.main()
