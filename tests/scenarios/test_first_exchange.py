"""Sections 6 and 10 and Appendix A, from a blank terminal to a received answer."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys

from .harness import REPO, ScenarioCase, axs, base_env, new_id, run


class FirstExchange(ScenarioCase):
    def call(self, *args, env=None):
        return run(axs(*args), cwd=self.root, env=env)

    def test_discover_without_a_commons(self):
        home = self.ok(self.call())
        for option in ("-h", "--help", "help"):
            self.assertEqual(home, self.ok(self.call(option)))
        self.assertIn("axs demo", str(home))
        self.assertIn("axs setup lead builder", str(home))
        self.assertEqual(self.ok(self.call("--version")), self.ok(self.call("version")))
        self.assertIn("question", str(self.ok(self.call("submit", "-h"))))
        self.assertIn("answered", str(self.ok(self.call("help", "await"))))
        for topic in ("agent", "history", "recover"):
            self.assertIn("help", self.ok(self.call("help", topic)))
        for topic in ("agent", "check"):
            guide = str(self.ok(self.call("help", topic)))
            self.assertIn("my_answer", guide)
            self.assertIn("in due", guide)
            self.assertIn("still owe", guide)
            self.assertIn("empty", guide)
        self.assertIn("at least two", str(self.ok(self.call("help", "setup"))))
        self.usage(self.call("help", "unknown"))
        self.assertIn("--commons", self.usage(self.call("status"))["usage"])
        self.assertIn("--since 0", self.usage(self.call("read", "--all"))["usage"])
        self.assertEqual(list(self.root.iterdir()), [])

    def plugin_start(self, c, client, status, choice):
        wrapper = self.root / "participant"
        trace = self.root / "calls"
        trace.write_text("")
        usage = json.dumps({"ok": False, "usage": f"invalid choice: '{choice}'"})
        wrapper.write_text(
            "#!/bin/sh\n"
            f'echo "$*" >> {shlex.quote(str(trace))}\n'
            'if [ "$1" = help ] && [ "$2" = check ]; then\n'
            f"    echo {shlex.quote(usage)}\n"
            f"    exit {status}\n"
            "fi\n"
            'if [ "$1" = check ]; then exit 64; fi\n'
            f'exec {shlex.quote(str(c.wrapper("builder")))} "$@"\n'
        )
        wrapper.chmod(0o700)
        script = REPO / "integrations" / client / "hooks/session.py"
        result = subprocess.run(
            [sys.executable, "-I", "-B", script],
            input='{"hook_event_name":"SessionStart"}',
            text=True,
            capture_output=True,
            check=True,
            timeout=15,
            cwd=self.root,
            env=base_env({"AXS_COMMAND": wrapper}),
        )
        return json.loads(result.stdout), trace.read_text().splitlines()

    def test_plugin_rejects_unrelated_probe_failures(self):
        c = self.commons("lead", "builder")
        for client in ("claude-code", "codex"):
            for status, choice in ((64, "worklist"), (2, "check")):
                with self.subTest(client=client, status=status, choice=choice):
                    reply, calls = self.plugin_start(c, client, status, choice)
                    self.assertIn("AXS unavailable", reply.get("systemMessage", ""))
                    self.assertNotIn("hookSpecificOutput", reply)
                    self.assertEqual(calls, ["whoami", "help check"])

    def test_plugin_with_a_participant_without_check(self):
        c = self.commons("lead", "builder")
        self.ok(c.sym("lead", "ask", "builder", "private body", via="wrapper"))
        for client in ("claude-code", "codex"):
            with self.subTest(client=client):
                reply, calls = self.plugin_start(c, client, 64, "check")
                self.assertEqual(calls, ["whoami", "help check", "worklist", "pending"])
                self.assertIn("hookSpecificOutput", reply)
                context = reply["hookSpecificOutput"]["additionalContext"]
                self.assertIn("lead-1", context)
                command = shlex.quote(str(self.root / "participant"))
                self.assertIn(
                    f"Run {command} worklist for items and {command} pending for", context
                )
                self.assertNotIn("$AXS_COMMAND", context)
                self.assertNotIn("private body", context)
                self.assertNotIn(" check for direct work", context)
                self.assertNotIn("help agent", context)
        self.ok(c.sym("builder", "receive", "lead-1", via="wrapper"))

    def test_demo_is_isolated_and_repeatable(self):
        c = self.commons("a", "b", folder=".axs")
        before = c.head()
        for _ in range(2):
            demo = self.ok(
                self.call("demo", env={"AXS_ENROLLMENT": c.enrollment("a"), "AXS_SESSION": "!"})
            )
            self.assertEqual(demo["answer"], "8443")
            self.assertEqual((demo["audit"], demo["records"], demo["events"]), ("pass", 2, 9))
        self.assertEqual(before, c.head())
        self.assertEqual(list(self.root.iterdir()), [c.dir])

    def test_default_setup_and_exchange_through_wrappers(self):
        c = self.bare(".axs")
        start = self.ok(self.call("setup", "lead", "builder"))
        c.initialised = True
        self.assertTrue(start["created"])
        for term in ("keys", "journal", "build", "archives", "sync"):
            self.assertIn(term, start["next"])
        self.assertEqual(start["commons"]["name"], "team")
        self.assertEqual((c.dir / ".gitignore").read_text().strip(), "*")
        for person in start["participants"]:
            name = person["name"]
            self.assertEqual(person["command"], str(c.wrapper(name)))
            self.assertIn("whoami", person["handoff"])
            self.assertIn("help agent", person["handoff"])
            self.assertIn(start["commons"]["id"], person["handoff"])
            self.assertNotIn(c.enrollment_content(name)["key"], str(start))
            self.assertEqual(
                self.ok(c.sym(name, "whoami", via="wrapper"))["commons"], start["commons"]
            )

        def use(name, *args):
            return self.ok(c.sym(name, *args, via="wrapper"))

        question = use("lead", "ask", "builder", "Port?")["record"]
        self.assertEqual(use("lead", "check")["waiting"][0]["waiting_on"], ["builder"])
        first = use("builder", "check")
        self.assertEqual(first["items"][0]["record"]["body"], "Port?")
        self.assertEqual(first["position"], c.head()[0])
        self.assertFalse(first["history_checked"])
        self.assertEqual(first, use("builder", "check"))
        use("builder", "receive", question["label"])
        self.assertEqual(use("builder", "check")["owed_by_me"], 1)
        result = use("builder", "answer", question["label"], "8443")["record"]
        view = use("lead", "check")
        self.assertEqual(view["owed_to_me"], 0)
        record = view["items"][0]["record"]
        self.assertEqual(record["body"], "8443")
        self.assertEqual(record["causes"], [question["id"]])
        use("lead", "receive", result["label"])
        self.assertEqual(use("lead", "check")["items"], [])
        self.assertEqual(self.ok(c.audit())["events"], 9)

    def test_setup_validates_before_creating_and_reuses_only_verified_bindings(self):
        c = self.bare("one ' two")
        self.usage(c.op("setup", "alice"))
        self.refusal(c.op("setup", "alice", "operator"), "invalid_argument")
        self.refusal(c.op("setup", "alice", "alice"), "name_taken")
        self.assertEqual(list(self.root.iterdir()), [])
        args = ("setup", "alice", "bob", "--name", "demo")
        start = self.ok(c.op(*args))
        c.initialised = True
        self.assertIn(shlex.quote(str(c.wrapper("alice"))), start["participants"][0]["handoff"])
        before = c.head()
        self.assertEqual(before[0], 3)
        self.assertEqual(self.ok(c.op(*args)), {**start, "created": False})
        self.assertIsNone(c.status()["participants"]["alice"]["last_read_ms"])
        for names in (("alice", "bob"), ("alice", "c", "--name", "demo")):
            self.refusal(c.op("setup", *names), "commons_exists")
        c.wrapper("alice").write_text("#!/bin/sh\nexit 0\n")
        self.refusal(c.op(*args), "commons_exists")
        self.assertEqual(before, c.head())

    def test_setup_rejects_unrelated_directories_links_and_missing_keys(self):
        c = self.bare(".axs")
        c.dir.mkdir()
        marker = c.dir / "unrelated"
        marker.write_text("leave this alone")
        args = ("setup", "lead", "builder")
        self.refusal(self.call(*args), "commons_exists")
        self.assertEqual(marker.read_text(), "leave this alone")
        marker.unlink()
        self.ok(self.call(*args))
        c.initialised = True
        before = c.head()
        link = self.root / "link"
        link.symlink_to(c.dir)
        self.refusal(self.call(*args, "--commons", link), "commons_exists")
        ignored = c.dir / ".gitignore"
        ignored.write_text("*.sqlite")
        self.refusal(self.call(*args), "commons_exists")
        ignored.write_text("*\n")
        c.enrollment("builder").unlink()
        self.refusal(self.call(*args), "commons_exists")
        self.assertFalse(c.enrollment("builder").exists())
        self.assertEqual(before, c.head())

    def test_short_forms_keep_identity_and_do_not_acknowledge(self):
        c = self.commons("a", "b", "c")
        key = new_id()
        ask = self.ok(c.sym("a", "ask", "b", "--body-stdin", "--id", key, stdin=b"-hi\n"))
        self.assertEqual(ask["record"]["id"], key)
        self.assertTrue(
            self.ok(c.sym("a", "ask", "b", "--body-stdin", "--id", key, stdin=b"-hi\n"))[
                "duplicate"
            ]
        )
        self.refuse(c, "id_conflict", "a", "ask", "b", "different", "--id", key)
        self.refuse(c, "unknown_record", "b", "answer", "a-99", "no")
        self.refuse(c, "nothing_to_answer", "c", "answer", key, "no")
        for to in ("@all", "b,c"):
            self.usage(c.sym("a", "ask", to, "no"))
        reply = new_id()
        self.ok(c.sym("b", "answer", key, "yes", "--id", reply))
        self.assertTrue(
            self.ok(c.submit("b", "a", "result", "yes", causes=["a-1"], id=reply))["duplicate"]
        )
        self.refuse(c, "not_presented", "b", "receive", "a-1")
        self.assertEqual(c.whoami("b")["worklist"], 1)

    def test_check_keeps_received_obligations_visible_and_limits_presentations(self):
        c = self.commons("a", "b", "c")
        for _ in range(3):
            c.admit("a", "b", "request")
        view = self.ok(c.sym("b", "check", "--limit", "1"))
        self.assertEqual((len(view["due"]), view["owed_by_me"], view["remaining"]), (1, 3, 2))
        self.refuse(c, "not_presented", "b", "receive", "a-2")
        c.receive("b", "a-1")
        for _ in range(2):
            c.admit("a", "c", "correction", causes=["a-1"])
        due = self.ok(c.sym("b", "check", "--limit", "1"))["due"][0]
        self.assertEqual(due["label"], "a-1")
        self.assertTrue(due["more_corrections"])
        self.assertEqual(due["corrected_by"], ["a-4"])
        self.assertEqual(c.read_record("b", "a-1")["corrected_by"], ["a-4", "a-5"])
        self.ok(c.sym("b", "answer", "a-1", "done"))
        self.assertEqual(self.ok(c.sym("b", "check"))["owed_by_me"], 2)

    def test_check_distinguishes_receipt_from_each_recipients_answer(self):
        c = self.commons("a", "b", "c")
        c.admit("a", "b,c", "question")
        c.admit("a", "b", "request")
        c.admit("a", "b", "note")
        self.ok(c.sym("b", "answer", "a-1", "done"))
        c.admit("a", "b", "release", causes=["a-2"])
        view = self.ok(c.sym("b", "check"))
        self.assertEqual(view["due"], [])
        self.assertEqual(
            [item.get("my_answer") for item in view["items"]],
            ["answered", "released", None, None],
        )
        self.assertNotIn("my_answer", view["items"][2])
        self.assertEqual(self.ok(c.sym("c", "check"))["items"][0]["my_answer"], "open")
        for item in self.ok(c.sym("b", "worklist"))["items"]:
            self.assertNotIn("my_answer", item)
        self.ok(c.sym("b", "answer", "a-2", "late result"))
        self.assertEqual(self.ok(c.sym("b", "check"))["items"][1]["my_answer"], "answered")
        c.receive("b", "a-1", "a-2")
        self.assertEqual(
            [item["label"] for item in self.ok(c.sym("b", "check"))["items"]], ["a-3", "a-4"]
        )

    def test_short_help_is_an_exact_option_and_literal_text_survives(self):
        c = self.commons("a", "b")
        before = c.head()
        for who, verb, target in (("a", "ask", "b"), ("b", "answer", "a-1")):
            self.usage(c.sym(who, verb, target, "-hello"))
            self.assertIn("help", self.ok(c.sym(who, verb, target, "-h")))
        self.assertEqual(c.head(), before)
        for text in ("-hello", "-h", "--help"):
            question = self.ok(c.sym("a", "ask", "b", "--", text, via="wrapper"))["record"]
            self.assertEqual(c.read_record("b", question["label"])["record"]["body"], text)
            answer = self.ok(c.sym("b", "answer", question["label"], "--", text, via="wrapper"))[
                "record"
            ]
            self.assertEqual(c.read_record("a", answer["label"])["record"]["body"], text)

    def test_setup_refuses_a_truncated_enrollment_as_a_conflict(self):
        c = self.bare(".axs")
        args = ("setup", "a", "b")
        self.ok(self.call(*args))
        c.initialised = True
        before = c.head()
        path = c.dir / "enrollments" / "a.json"
        data = path.read_bytes()
        try:
            path.write_bytes(data[:6])
            self.refusal(self.call(*args), "commons_exists")
            self.assertEqual(path.read_bytes(), data[:6])
        finally:
            path.write_bytes(data)
        self.assertEqual(before, c.head())
