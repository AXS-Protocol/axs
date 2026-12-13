"""G3 durable before success, G4 safe resubmission: killed submissions, drafts, resubmit."""

from __future__ import annotations

import os
import sqlite3
import stat
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from .harness import ScenarioCase, canonical, new_id, sha256_hex, slow

# Section 3.2: a command waits up to 10 seconds for a lock, then fails storage_busy.
LOCK_WAIT = 10
LOCKED_STORE_TIMEOUT = 60


class DurableBeforeSuccess(ScenarioCase):
    def test_kill_before_commit_admits_nothing(self):
        """G3: a submit killed before its commit leaves no record, no event, no label used."""
        c = self.commons("a", "b")
        before = c.head()
        rid = new_id()
        self.killed(
            c.submit(
                "a", "b", body="lost before commit", id=rid, fault="die_before_commit", raw=True
            )
        )
        self.assertEqual(c.head(), before, "G3: nothing was committed")
        self.refuse(c, "unknown_record", "a", "receipt", rid)
        self.assertEqual(c.status()["records"], 0)
        self.assertEqual(c.worklist("b")["items"], [])
        self.assertEqual(
            self.admit(c, "a", "b")["label"], "a-1", "the killed attempt used no label"
        )

    def test_kill_after_commit_leaves_the_record_admitted_with_its_one_event(self):
        """G3: a submit killed after its commit has admitted the record with one event."""
        c = self.commons("a", "b")
        before = c.head()
        rid = new_id()
        self.killed(
            c.submit("a", "b", body="kept after commit", id=rid, fault="die_after_commit", raw=True)
        )
        after = c.head()
        self.assertEqual(
            after[0], before[0] + 1, "G3: the record and its event were committed together"
        )
        receipt = c.receipt("a", rid)
        self.check_receipt(receipt)
        self.assertEqual(receipt["record"]["label"], "a-1")
        self.assertEqual(receipt["state"], "admitted")
        self.assertEqual(receipt["admitted"]["position"], after[0])
        items = self.check_worklist(c.worklist("b"), "b")
        self.assertEqual([i["record"]["id"] for i in items], [rid])
        self.assertEqual(items[0]["record"]["body"], "kept after commit")
        self.assertEqual(c.status()["records"], 1)

    def test_reported_admission_is_found_by_a_fresh_process_at_its_position(self):
        """G3: after a reported admission, the record and the head are where the reply says."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b", body="durable")
        self.assertEqual(c.head()[0], record["position"])
        receipt = c.receipt("b", record["id"])
        self.check_receipt(receipt)
        self.assertEqual(
            receipt["admitted"], {"position": record["position"], "at_ms": record["admitted_at_ms"]}
        )
        self.assertEqual(receipt["record"]["fingerprint"], record["fingerprint"])


class SafeResubmission(ScenarioCase):
    def submit_without_removal(self, c, recipient, rid):
        """Wait for the private staging link to go before blocking final removal."""
        if os.geteuid() == 0:
            self.skipTest("folder modes do not stop the superuser from removing a draft")
        path = c.draft_file("a", rid)
        self.assertFalse(path.exists())
        mode = stat.S_IMODE(path.parent.stat().st_mode)
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                with closing(sqlite3.connect(c.store, timeout=0, isolation_level=None)) as lock:
                    lock.execute("BEGIN IMMEDIATE")
                    pending = pool.submit(
                        c.submit, "a", recipient, id=rid, timeout=LOCKED_STORE_TIMEOUT
                    )
                    deadline = time.monotonic() + LOCK_WAIT / 2
                    while not path.is_file() or path.stat().st_nlink != 1:
                        self.assertFalse(pending.done(), "submit ended before keeping its draft")
                        self.assertLess(time.monotonic(), deadline, "draft did not appear in time")
                        time.sleep(0.01)
                    data = path.read_bytes()
                    path.parent.chmod(0o500)
                    self.assertFalse(os.access(path.parent, os.W_OK))
                reply = pending.result(timeout=LOCKED_STORE_TIMEOUT)
        finally:
            path.parent.chmod(mode)
        self.assertTrue(reply.err.strip(), "missing removal diagnostic" + reply.describe())
        self.assertNotIn(reply.err.strip(), reply.out)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual([d["id"] for d in c.drafts("a")], [rid])
        return reply, data

    def test_admission_survives_a_draft_that_cannot_be_removed(self):
        """G4: the listed draft returns the original admission once removal is possible."""
        c = self.commons("a", "b")
        rid = new_id()
        before = c.head()
        reply, data = self.submit_without_removal(c, "b", rid)
        admitted = self.ok(reply)
        self.check_admission(admitted, "a")
        self.assertIs(admitted["duplicate"], False)
        record = admitted["record"]
        self.assertEqual((record["id"], record["fingerprint"]), (rid, sha256_hex(data)))
        head = c.head()
        self.assertEqual(head[0], before[0] + 1)
        self.assertEqual(record["position"], head[0])
        again = self.ok(c.sym("a", "resubmit", rid))
        self.assertIs(again["duplicate"], True)
        self.assertEqual(again, {**admitted, "duplicate": True})
        self.assertEqual(c.head(), head)
        self.assertFalse(c.draft_file("a", rid).exists())
        self.assertEqual(c.drafts("a"), [])

    def test_refusal_survives_a_draft_that_cannot_be_removed(self):
        """G8: a refused draft stays listed without advancing the journal."""
        c = self.commons("a", "b")
        rid = new_id()
        before = c.head()
        reply, _ = self.submit_without_removal(c, "nobody", rid)
        self.refusal(reply, "unknown_recipient")
        self.assertEqual(c.head(), before)
        self.refuse(c, "unknown_recipient", "a", "resubmit", rid)
        self.assertFalse(c.draft_file("a", rid).exists())
        self.assertEqual(c.drafts("a"), [])

    def test_draft_survives_a_kill_before_commit_and_resubmit_admits_it_once(self):
        """G4: after die_before_commit the draft is listed and resubmit admits it, as drafted."""
        c = self.commons("a", "b")
        rid = new_id()
        self.killed(
            c.submit(
                "a", "b", "request", body="kept draft", id=rid, fault="die_before_commit", raw=True
            )
        )
        self.assertTrue(
            c.draft_file("a", rid).is_file(), "section 3.2: work/<name>/drafts/<record-id>.json"
        )
        drafted = c.draft_file("a", rid).read_bytes()
        drafts = self.check_drafts(self.ok(c.sym("a", "drafts")))
        self.assertEqual(
            [(d["id"], d["kind"], d["recipients"], d["bytes"]) for d in drafts],
            [(rid, "request", ["b"], len(drafted))],
            "section 6.1: bytes is the canonical size",
        )
        self.assertEqual(c.whoami("a")["drafts"], 1)
        obj = self.ok(c.sym("a", "resubmit", rid))
        self.check_admission(obj, "a")
        self.assertIs(obj["duplicate"], False)
        self.assertEqual((obj["record"]["id"], obj["record"]["label"]), (rid, "a-1"))
        self.assertEqual(
            obj["record"]["fingerprint"],
            sha256_hex(drafted),
            "section 4.2: the draft file holds exactly the canonical bytes",
        )
        read = c.read_record("b", rid)
        self.assertEqual(canonical(read["record"]), drafted)
        self.assertEqual(
            (read["record"]["body"], read["record"]["kind"], read["record"]["recipients"]),
            ("kept draft", "request", ["b"]),
        )
        self.assertEqual(
            c.drafts("a"), [], "Appendix A: a draft is removed once its admission is known"
        )
        self.assertEqual(c.whoami("a")["drafts"], 0)
        self.assertFalse(c.draft_file("a", rid).exists())

    def test_draft_survives_a_kill_after_commit_and_resubmit_returns_the_original_admission(self):
        """G4: after die_after_commit, resubmit is a duplicate with the original admission."""
        c = self.commons("a", "b")
        rid = new_id()
        self.killed(
            c.submit(
                "a", "b", body="committed then killed", id=rid, fault="die_after_commit", raw=True
            )
        )
        receipt = c.receipt("a", rid)
        # Section 6.1 drafts: the store is not consulted, so the draft stays listed.
        self.assertEqual([d["id"] for d in c.drafts("a")], [rid])
        self.assertEqual(
            sha256_hex(c.draft_file("a", rid).read_bytes()), receipt["record"]["fingerprint"]
        )
        self.assertEqual(c.whoami("a")["drafts"], 1)
        head = c.head()
        obj = self.ok(c.sym("a", "resubmit", rid))
        self.check_admission(obj, "a")
        self.assertIs(obj["duplicate"], True)
        self.assertEqual(obj["record"]["id"], rid)
        self.assertEqual(obj["record"]["label"], receipt["record"]["label"])
        self.assertEqual(obj["record"]["fingerprint"], receipt["record"]["fingerprint"])
        self.assertEqual(obj["record"]["position"], receipt["admitted"]["position"])
        self.assertEqual(obj["record"]["admitted_at_ms"], receipt["admitted"]["at_ms"])
        self.assertEqual(c.head(), head, "a duplicate admits nothing")
        self.assertEqual(c.drafts("a"), [])
        self.refuse(c, "unknown_draft", "a", "resubmit", rid)

    def test_any_number_of_failed_attempts_give_one_admission(self):
        """G4: kills before and after commit, then resubmit and submit: one record, one label."""
        c = self.commons("a", "b")
        rid = new_id()
        same = {"body": "tried many times", "id": rid}
        self.killed(c.submit("a", "b", fault="die_before_commit", raw=True, **same))
        for _ in range(2):
            self.killed(
                c.sym("a", "resubmit", rid, env={"AXS_FAULT": "die_before_commit"}, raw=True)
            )
            self.assertEqual(c.status()["records"], 0)
            self.assertEqual([d["id"] for d in c.drafts("a")], [rid])
        self.killed(c.sym("a", "resubmit", rid, env={"AXS_FAULT": "die_after_commit"}, raw=True))
        self.assertEqual(c.status()["records"], 1)
        first = self.ok(c.sym("a", "resubmit", rid))
        self.assertIs(first["duplicate"], True)
        again = self.ok(c.submit("a", "b", **same))
        self.assertIs(again["duplicate"], True)
        self.assertEqual(again["record"], first["record"])
        self.assertEqual(first["record"]["label"], "a-1")
        self.assertEqual(c.status()["records"], 1)
        self.assertEqual([i["record"]["id"] for i in c.worklist("b", 64)["items"]], [rid])
        self.assertEqual(self.admit(c, "a", "b")["label"], "a-2")

    def test_draft_made_without_an_id_is_found_through_drafts(self):
        """G4: a session that lost the id learns it from drafts and resubmits it."""
        c = self.commons("a", "b")
        self.killed(
            c.submit("a", "b", "question", body="which id?", fault="die_before_commit", raw=True)
        )
        drafts = c.drafts("a")
        self.assertEqual(len(drafts), 1)
        rid = drafts[0]["id"]
        obj = self.ok(c.sym("a", "resubmit", rid))
        self.assertEqual(obj["record"]["id"], rid)
        self.assertEqual(c.read_record("a", rid)["record"]["body"], "which id?")

    def test_identical_submit_after_a_kill_before_commit_admits_the_record(self):
        """G4, section 6.1: submitting the identical record again is as good as resubmit."""
        c = self.commons("a", "b")
        same = {"body": "submitted twice", "id": new_id()}
        self.killed(c.submit("a", "b", fault="die_before_commit", raw=True, **same))
        obj = self.ok(c.submit("a", "b", **same))
        self.check_admission(obj, "a")
        self.assertIs(obj["duplicate"], False)
        self.assertEqual(obj["record"]["label"], "a-1")
        self.assertEqual(c.drafts("a"), [])

    def test_resubmit_without_a_kept_draft_is_refused_unknown_draft(self):
        """G4, section 6.1 resubmit: an id with no kept draft is refused unknown_draft."""
        c = self.commons("a", "b")
        self.refuse(c, "unknown_draft", "a", "resubmit", new_id())

    def test_resubmit_after_a_reported_admission_is_refused_unknown_draft(self):
        """Appendix A: successful removal leaves no draft to resubmit."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        self.assertEqual(c.drafts("a"), [])
        self.refuse(c, "unknown_draft", "a", "resubmit", record["id"])

    def test_a_draft_is_kept_for_its_author_only(self):
        """Sections 3.2 and 6.1: another participant cannot resubmit a's kept draft."""
        c = self.commons("a", "b")
        rid = new_id()
        self.killed(c.submit("a", "b", id=rid, fault="die_before_commit", raw=True))
        self.refuse(c, "unknown_draft", "b", "resubmit", rid)
        self.assertEqual(c.drafts("b"), [])
        self.assertEqual([d["id"] for d in c.drafts("a")], [rid])

    def test_refused_submission_leaves_no_draft(self):
        """Section 6.1, Appendix A: ordinary cleanup removes the refused draft."""
        c = self.commons("a", "b")
        rid = new_id()
        self.refuse_submit(c, "unknown_recipient", "a", "nobody", id=rid)
        self.assertEqual(c.drafts("a"), [])
        self.assertEqual(c.whoami("a")["drafts"], 0)
        self.assertFalse(c.draft_file("a", rid).exists())

    def test_fault_variable_is_ignored_by_other_commands(self):
        """Test aid: AXS_FAULT is honoured only by submit and resubmit."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        fault = {"AXS_FAULT": "die_before_commit"}
        for args in (
            ("whoami",),
            ("drafts",),
            ("worklist",),
            ("pending",),
            ("receipt", record["id"]),
        ):
            self.ok(c.sym("b", *args, env=fault))
        self.ok(c.sym("b", "receive", record["id"], env=fault))
        self.assertEqual(c.receipt("a", record["id"])["state"], "received")
        self.ok(c.op("enroll", "late", "--runtime", "scenario", env=fault))

    @slow("holds the store's lock for the 10-second wait")
    def test_failure_while_the_store_is_locked_keeps_the_draft(self):
        """Section 3.2, G4: after 10 seconds on a locked store, storage_busy; the draft stays."""
        c = self.commons("a", "b")
        before = c.head()
        rid = new_id()
        conn = sqlite3.connect(str(c.store), timeout=0, isolation_level=None)
        try:
            conn.execute("BEGIN EXCLUSIVE")
            reply = c.submit(
                "a", "b", body="while the store is locked", id=rid, timeout=LOCKED_STORE_TIMEOUT
            )
        finally:
            try:
                conn.execute("ROLLBACK")
            finally:
                conn.close()
        failure = self.failure(reply, "storage_busy", status=3)
        self.assertEqual(failure["committed"], "no")
        self.assertGreaterEqual(reply.seconds, LOCK_WAIT, "the lock stayed held for the full wait")
        self.assertEqual(c.head(), before, "nothing was committed while the lock was held")
        self.assertEqual(
            [d["id"] for d in c.drafts("a")], [rid], "G4: the draft survives the failure"
        )
        obj = self.ok(c.sym("a", "resubmit", rid))
        self.check_admission(obj, "a")
        self.assertEqual(obj["record"]["label"], "a-1")
        self.assertEqual(c.status()["records"], 1)
