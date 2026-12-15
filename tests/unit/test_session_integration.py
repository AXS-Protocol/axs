"""Run both clients' configured commands on fresh commons without opening native sessions."""

import json
import os
import select
import shlex
import signal
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from axs import vocabulary

from .support import REPOSITORY, Commons

ROOT = REPOSITORY / "integrations"
CLAUDE = ROOT / "claude-code"
CODEX = ROOT / "codex"
DIRECTORY = ROOT / "claude-directory"


class SessionIntegration(unittest.TestCase):
    def setUp(self):
        self.team = Commons(self, "author", "reader")
        self.env = {
            **os.environ,
            "AXS_COMMAND": str(Path(self.team.folder) / "bin" / "reader"),
            "CLAUDE_PLUGIN_ROOT": str(CLAUDE),
            "AXS_HOOK": str(CLAUDE / "hooks/session.py"),
        }

    def hook(self, file, event, **fields):
        config = json.loads(file.read_text())
        command = config["hooks"][event][0]["hooks"][0]["command"]
        run = subprocess.run(
            ["sh", "-c", command],
            env=self.env,
            text=True,
            capture_output=True,
            input=json.dumps({"hook_event_name": event, **fields}),
            check=True,
            timeout=15,
        )
        self.assertNotIn("private words", run.stdout)
        return json.loads(run.stdout)

    def test_first_reader_surfaces_the_skipped_broadcast(self):
        self.team.enroll("other")
        self.team.submit("author", "reader", "note", "private words")
        with patch.object(vocabulary, "UNRECEIVED_MAX", 1):
            missed = self.team.submit("author", "@all", "note", "private words")
            start = self.hook(CLAUDE / "hooks/hooks.json", "SessionStart")
            body = start["hookSpecificOutput"]["additionalContext"]
            self.assertIn(f"read --since {missed['position'] - 1} --all", body)
            self.assertNotIn("skipped", self.team.ok_as("reader", "whoami"))
            self.team.ok_as("other", "worklist")
            self.team.ok_as("other", "receive", missed["label"])
            missed = self.team.submit("author", "@all", "note", "private words")
        monitor = json.loads((CLAUDE / "monitors/monitors.json").read_text())[0]
        with subprocess.Popen(
            ["sh", "-c", monitor["command"]],
            env=self.env,
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        ) as watch:
            try:
                self.assertTrue(select.select([watch.stdout], [], [], 10)[0])
                cue = watch.stdout.readline()
                self.assertIn(f"read --since {missed['position'] - 1} --all", cue)
                self.assertNotIn("private words", cue)
            finally:
                os.killpg(watch.pid, signal.SIGTERM)

    def test_start_distinguishes_receipt_from_an_answer(self):
        self.team.submit("author", "reader", "question", "private words")
        self.team.ok_as("reader", "answer", "author-1", "private words")
        self.env["PLUGIN_ROOT"] = str(CODEX)
        for hooks in (CODEX / "hooks/hooks.json", CLAUDE / "hooks/hooks.json"):
            with self.subTest(hooks=hooks):
                start = self.hook(hooks, "SessionStart")
                context = start["hookSpecificOutput"]["additionalContext"]
                self.assertIn("To receive: author-1 (answered)", context)
                self.assertIn("Answers you owe: 0", context)
                self.assertNotIn("Worklist:", context)
        self.assertEqual(self.team.ok_as("reader", "whoami")["worklist"], 1)

    def test_failed_probe_or_check_never_presents_via_worklist(self):
        self.team.submit("author", "reader", "question", "private words")
        wrapper = Path(self.team.temporary) / "error"
        original = self.env["AXS_COMMAND"]
        self.env["AXS_COMMAND"] = str(wrapper)
        self.env["ORIGINAL"] = original
        for action in ("help", "check"):
            with self.subTest(action=action):
                wrapper.write_text(
                    "#!/bin/sh\n"
                    f'if [ "$1" = {action} ]; then\n'
                    '    echo \'{"ok":false,"refusal":{"code":"not_enrolled"}}\'\n'
                    "    exit 2\n"
                    "fi\n"
                    'exec "$ORIGINAL" "$@"\n'
                )
                wrapper.chmod(0o700)
                start = self.hook(CLAUDE / "hooks/hooks.json", "SessionStart")
                self.assertIn("systemMessage", start)
                self.assertEqual(self.team.ok_as("reader", "watch", "--seconds", "0")["new"], 1)

    def test_lost_startup_reply_gives_full_catch_up(self):
        lost = Path(self.team.temporary) / "lost"
        lost.write_text("#!/bin/sh\nprintf partial\nexit 74\n")
        lost.chmod(0o700)
        self.env["AXS_COMMAND"] = str(lost)
        for hooks in (CLAUDE / "hooks/hooks.json", CODEX / "hooks.json"):
            error = self.hook(hooks, "SessionStart")
            self.assertIn("read --since 0 --all", error["systemMessage"])

    def test_codex_plugin_works_without_the_checkout_hook(self):
        market = REPOSITORY / ".agents/plugins/marketplace.json"
        self.assertTrue(market.is_file())
        catalog = json.loads(market.read_text())
        self.assertEqual(catalog["name"], "axs-protocol")
        entry = next(p for p in catalog["plugins"] if p["name"] == "axs")
        self.assertEqual(REPOSITORY / entry["source"]["path"], CODEX)
        plugin = json.loads((CODEX / ".codex-plugin/plugin.json").read_text())
        self.assertEqual(plugin["name"], entry["name"])
        for path in ("hooks/session.py", "skills/axs/SKILL.md"):
            self.assertEqual((CLAUDE / path).read_bytes(), (CODEX / path).read_bytes())
        self.env.pop("AXS_HOOK")
        self.env["PLUGIN_ROOT"] = str(CODEX)
        hooks = CODEX / "hooks/hooks.json"
        self.team.submit("author", "reader", "question", "private words")
        start = self.hook(hooks, "SessionStart")
        self.assertIn("author-1", start["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.hook(hooks, "Stop")["decision"], "block")
        self.env.pop("AXS_COMMAND")
        self.assertEqual(self.hook(hooks, "SessionStart"), {})

    def test_directory_edition_is_the_skill_alone(self):
        files = {p.relative_to(DIRECTORY).as_posix() for p in DIRECTORY.rglob("*") if p.is_file()}
        skill = "skills/axs/SKILL.md"
        manifest = {".claude-plugin/plugin.json", ".claude-plugin/icon.png"}
        self.assertEqual(files, manifest | {"README.md", skill})
        self.assertEqual((DIRECTORY / skill).read_bytes(), (CLAUDE / skill).read_bytes())
        edition = json.loads((DIRECTORY / ".claude-plugin/plugin.json").read_text())
        plugin = json.loads((CLAUDE / ".claude-plugin/plugin.json").read_text())
        self.assertEqual(edition["version"], plugin["version"])
        self.assertNotEqual(edition["name"], plugin["name"])
        listed = {"name", "displayName", "author", "license", "version", "description", "icon"}
        listed |= {"homepage", "repository", "keywords", "documentationUrl", "supportUrl"}
        listed |= {"privacyPolicyUrl"}
        self.assertLessEqual(set(edition), listed)
        policy = "https://github.com/AXS-Protocol/axs/blob/main/PRIVACY.md"
        self.assertEqual(edition["privacyPolicyUrl"], policy)
        self.assertTrue((REPOSITORY / "PRIVACY.md").is_file())

    def test_claude_session_marker(self):
        hooks = CLAUDE / "hooks/hooks.json"
        env = Path(self.team.temporary) / "hook-env"
        env.write_text("export OTHER=kept\n")
        self.env["CLAUDE_ENV_FILE"] = str(env)
        self.team.submit("author", "reader")
        self.hook(hooks, "SessionStart", session_id="cc:one-1")
        self.assertEqual(env.read_text(), "export OTHER=kept\nexport AXS_SESSION=cc:one-1\n")
        status = self.team.ok("status", "--commons", self.team.folder)
        self.assertEqual(status["participants"]["reader"]["markers"][0]["marker"], "cc:one-1")
        before = env.read_bytes()
        self.assertIn("systemMessage", self.hook(hooks, "SessionStart", session_id="bad; exit 1"))
        self.assertEqual(env.read_bytes(), before)

    def test_claude_watch_start_and_stop(self):
        catalog = json.loads((REPOSITORY / ".claude-plugin/marketplace.json").read_text())
        self.assertEqual(catalog["name"], "axs-protocol")
        entry = next(plugin for plugin in catalog["plugins"] if plugin["name"] == "axs")
        source = REPOSITORY / entry["source"]
        self.assertEqual(source, CLAUDE)
        manifest = json.loads((source / ".claude-plugin/plugin.json").read_text())
        self.assertEqual(manifest["name"], entry["name"])
        hooks = source / "hooks/hooks.json"
        monitor = json.loads((CLAUDE / "monitors/monitors.json").read_text())[0]
        cue = shlex.quote(self.env["AXS_COMMAND"])
        with subprocess.Popen(
            ["sh", "-c", monitor["command"]],
            env=self.env,
            stdout=subprocess.PIPE,
            text=True,
            start_new_session=True,
        ) as watch:
            try:
                self.team.submit("author", "reader", "question", "private words")
                self.assertTrue(select.select([watch.stdout], [], [], 10)[0])
                self.assertEqual(watch.stdout.readline().strip(), f"AXS: run {cue} check")
                self.assertEqual(self.team.ok_as("reader", "watch", "--seconds", "0")["new"], 1)
                self.team.ok_as("reader", "worklist")
                self.team.ok_as("reader", "receive", "author-1")
                self.team.submit("author", "reader", "note", "private words")
                self.assertTrue(select.select([watch.stdout], [], [], 5)[0])
                self.assertEqual(watch.stdout.readline().strip(), f"AXS: run {cue} check")
            finally:
                os.killpg(watch.pid, signal.SIGTERM)
        start = self.hook(hooks, "SessionStart", source="compact")
        context = start["hookSpecificOutput"]["additionalContext"]
        self.assertIn("reader", context)
        self.assertIn("author-2", context)
        self.assertIn(f"Run {cue} check for direct work", context)
        self.assertNotIn("$AXS_COMMAND", context)
        self.assertEqual(self.team.ok_as("reader", "whoami")["worklist"], 1)
        self.team.ok_as("reader", "receive", "author-2")
        blocked = self.hook(hooks, "Stop", last_assistant_message="Done")
        self.assertEqual(blocked["decision"], "block")
        self.assertIn("author-1", blocked["reason"])
        self.assertIn(f"Run {cue} pending", blocked["reason"])
        self.assertNotIn("decision", self.hook(hooks, "Stop", stop_hook_active=True))
        self.team.submit("reader", "author", "result", "yes", "--cause", "author-1")
        self.assertEqual(self.hook(hooks, "Stop"), {})

    def test_stop_accepts_all_pending_labels_or_the_exact_summary(self):
        hooks = CLAUDE / "hooks/hooks.json"
        for _ in range(9):
            self.team.submit("author", "reader", "request", "private words")
        labels = [row["label"] for row in self.team.ok_as("reader", "pending")["owed_by_me"]]
        first = "AXS pending: " + ", ".join(labels[:8])
        for line in (first, first + " (+2 more)"):
            result = self.hook(hooks, "Stop", last_assistant_message=line)
            self.assertEqual(result["decision"], "block")
        for line in (first + " (+1 more)", "AXS pending: " + ", ".join(labels)):
            self.assertEqual(self.hook(hooks, "Stop", last_assistant_message=line), {})

    def test_codex_queue_and_hooks(self):
        helper = CODEX / "signal.sh"
        recorder = Path(self.team.temporary) / "queue recorder"
        recorder.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$0.args"\n')
        recorder.chmod(0o700)
        thread = "11111111-2222-4333-8444-555555555555"
        command = [str(helper), str(recorder), thread]
        self.team.ok(
            "set-signal",
            "--commons",
            self.team.folder,
            "reader",
            "--signal-command",
            json.dumps(command),
        )
        sent = self.team.ok_as(
            "author", "submit", "--to", "reader", "--kind", "request", "--body", "private words"
        )
        self.assertEqual(sent["signals"], {"reader": "queued"})
        self.team.refused_as("author", "signal_too_soon", "signal", "reader")
        (intent,) = self.team.events("signal.intended")
        cue = "AXS: worklist " + intent["nonce"]
        for args in [[*command, cue + " extra"], [*command[:2], "reader", cue]]:
            self.assertEqual(subprocess.run(args, check=False, timeout=5).returncode, 64)
        self.assertEqual(
            Path(str(recorder) + ".args").read_text().splitlines(),
            ["queue", "--thread", thread, "--message", cue],
        )
        hooks = CODEX / "hooks.json"
        start = self.hook(hooks, "SessionStart", source="resume")
        self.assertIn("author-1", start["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(self.hook(hooks, "Stop")["decision"], "block")
        disclosed = self.hook(hooks, "Stop", last_assistant_message="AXS pending: author-1")
        self.assertEqual(disclosed, {})
