"""Section 6.1 and R23. A kept draft can be settled without replacing it."""

import os

from .harness import ScenarioCase, new_id


class KeptDrafts(ScenarioCase):
    def keep(self, c, to="b", fault="die_before_commit", **kw):
        rid = new_id()
        self.killed(c.submit("a", to, body="first", id=rid, fault=fault, raw=True, **kw))
        return rid

    def test_identical_submit_during_store_outage_names_the_kept_draft(self):
        c = self.commons("a", "b")
        rid = self.keep(c)
        path = c.draft_file("a", rid)
        before = path.read_bytes(), c.head()
        away = c.store.rename(self.root / "unavailable")
        try:
            reply = c.submit("a", "b", body="first", id=rid)
            failure = self.failure(reply, "commons_unavailable")
            self.assertEqual(failure.get("next"), f"axs resubmit {rid}")
        finally:
            away.rename(c.store)
        altered = c.enrollment_content("a")
        altered["key"] = c.enrollment_content("b")["key"]
        bad = c.plant_enrollment("altered.json", altered)
        self.refuse_submit(c, "not_enrolled", "a", "b", body="first", id=rid, enrollment=bad)
        self.assertEqual((path.read_bytes(), c.head()), before)
        self.assertFalse(self.ok(c.sym("a", "resubmit", rid))["duplicate"])
        self.assertEqual(c.head()[0], before[1][0] + 1)

    def conflict(self, c, rid, to="b", body="second", **kw):
        path = c.draft_file("a", rid)
        before = path.stat().st_ino, path.read_bytes()
        reply = self.refuse_submit(c, "id_conflict", "a", to, id=rid, body=body, **kw)
        hint = reply.obj["refusal"]["next"]
        self.assertIn(f"axs resubmit {rid}", hint)
        self.assertIn(f"axs discard {rid}", hint)
        self.assertEqual((path.stat().st_ino, path.read_bytes()), before)

    def test_discard_before_commit_is_private_and_frees_the_id(self):
        c = self.commons("a", "b")
        rid = self.keep(c)
        before = c.head()
        self.refuse(c, "unknown_draft", "b", "discard", rid)
        for bad in (rid.upper(), "../" + rid):
            self.refuse(c, "unknown_draft", "a", "discard", bad)
        self.assertEqual(
            self.ok(c.sym("a", "discard", rid)), {"ok": True, "discarded": rid, "admitted": False}
        )
        self.assertEqual(c.head(), before)
        self.refuse(c, "unknown_draft", "a", "discard", rid)
        self.assertFalse(self.ok(c.submit("a", "b", id=rid, body="second"))["duplicate"])

    def test_discard_after_commit_does_not_withdraw(self):
        c = self.commons("a", "b")
        rid = self.keep(c, fault="die_after_commit")
        before = c.head()
        self.assertIs(self.ok(c.sym("a", "discard", rid))["admitted"], True)
        self.assertEqual(c.head(), before)
        self.assertEqual(c.receipt("b", rid)["record"]["id"], rid)
        self.assertFalse(c.draft_file("a", rid).exists())

    def test_failed_repeat_points_at_receipt_only_with_explicit_id(self):
        if os.geteuid() == 0:
            self.skipTest("root can write a read-only folder")
        c = self.commons("a", "b")
        rid = new_id()
        self.ok(c.submit("a", "b", id=rid, body="first"))
        before = c.head()
        drafts = c.draft_file("a", rid).parent
        drafts.chmod(0o500)
        try:
            for supplied in (rid, new_id()):
                failure = self.failure(c.submit("a", "b", id=supplied, body="first"), "draft_error")
                self.assertEqual(failure["next"], f"axs receipt {supplied}")
            fresh = self.failure(c.submit("a", "b", body="first"), "draft_error")
            self.assertNotIn("next", fresh)
        finally:
            drafts.chmod(0o700)
        self.assertEqual(c.receipt("a", rid)["record"]["id"], rid)
        self.assertEqual(c.drafts("a"), [])
        self.assertEqual(c.head(), before)

    def test_discard_unreadable_files_in_id_order(self):
        if os.geteuid() == 0:
            self.skipTest("root can read files with mode zero")
        c = self.commons("a", "b")
        ids = sorted([self.keep(c), self.keep(c)])
        for rid in ids:
            c.draft_file("a", rid).chmod(0)
        before = c.head()
        failure = self.failure(c.sym("a", "drafts"), "draft_error")
        self.assertEqual(failure["next"], f"axs discard {ids[0]}")
        for rid in ids:
            self.assertIn(rid, failure["detail"])
            error = self.failure(c.sym("a", "resubmit", rid), "draft_error")
            self.assertEqual(error["next"], f"axs discard {rid}")
            self.assertIs(self.ok(c.sym("a", "discard", rid))["admitted"], False)
        self.assertEqual(c.drafts("a"), [])
        self.assertEqual(c.head(), before)

    def test_conflict_then_identical_submit_preserves_the_first_draft(self):
        c = self.commons("a", "b")
        rid = self.keep(c)
        self.conflict(c, rid)
        path = c.draft_file("a", rid)
        with path.open("rb") as kept:
            self.killed(
                c.submit("a", "b", body="first", id=rid, fault="die_before_commit", raw=True)
            )
            self.assertEqual(path.stat().st_ino, os.fstat(kept.fileno()).st_ino)
        self.assertFalse(self.ok(c.submit("a", "b", body="first", id=rid))["duplicate"])
        self.assertFalse(path.exists())
        refusal = self.refuse_submit(c, "id_conflict", "a", "b", id=rid, body="second")
        self.assertNotIn("next", refusal.obj["refusal"])

    def test_expansion_changes_but_resubmit_keeps_the_original_recipients(self):
        c = self.commons("a", "b")
        rid = self.keep(c, "@all")
        c.enroll("later")
        self.conflict(c, rid, "@all", "first")
        self.assertEqual(self.ok(c.sym("a", "resubmit", rid))["recipients"], ["b"])

    def test_kept_draft_precedes_duplicate_and_unknown_cause(self):
        c = self.commons("a", "b")
        cause = self.admit(c, "b", "a")
        rid = self.keep(c, fault="die_after_commit", causes=[cause["label"]])
        self.conflict(c, rid, body="first", causes=[new_id()])
        self.conflict(c, rid, causes=[cause["id"]])
        reply = self.ok(c.submit("a", "b", body="first", causes=[cause["id"]], id=rid))
        self.assertTrue(reply["duplicate"])
        self.assertFalse(c.draft_file("a", rid).exists())
