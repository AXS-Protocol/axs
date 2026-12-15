"""Sections 6.1 and 10. A successful client can still leave an answer open."""

import os
import subprocess
import sys
from pathlib import Path

from .harness import INSTALLED, REPO, ScenarioCase, base_env

LAUNCHER = (
    Path(sys.executable).with_name("axs-codex")
    if INSTALLED
    else REPO / "integrations/codex/axs-codex"
)


class Codex(ScenarioCase):
    def setUp(self):
        super().setUp()
        self.project = self.root / "project"
        self.project.mkdir()
        self.team = self.commons("lead", "builder", folder="outside team")
        client = self.root / "codex"
        client.write_text(
            "#!/bin/sh\nset -eu\n"
            'test "$1" = --sandbox && test "$2" = workspace-write || exit 9\n'
            "shift 2\n"
            'test "$1" = --add-dir && test "$2" = "$TEAM" || exit 9\n'
            'test "$AXS_COMMAND" = "$TEAM/bin/builder" || exit 9\n'
            'test "$3" = exec && test "$4" = "two words" || exit 9\n'
            '"$AXS_COMMAND" check >/dev/null\n'
            "echo client-output\n"
        )
        client.chmod(0o700)

    def launch(self):
        return subprocess.run(
            [LAUNCHER, self.team.wrapper("builder"), "exec", "two words"],
            cwd=self.project,
            env=base_env(
                {
                    "PATH": os.pathsep.join([str(self.root), os.environ["PATH"]]),
                    "AXS_COMMAND": self.team.wrapper("lead"),
                    "TEAM": self.team.dir,
                }
            ),
            text=True,
            check=False,
            capture_output=True,
            timeout=30,
        )

    def test_a_successful_client_must_still_answer(self):
        self.ok(self.team.sym("lead", "ask", "builder", "private question"))
        result = self.launch()
        self.assertEqual(result.stdout, "client-output\n", result.stderr)
        self.assertEqual(result.returncode, 1)
        self.assertIn("lead-1", result.stderr)
        self.assertNotIn("private question", result.stderr)
        self.ok(self.team.sym("builder", "receive", "lead-1"))
        self.assertEqual(self.launch().returncode, 1)
        self.ok(self.team.sym("builder", "answer", "lead-1", "8443"))
        self.ok(self.team.sym("builder", "ask", "lead", "Waiting for someone else"))
        done = self.launch()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout, "client-output\n")
