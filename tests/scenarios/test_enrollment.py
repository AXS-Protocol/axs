"""Enrollment (section 3.4, Appendix A): flag, environment, wrapper, and not_enrolled."""

from __future__ import annotations

import os
import shutil

from .harness import ScenarioCase, new_id, run


class ThreeWays(ScenarioCase):
    def test_enrollment_by_flag_by_environment_and_by_wrapper(self):
        """Section 3.4: the enrollment comes from --enrollment, AXS_ENROLLMENT or bin/<name>."""
        c = self.commons("a", "b")
        for via in ("flag", "env", "wrapper"):
            with self.subTest(via=via):
                obj = self.ok(c.sym("a", "whoami", via=via))
                self.check_whoami(obj, c, "a", ["b"])

    def test_every_way_can_submit_and_receive(self):
        """Section 3.4: a session is handed one command and uses it for everything."""
        c = self.commons("a", "b")
        for via in ("flag", "env", "wrapper"):
            with self.subTest(via=via):
                obj = self.ok(c.submit("a", "b", body=f"sent by {via}", via=via))
                self.check_admission(obj, "a")
                self.ok(c.sym("b", "worklist", via=via))
                self.ok(c.sym("b", "receive", obj["record"]["id"], via=via))
                self.assertEqual(c.receipt("a", obj["record"]["id"])["state"], "received")

    def test_flag_takes_precedence_over_the_environment(self):
        """Appendix A: the enrollment comes from --enrollment, else from AXS_ENROLLMENT."""
        c = self.commons("a", "b")
        obj = self.ok(c.sym("a", "whoami", env={"AXS_ENROLLMENT": str(c.enrollment("b"))}))
        self.assertEqual(obj["participant"], "a")

    def test_wrapper_uses_its_own_enrollment(self):
        """Appendix A: the wrapper sets AXS_ENROLLMENT for its one participant."""
        c = self.commons("a", "b")
        obj = self.ok(
            c.sym("a", "whoami", via="wrapper", env={"AXS_ENROLLMENT": str(c.enrollment("b"))})
        )
        self.assertEqual(obj["participant"], "a")

    def test_wrapper_needs_nothing_from_the_callers_environment(self):
        """Appendix A: the wrapper works with no PYTHONPATH and no AXS_ENROLLMENT set."""
        c = self.commons("a", "b")
        reply = c.sym(
            "a", "whoami", via="wrapper", env={"PYTHONPATH": None, "AXS_ENROLLMENT": None}
        )
        self.assertEqual(self.ok(reply)["participant"], "a")

    def test_wrapper_runs_from_any_working_folder(self):
        """Section 3.4: the commons is found from the enrollment, not from the working folder."""
        c = self.commons("a", "b")
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        obj = self.ok(run([str(c.wrapper("a")), "whoami"], cwd=elsewhere, env={"PYTHONPATH": None}))
        self.assertEqual(obj["participant"], "a")
        self.check_path(obj["folders"]["outgoing"], c.work("a", "outgoing"))


