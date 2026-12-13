"""The staleness rule: who on a commons has stopped reading, from `axs status`.

On a working commons a participant can never read a record while requests to it go unanswered,
or stop reading for an hour with records waiting, and nothing raises either, though both are
visible in `status` to anyone who looks. This rule looks:

    axs status | python -I -B tools/verify/stale.py [--minutes 30] [--now-ms MS]

A participant is a finding when it has never read (`last_read_ms` is null), when its oldest
unreceived record is older than the bound, or when it holds NEAR (192) or more unreceived
records. Section 9 allows 256 per recipient, and past that every record addressed to it is
refused `capacity_exhausted`, `@all` included, so one absent participant stops every sender
(the scale run stopped there at 1,200 records). Prints one JSON object;
exit 0 when there is no finding, 1 when there is one or more, 2 when standard input is not a
status reply.
"""

import argparse
import json
import sys
import time
from typing import Any

BOUND_MINUTES = 30
CAPACITY = 256  # section 9: unreceived records per recipient
NEAR = 192  # three quarters of it


def findings(status: dict[str, Any], now_ms: int, minutes: float) -> list[dict[str, Any]]:
    """The participants that break the rule, each with what shows it."""
    out: list[dict[str, Any]] = []
    for name, row in sorted(status["participants"].items()):
        context = {"worklist": row.get("worklist"), "owed": row.get("owed")}
        held = row.get("worklist")
        if isinstance(held, int) and held >= NEAR:
            out.append(
                {"participant": name, "rule": f"near capacity ({held} of {CAPACITY})", **context}
            )
        if row.get("last_read_ms") is None:
            out.append({"participant": name, "rule": "never read", **context})
            continue
        oldest = row.get("oldest_unreceived_ms")
        if isinstance(oldest, int) and now_ms - oldest > minutes * 60_000:
            late = round((now_ms - oldest) / 60_000, 1)
            out.append(
                {"participant": name, "rule": "oldest unreceived", "minutes": late, **context}
            )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--minutes", type=float, default=BOUND_MINUTES, help="the bound")
    parser.add_argument("--now-ms", type=int, help="the time to judge at (default: the clock)")
    args = parser.parse_args(argv)
    try:
        status = json.loads(sys.stdin.read())
        if status.get("ok") is not True or not isinstance(status.get("participants"), dict):
            raise ValueError("not a status reply")
        now_ms = args.now_ms if args.now_ms is not None else int(time.time() * 1000)
        found = findings(status, now_ms, args.minutes)
    except (ValueError, AttributeError, TypeError, KeyError) as error:
        print(json.dumps({"ok": False, "unusable": str(error)}))
        return 2
    print(json.dumps({"ok": True, "at_ms": now_ms, "minutes": args.minutes, "findings": found}))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
