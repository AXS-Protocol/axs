"""Turn one `axs audit` reply into one line, and keep a log to compare the next audit with."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def previous(text: str) -> dict[str, Any] | None:
    """The last passing audit in the log's text, or None."""
    passes = [json.loads(line) for line in text.splitlines() if line.strip()]
    passes = [entry for entry in passes if entry.get("audit") == "pass"]
    return passes[-1] if passes else None


def verdict(reply: dict[str, Any] | None, status: int, last: dict[str, Any] | None) -> str | None:
    """Why this audit is not a pass that continues the last one, or None."""
    if reply is None:
        return f"unreadable reply (exit {status})"
    if reply.get("audit") != "pass" or status != 0:
        failure = reply.get("failure") or reply.get("refusal") or {}
        where = f" at position {failure['position']}" if "position" in failure else ""
        return (
            f"{failure.get('code', 'no audit')}{where} (exit {status}): {failure.get('detail', '')}"
        )
    return None if last is None else against(reply, last)


def against(reply: dict[str, Any], last: dict[str, Any]) -> str | None:
    """Why a passing audit contradicts the last passing one, or None."""
    if reply["position"] < last["position"]:
        return f"position {reply['position']} is below {last['position']} seen at {last['at']}"
    if reply["position"] == last["position"] and reply["hash"] != last["hash"]:
        return f"hash at position {reply['position']} differs from the one seen at {last['at']}"
    if reply["position"] > last["position"] and reply["hash"] == last["hash"]:
        return f"position grew to {reply['position']} and the hash did not change"
    return None


def main(argv: list[str] | None = None) -> int:
    """Print one line; exit 0 on a pass that continues the log, 1 otherwise."""
    parser = argparse.ArgumentParser(prog="audit_line", description=__doc__)
    parser.add_argument("reply", type=Path)
    parser.add_argument("status", type=int)
    log = parser.add_mutually_exclusive_group(required=True)
    log.add_argument("--log", type=Path)
    log.add_argument("--log-fd", type=int)
    args = parser.parse_args(argv)
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        reply = json.loads(args.reply.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        reply = None
    reply = reply if isinstance(reply, dict) else None
    with (
        args.log.open("a+", encoding="utf-8")
        if args.log_fd is None
        else os.fdopen(args.log_fd, "a+", encoding="utf-8")
    ) as out:
        fcntl.flock(out, fcntl.LOCK_EX)
        out.seek(0)
        entry, problem = record(reply, args.status, previous(out.read()), at)
        out.write(json.dumps(entry) + "\n")
    return 0 if problem is None and reply is not None else 1


def record(
    reply: dict[str, Any] | None, status: int, last: dict[str, Any] | None, at: str
) -> tuple[dict[str, Any], str | None]:
    """Print the line for this audit and return the log entry and the problem, if any."""
    problem = verdict(reply, status, last)
    if problem is not None or reply is None:
        print(f"pilot audit {at}: FAILED {problem}")
        return {"at": at, "audit": "failed", "exit": status, "problem": problem}, problem
    grown = (
        "" if last is None else f", +{reply['events'] - last['events']} events since {last['at']}"
    )
    print(
        f"pilot audit {at}: pass at position {reply['position']} "
        f"(hash {str(reply['hash'])[:16]}), {reply['records']} records{grown}"
    )
    entry = {
        "at": at,
        "audit": "pass",
        **{k: reply[k] for k in ("position", "hash", "events", "records")},
    }
    return entry, None


if __name__ == "__main__":
    sys.exit(main())
