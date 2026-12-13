"""Concurrency: 8 processes each submit 25 records at once; correctness comes from SQLite."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from collections import defaultdict

from .support import Commons, environment

PROCESSES = 8
RECORDS_EACH = 25
AUTHORS = ("ann", "ben", "cal", "dee")

# Each worker submits its records in this process; a failure is followed by resubmit (G4).
WORKER = """
import json, sys
from axs import cli
enrollment, to, tag, count = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
ids = []
for number in range(count):
    body = f"{tag} {number}"
    argv = ["submit", "--to", to, "--kind", "note", "--body", body, "--enrollment", enrollment]
    ended = cli.run(argv)
    tries = 0
    while ended.exit_status() in (3, 4):
        tries += 1
        assert tries < 20, ended.document()
        draft = ended.document()["failure"]["next"].split()[-1]
        ended = cli.run(["resubmit", draft, "--enrollment", enrollment])
    assert ended.exit_status() == 0, ended.document()
    ids.append(ended.document()["record"]["id"])
print(json.dumps(ids))
"""


class Concurrent(unittest.TestCase):
    """All admitted once, labels gapless per author, the audit passes."""

    def test_eight_processes_submit_at_once(self) -> None:
        c = Commons(self, *AUTHORS, "sink")
        workers = []
        for index in range(PROCESSES):
            author = AUTHORS[index % len(AUTHORS)]
            argv = [
                sys.executable,
                "-c",
                WORKER,
                c.enrollment(author),
                "sink",
                f"w{index}",
                str(RECORDS_EACH),
            ]
            workers.append(
                (
                    author,
                    subprocess.Popen(
                        argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=environment()
                    ),
                )
            )
        submitted: dict[str, list[str]] = defaultdict(list)
        for author, worker in workers:
            out, err = worker.communicate(timeout=600)
            self.assertEqual(worker.returncode, 0, err.decode())
            submitted[author].extend(json.loads(out))
        total = PROCESSES * RECORDS_EACH
        self.assertEqual(sum(len(ids) for ids in submitted.values()), total)
        rows = c.query("SELECT id, author, seq, label FROM records")
        self.assertEqual(len(rows), total)
        self.assertEqual(len({row[0] for row in rows}), total)
        for author in AUTHORS:
            seqs = sorted(row[2] for row in rows if row[1] == author)
            self.assertEqual(seqs, list(range(1, len(seqs) + 1)), author)
            self.assertEqual({row[0] for row in rows if row[1] == author}, set(submitted[author]))
        bodies = [json.loads(data)["body"] for (data,) in c.query("SELECT bytes FROM records")]
        self.assertEqual(len(set(bodies)), total)
        self.assertEqual(len(c.events("record.admitted")), total)
        for author in AUTHORS:
            self.assertEqual(c.drafts(author), [])
        ended = c.audit()
        self.assertEqual(ended.exit_status(), 0, ended.document())


if __name__ == "__main__":
    unittest.main()
