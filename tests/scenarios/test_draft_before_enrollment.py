"""Section 6.1 and I17: a submit without causes keeps a draft before checking enrollment."""

import signal
import sqlite3
import subprocess
import time
from contextlib import closing

from .harness import Reply, ScenarioCase, axs, base_env, canonical, new_id

DRAFT_TIMEOUT = 5
EXIT_TIMEOUT = 10


class DraftBeforeEnrollment(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.c = self.commons("a", "b")
        self.rid = new_id()
        self.path = self.c.draft_file("a", self.rid)
        self.assertEqual(self.c.drafts("a"), [])
        self.assertFalse(self.path.exists())
        self.before = self.c.head()

    def altered_enrollment(self):
        content = self.c.enrollment_content("a")
        key = content["key"]
        content["key"] = ("0" if key[0] != "0" else "1") + key[1:]
        path = self.c.plant_enrollment("altered.json", content)
        self.before_audit(lambda: path.unlink(missing_ok=True))
        return path

    def wait_for_draft(self, child):
        deadline = time.monotonic() + DRAFT_TIMEOUT
        while True:
            found = self.path.is_file()
            remaining = deadline - time.monotonic()
            self.assertGreater(remaining, 0, "draft not observed within the writer lock deadline")
            if found:
                break
            try:
                child.communicate(timeout=min(0.025, remaining))
            except subprocess.TimeoutExpired:
                continue
            self.fail(f"submit exited {child.returncode} while the writer lock was held")
        data = self.path.read_bytes()
        self.assertTrue(data)
        self.assertIsNone(child.poll(), "submit ended before the lock was released")
        return data

    def submit(self, enrollment, *, interrupt):
        argv = axs(
            "submit",
            "--to",
            "b",
            "--kind",
            "note",
            "--body",
            "kept before the check",
            "--id",
            self.rid,
            "--enrollment",
            enrollment,
        )
        with closing(sqlite3.connect(self.c.store, timeout=0, isolation_level=None)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            start = time.monotonic()
            with subprocess.Popen(
                argv,
                cwd=self.c.root,
                env=base_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as child:
                try:
                    data = self.wait_for_draft(child)
                    self.assertTrue(writer.in_transaction)
                    if interrupt:
                        child.kill()
                    else:
                        writer.rollback()
                    out, err = child.communicate(timeout=EXIT_TIMEOUT)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=EXIT_TIMEOUT)
        reply = Reply(argv, child.returncode, out, err, time.monotonic() - start)
        if interrupt:
            self.assertEqual(reply.status, -signal.SIGKILL, reply.describe())
        else:
            reply.parse().check_ending()
        return reply, data

    def check_retained(self, data):
        self.assertEqual(self.c.head(), self.before)
        self.assertEqual([d["id"] for d in self.c.drafts("a")], [self.rid])
        self.assertEqual(self.path.read_bytes(), data)

    def check_removed(self):
        self.assertFalse(self.path.exists())
        self.assertEqual(self.c.drafts("a"), [])

    def check_admitted_once(self, reply, data):
        obj = self.ok(reply)
        self.check_admission(obj, "a")
        self.assertIs(obj["duplicate"], False)
        self.assertEqual(obj["record"]["id"], self.rid)
        self.assertEqual(obj["record"]["position"], self.before[0] + 1)
        self.assertEqual(self.c.head()[0], self.before[0] + 1)
        record = self.c.read_record("a", self.rid)["record"]
        self.assertEqual(record["body"], "kept before the check")
        self.assertEqual(canonical(record), data)
        self.check_removed()

    def test_releasing_the_writer_allows_admission(self):
        reply, data = self.submit(self.c.enrollment("a"), interrupt=False)
        self.check_admitted_once(reply, data)

    def test_releasing_the_writer_refuses_an_altered_key_and_removes_the_draft(self):
        reply, _ = self.submit(self.altered_enrollment(), interrupt=False)
        self.refusal(reply, "not_enrolled")
        self.assertEqual(self.c.head(), self.before)
        self.check_removed()

    def test_interruption_with_valid_enrollment_leaves_a_recoverable_draft(self):
        _, data = self.submit(self.c.enrollment("a"), interrupt=True)
        self.check_retained(data)
        self.check_admitted_once(self.c.sym("a", "resubmit", self.rid), data)

    def test_interruption_with_an_altered_key_requires_enrolled_resubmission(self):
        altered = self.altered_enrollment()
        _, data = self.submit(altered, interrupt=True)
        self.check_retained(data)
        self.refuse(self.c, "not_enrolled", "a", "resubmit", self.rid, enrollment=altered)
        self.check_retained(data)
        self.check_admitted_once(self.c.sym("a", "resubmit", self.rid), data)
