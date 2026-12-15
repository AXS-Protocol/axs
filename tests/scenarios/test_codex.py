"""Sections 6.1 and 10. A successful client can still leave an answer open."""

import os
import subprocess
import sys
import time
from pathlib import Path

from .harness import INSTALLED, REPO, Reply, ScenarioCase, base_env

LAUNCHER = (
    [Path(sys.executable).with_name("axs-codex")]
    if INSTALLED
    else [sys.executable, "-I", "-B", REPO / "src/axs_codex.py"]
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
            'status=0\n"$AXS_COMMAND" check >check.json 2>check.err || status=$?\n'
            'echo "$status" >check.exit\n'
            "echo client-output\n"
        )
        client.chmod(0o700)

    def launch(self):
        start = time.monotonic()
        result = subprocess.run(
            [*LAUNCHER, self.team.wrapper("builder"), "exec", "two words"],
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
        self.assertEqual(result.stdout, "client-output\n", result.stderr)
        self.assertNotIn("private question", result.stderr)
        reply = Reply(
            [self.team.wrapper("builder"), "check"],
            int((self.project / "check.exit").read_text()),
            (self.project / "check.json").read_bytes(),
            (self.project / "check.err").read_bytes(),
            time.monotonic() - start,
        )
        self.assertEqual(self.ok(reply.parse().check_ending())["participant"], "builder")
        return result

    def test_a_successful_client_must_still_answer(self):
        self.ok(self.team.sym("lead", "ask", "builder", "private question"))
        result = self.launch()
        self.assertEqual(result.returncode, 1)
        self.assertIn("lead-1", result.stderr)
        self.ok(self.team.sym("builder", "receive", "lead-1"))
        received = self.launch()
        self.assertEqual(received.returncode, 1)
        self.assertIn("AXS pending: lead-1", received.stderr)
        self.ok(self.team.sym("builder", "answer", "lead-1", "8443"))
        self.ok(self.team.sym("builder", "ask", "lead", "Waiting for someone else"))
        done = self.launch()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("AXS pending:", done.stderr)
