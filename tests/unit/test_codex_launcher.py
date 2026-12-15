"""Exercise the operator launcher with a local stand-in for Codex."""

import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

from .support import REPOSITORY, Commons

LAUNCHER = REPOSITORY / "integrations/codex/axs-codex"


class CodexLauncher(unittest.TestCase):
    def setUp(self):
        self.team = Commons(self, "lead", "builder")
        self.root = Path(self.team.temporary)
        self.wrapper = Path(self.team.folder) / "bin/builder"
        self.calls = self.root / "calls"
        self.client = self.root / "codex"
        self.client.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> calls\nexit "${CODEX_EXIT:-0}"\n')
        self.client.chmod(0o700)

    def launch(self, *args, code=0):
        return subprocess.run(
            [sys.executable, "-I", "-B", LAUNCHER, *args],
            cwd=self.root,
            env={"PATH": str(self.root) + os.pathsep + os.environ["PATH"], "CODEX_EXIT": str(code)},
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    def test_install_stops_on_marketplace_failure(self):
        self.assertEqual(self.launch("install", code=7).returncode, 7)
        self.assertEqual(self.calls.read_text(), "plugin marketplace add AXS-Protocol/axs\n")
        result = self.launch("install", REPOSITORY)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("/hooks", result.stdout)
        self.assertEqual(
            self.calls.read_text().splitlines()[1:],
            [f"plugin marketplace add {REPOSITORY}", "plugin add axs@axs-protocol"],
        )

    def test_no_client_for_wrong_or_missing_binding(self):
        self.wrapper.write_bytes(self.wrapper.with_name("lead").read_bytes())
        for name in ("builder", "unknown"):
            result = self.launch(self.wrapper.with_name(name))
            self.assertEqual(result.returncode, 2)
            self.assertFalse(self.calls.exists())

    def test_other_commons_with_same_names_is_rejected(self):
        other = Commons(self, "lead", "builder")
        self.wrapper.write_bytes((Path(other.folder) / "bin/builder").read_bytes())
        self.assertEqual(self.launch(self.wrapper).returncode, 2)
        self.assertFalse(self.calls.exists())

    def test_replaced_command_is_never_run_after_codex(self):
        self.client.write_text(
            "#!/bin/sh\nprintf '#!/bin/sh\\ntouch replaced\\n' > \"$AXS_COMMAND\"\n"
        )
        result = self.launch(self.wrapper)
        self.assertEqual(result.returncode, 2)
        self.assertIn("changed", result.stderr)
        self.assertFalse((self.root / "replaced").exists())

    def test_bad_pending_never_looks_empty(self):
        original = self.wrapper.with_name("original")
        original.write_bytes(self.wrapper.read_bytes())
        original.chmod(0o700)
        valid = json.dumps({"ok": True, "owed_by_me": [], "owed_to_me": []})
        for reply, status in (
            (valid, 74),
            (valid[:-1], 0),
            ('{"ok":false}', 0),
            ('{"ok":true}', 0),
            (valid.replace("[]", "null"), 0),
            (valid.replace("{", '{"owed_by_me":[{}],'), 0),
        ):
            with self.subTest(reply=reply, status=status):
                self.wrapper.write_text(
                    "#!/bin/sh\n"
                    f'if [ "$1" = whoami ]; then exec {shlex.quote(str(original))} whoami; fi\n'
                    f"echo {shlex.quote(reply)}\nexit {status}\n"
                )
                self.assertEqual(self.launch(self.wrapper).returncode, 2)
        self.assertEqual(self.launch(self.wrapper, code=17).returncode, 17)
