"""Concurrency (section 3.2: one store, one transaction per command, lock before read)."""

from __future__ import annotations

import threading
import time

from .harness import Later, ScenarioCase, expect_ok, parallel

WRITERS = 8
PER_WRITER = 25


class Concurrency(ScenarioCase):
    def test_eight_processes_submitting_at_once_lose_and_duplicate_nothing(self):
        """Sections 3.2, 9: 8 x 25 concurrent submissions: 200 admissions, gapless labels."""
        writers = [f"w{n}" for n in range(1, WRITERS + 1)]
        c = self.commons("r1", "r2", *writers)
        start = c.head()[0]

        def write(author):
            records = []
            for n in range(PER_WRITER):
                obj = expect_ok(c.submit(author, ["r1", "r2"], "note", f"{author} message {n}"))
                records.append(obj["record"])
            return records

        results = dict(zip(writers, parallel(write, writers, WRITERS), strict=True))
        everything = [r for records in results.values() for r in records]
        self.assertEqual(len(everything), WRITERS * PER_WRITER)
        self.assertEqual(len({r["id"] for r in everything}), WRITERS * PER_WRITER)
        positions = [r["position"] for r in everything]
        self.assertEqual(len(set(positions)), len(positions), "positions are unique")
        self.assertEqual(
            sorted(positions),
            list(range(start + 1, start + 1 + WRITERS * PER_WRITER)),
            "only admissions were journalled, one event each",
        )
        for author, records in results.items():
            with self.subTest(author=author):
                self.assertEqual(
                    [r["label"] for r in records],
                    [f"{author}-{n}" for n in range(1, PER_WRITER + 1)],
                    "gapless labels",
                )
                own = [r["position"] for r in records]
                self.assertEqual(
                    own, sorted(own), "one author's records in the order it submitted them"
                )
        status = c.status()
        self.assertEqual(status["records"], WRITERS * PER_WRITER)
        self.assertEqual(status["journal"]["position"], start + WRITERS * PER_WRITER)
        self.assertEqual(c.whoami("r1")["worklist"], WRITERS * PER_WRITER)
        self.assertEqual(c.whoami("r2")["worklist"], WRITERS * PER_WRITER)
        bodies = {i["record"]["body"] for i in c.read_since("r1", 0, every=True, limit=64)["items"]}
        self.assertEqual(len(bodies), 64)

    def test_two_recipients_read_and_receive_while_a_third_submits(self):
        """Sections 5, 6.1: two recipients read and receive during submissions, missing nothing."""
        c = self.commons("s", "r1", "r2")
        total = 60
        done = threading.Event()

        def submit_all():
            try:
                return [
                    expect_ok(c.submit("s", ["r1", "r2"], "note", f"item {n}"))["record"]["id"]
                    for n in range(total)
                ]
            finally:
                done.set()

        def drain(name):
            received = []
            for _ in range(total * 10):
                obj = expect_ok(c.sym(name, "worklist", "--limit", 8))
                ids = [item["record"]["id"] for item in obj["items"]]
                if ids:
                    reply = expect_ok(c.sym(name, "receive", *ids))
                    for entry in reply["received"]:
                        if entry["duplicate"]:
                            raise AssertionError(f"{name} received {entry['id']} twice")
                        received.append(entry["id"])
                elif done.is_set():
                    obj = expect_ok(c.sym(name, "worklist", "--limit", 8))
                    if not obj["items"]:
                        return received
                else:
                    time.sleep(0.2)
            raise AssertionError(f"{name} did not finish draining its worklist")

        writer = Later(0, submit_all)
        readers = [Later(0.2, lambda name=name: drain(name)) for name in ("r1", "r2")]
        submitted = writer.result()
        got = [reader.result() for reader in readers]
        for name, received in zip(("r1", "r2"), got, strict=True):
            with self.subTest(recipient=name):
                self.assertEqual(
                    sorted(received), sorted(submitted), "every record received exactly once"
                )
                self.assertEqual(c.whoami(name)["worklist"], 0)
        for rid in submitted[:: max(1, total // 6)]:
            self.assertEqual(c.receipt("s", rid)["state"], "received")
