"""A counting reader for calls whose standard output goes straight to a reader's pipe.

A `read --body` piped straight into `head -c 100` can end at exit 0 with a call file that
holds no bytes, so nobody can say whether axs wrote the whole body.
This reader stands where `head` would: it reads standard input whole, or stops after N bytes,
or closes at once, and writes what it got to a record the recorder puts in the call file under
"reader", where the evidence judge compares it with the record's body.

    python -I -B tools/verify/reader.py RECORD.json [--stop-after N | --close-now]

The record is {"bytes": N, "sha256": HEX, "end": "eof" | "stopped", "limit": N | null}. "eof"
means the writer closed its end and every byte it wrote was read; "stopped" means the reader
closed its end first, after N bytes or at once. The record file is created, never replaced.
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

CHUNK = 65_536


def read(limit: int | None) -> dict[str, object]:
    """Read standard input up to LIMIT bytes (None: to its end) and close it."""
    digest = hashlib.sha256()
    count = 0
    end = "eof"
    try:
        while limit is None or count < limit:
            want = CHUNK if limit is None else min(CHUNK, limit - count)
            chunk = os.read(0, want)
            if not chunk:
                break
            digest.update(chunk)
            count += len(chunk)
        else:
            end = "stopped"
    finally:
        os.close(0)
    return {"bytes": count, "sha256": digest.hexdigest(), "end": end, "limit": limit}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("record", type=Path, help="the record file to create")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--stop-after", type=int, metavar="N", help="close after N bytes")
    how.add_argument("--close-now", action="store_true", help="close before reading")
    args = parser.parse_args(argv)
    if args.stop_after is not None and args.stop_after < 0:
        parser.error("--stop-after takes 0 or more")
    limit = 0 if args.close_now else args.stop_after
    result = read(limit)
    with args.record.open("x", encoding="utf-8") as out:
        out.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