class NotEnrolled(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.c = self.commons("a", "b")
        self.record = self.admit(self.c, "a", "b")
        self.present(self.c, "b")
        self.draft_id = new_id()
        before = self.c.head()
        self.killed(
            self.c.submit(
                "b",
                "a",
                body="kept draft",
                id=self.draft_id,
                fault="die_before_commit",
                raw=True,
            )
        )
        self.assertEqual(self.c.head(), before)
        self.assertTrue(self.c.draft_file("b", self.draft_id).is_file())
        self.assertEqual([draft["id"] for draft in self.c.drafts("b")], [self.draft_id])

    def plant(self, file_name, content):
        path = self.c.plant_enrollment(file_name, content)
        self.before_audit(lambda: path.unlink(missing_ok=True))
        return path

    def assert_refused_everywhere(self, path):
        """Each participant command with this enrollment is refused not_enrolled."""
        commands = (
            ("whoami",),
            ("worklist",),
            ("receive", self.record["id"]),
            ("receipt", self.record["id"]),
            ("submit", "--to", "a", "--kind", "note", "--body", "x"),
            ("resubmit", self.draft_id),
            ("discard", self.draft_id),
        )
        for args in commands:
            with self.subTest(command=args[0]):
                self.refuse(self.c, "not_enrolled", "b", *args, enrollment=path)
        self.refuse(self.c, "not_enrolled", "b", "whoami", enrollment=path, via="env")
        self.assertEqual(self.c.receipt("a", self.record["id"])["state"], "presented")

    def test_foreign_protocol_precedes_the_store_and_is_not_logged(self):
        """Sections 3.4 and 9: refuse before opening even an unavailable store."""
        foreign = self.c.enrollment_content("b")
        foreign["other"] = foreign.pop("axs")
        self.assert_refused_everywhere(self.plant("foreign.json", foreign))
        self.assertEqual(self.c.status()["refusals"]["last_24h"], {})
        outside = self.bare("foreign")
        (outside.dir / "enrollments").mkdir(parents=True)
        for value in (foreign, {"axs": 2}, {"axs": True}):
            with self.subTest(value=value.get("axs")):
                path = outside.plant_enrollment("b.json", value)
                self.refusal(outside.sym("b", "whoami", enrollment=path), "not_enrolled")

    def test_unproven_enrollment_precedes_the_store_and_is_not_logged(self):
        outside = self.bare("absent")
        (outside.dir / "enrollments").mkdir(parents=True)
        for value in (
            "{",
            "null",
            "false",
            "1",
            '"axs"',
            "[]",
            "{}",
            '{"axs":null}',
            '{"axs":1.0}',
            '{"axs":"1"}',
            '{"axs":1,"axs":1}',
            '{"axs":1,"key":null}',
        ):
            with self.subTest(value=value):
                path = outside.plant_enrollment("b.json", value)
                self.refusal(outside.sym("b", "whoami", enrollment=path), "not_enrolled")
            with self.subTest(value=value, store="present"):
                before = self.c.status()["refusals"]["last_24h"]
                path = self.plant("unproven.json", value)
                self.refuse(self.c, "not_enrolled", "b", "whoami", enrollment=path)
                self.assertEqual(self.c.status()["refusals"]["last_24h"], before)

    def test_enrollment_limit_applies_to_the_whole_file(self):
        data = self.c.enrollment("b").read_bytes()
        path = self.plant("padded.json", "")
        path.write_bytes(data.ljust(4096))
        self.assertEqual(self.ok(self.c.sym("b", "whoami", enrollment=path))["participant"], "b")
        for tail in (b" ", b" x"):
            with self.subTest(tail=tail):
                path.write_bytes(data.ljust(4096) + tail)
                self.refuse(self.c, "not_enrolled", "b", "whoami", enrollment=path)
                self.assertEqual(self.c.status()["refusals"]["last_24h"], {})

    def test_altered_key_is_refused(self):
        """Section 3.4: an enrollment whose key does not match the store is refused not_enrolled."""
        content = self.c.enrollment_content("b")
        content["key"] = content["key"][:-1] + ("0" if content["key"][-1] != "0" else "1")
        self.assert_refused_everywhere(self.plant("b-altered.json", content))

    def test_unverified_key_precedes_marker_and_cannot_charge_the_claimed_name(self):
        claim = self.c.enrollment_content("b")
        claim["key"] = self.c.enrollment_content("a")["key"]
        path = self.plant("b-wrong-key.json", claim)
        for marker in ("bad marker", "valid"):
            self.refuse(
                self.c,
                "not_enrolled",
                "b",
                "submit",
                "--to",
                "a",
                "--kind",
                "note",
                "--body",
                "hello",
                enrollment=path,
                env={"AXS_SESSION": marker},
            )
        status = self.c.status()
        self.assertEqual(status["refusals"]["last_24h"], {"not_enrolled": 2})
        self.assertEqual(status["participants"]["b"]["refusals"]["by_command"], {})

    def test_enrollment_of_another_commons_is_refused(self):
        """Section 3.4: an enrollment copied from another commons does not match this one's id."""
        other = self.commons("b", folder="other")
        path = self.c.dir / "enrollments" / "b-from-other.json"
        shutil.copy(other.enrollment("b"), path)
        self.before_audit(lambda: path.unlink(missing_ok=True))
        self.assertNotEqual(other.enrollment_content("b")["commons_id"], self.c.id)
        self.assert_refused_everywhere(path)

    def test_altered_commons_id_is_refused(self):
        """Section 3.4: the commons id must match."""
        content = self.c.enrollment_content("b")
        content["commons_id"] = "00000000-0000-4000-8000-000000000000"
        self.assert_refused_everywhere(self.plant("b-other-id.json", content))

    def test_another_participants_name_with_this_key_is_refused(self):
        """Section 3.4: the name must match the key; b's key does not make the holder a."""
        content = self.c.enrollment_content("b")
        content["name"] = "a"
        self.assert_refused_everywhere(self.plant("a-with-b-key.json", content))

    def test_unenrolled_name_is_refused(self):
        """Section 3.4: a name the commons never enrolled is not_enrolled."""
        content = self.c.enrollment_content("b")
        content["name"] = "ghost"
        self.assert_refused_everywhere(self.plant("ghost.json", content))

    def test_enrollment_file_that_is_not_json_is_refused(self):
        """Section 3.4: an enrollment file that is not of the form is refused not_enrolled."""
        self.assert_refused_everywhere(self.plant("broken.json", "{not json"))

    def test_enrollment_with_a_member_missing_is_refused(self):
        """Section 3.4: an enrollment without its key member is refused not_enrolled."""
        content = self.c.enrollment_content("b")
        del content["key"]
        self.assert_refused_everywhere(self.plant("keyless.json", content))
        self.assertGreater(self.c.status()["refusals"]["last_24h"]["not_enrolled"], 0)

    def test_enrollment_file_that_cannot_be_read_is_refused(self):
        """Section 3.4: an enrollment file that cannot be read is refused not_enrolled."""
        if os.geteuid() == 0:
            self.skipTest("file modes do not stop the superuser from reading")
        path = self.plant("unreadable.json", self.c.enrollment_content("b"))
        os.chmod(path, 0)
        self.before_audit(lambda: os.chmod(path, 0o600))
        self.assert_refused_everywhere(path)
        self.assertEqual(self.c.status()["refusals"]["last_24h"], {})

    def test_absent_enrollment_file_in_a_commons_is_refused(self):
        """Section 3.4: an enrollment file that cannot be read (absent) is refused not_enrolled."""
        self.assert_refused_everywhere(self.c.dir / "enrollments" / "absent.json")
        self.assertEqual(self.c.status()["refusals"]["last_24h"], {})
