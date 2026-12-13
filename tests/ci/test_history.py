"""The history gate passes a linear, clean range and fails each planted defect."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from tests.ci.support import CONTRIBUTOR, REPO, git, git_env, tool
from tools.ci.history import identity_issue

# Built from parts so that this file does not itself carry what the gates look for.
TRAILER = "Co-" + "Authored-By: Assistant <assistant@example.org>"
MACHINE = "/" + "Users/someone/notes.txt"
OTHER = ("Maintainer", "maintainer@example.org")


class HistoryGate(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.repo = Path(self.scratch.name)
        git(self.repo, "init", "-q")
        self.base = self.commit("base.txt", "base\n", "Base")

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def commit(
        self,
        name: str,
        text: str,
        message: str,
        author: tuple[str, str] = CONTRIBUTOR,
        committer: tuple[str, str] = CONTRIBUTOR,
    ) -> str:
        (self.repo / name).write_text(text, encoding="utf-8")
        env = git_env(author, committer)
        git(self.repo, "add", name, env=env)
        git(self.repo, "commit", "-q", "-m", message, env=env)
        return git(self.repo, "rev-parse", "HEAD")

    def gate(self, *args: str) -> tuple[int, str]:
        done = tool("history", *args, cwd=self.repo)
        return done.returncode, done.stdout + done.stderr

    def select_range(self, event: str, base: str, head: str) -> tuple[int, str]:
        workflow = yaml.safe_load((REPO / ".github/workflows/ci.yml").read_text("utf-8"))
        script = next(
            step["run"]
            for step in workflow["jobs"]["hygiene"]["steps"]
            if step.get("id") == "range"
        )
        output = self.repo / "outputs"
        output.write_text("")
        env = dict(
            os.environ,
            EVENT=event,
            PR_BASE=base,
            PR_HEAD=head,
            PUSH_BEFORE=base,
            PUSH_AFTER=head,
            SHA=head,
            GITHUB_OUTPUT=str(output),
        )
        done = subprocess.run(
            ["bash", "-eo", "pipefail", "-c", script],
            env=env,
            cwd=self.repo,
            capture_output=True,
            check=False,
            timeout=20,
        )
        outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
        return done.returncode, outputs.get("range", "")

    def test_initial_push_assesses_every_reachable_commit(self) -> None:
        earlier = self.commit("a", "a\n", "Change\n\n" + TRAILER)
        head = self.commit("a", "b\n", "Repair")
        self.assertEqual(self.select_range("workflow_dispatch", "", head), (0, ""))
        self.assertEqual(self.select_range("push", self.base, head), (0, f"{self.base}..{head}"))
        self.assertEqual(self.select_range("push", "0" * 40, head), (0, head))
        status, out = self.gate("--range", head)
        self.assertEqual(status, 1, out)
        self.assertIn(earlier[:7], out)

    def test_unavailable_push_base_fails_closed(self) -> None:
        status, _ = self.select_range("push", "a" * 40, self.base)
        self.assertNotEqual(status, 0)

    def test_baseline_linear_clean_range_passes(self) -> None:
        head = self.commit("a.txt", "a\n", "Add a")
        status, out = self.gate("--range", f"{self.base}..{head}")
        self.assertEqual(status, 0, out)
        self.assertIn("1 commit(s), 0 finding(s)", out)

    def test_different_contributors_and_private_email_pass(self) -> None:
        author = ("Contributor", "123+contributor@users.noreply.github.com")
        head = self.commit("a.txt", "a\n", "Add a", author=author, committer=OTHER)
        status, out = self.gate("--commit", head)
        self.assertEqual(status, 0, out)

    def test_host_identity_is_only_a_committer_on_main(self) -> None:
        host = ("GitHub", "noreply@github.com")
        head = self.commit("a.txt", "a", "Add a", committer=host)
        self.assertEqual(self.gate("--commit", head)[0], 1)
        self.assertEqual(self.gate("--merged", self.base, "--commit", head)[0], 1)
        self.assertEqual(self.gate("--merged", head, "--commit", head)[0], 0)
        for name, address in (host, ("GitHub", "other@example.org"), ("Host", host[1])):
            for role in ("author", "committer"):
                if role == "committer" and (name, address) == host:
                    continue
                with self.subTest(role=role, name=name, address=address):
                    head = self.commit(
                        "a.txt", name + address + role, "Change", **{role: (name, address)}
                    )
                    status, out = self.gate("--merged", head, "--commit", head)
                    self.assertEqual(status, 1, out)
                    self.assertIn(f": {role} identity", out)

    def test_unrelated_trailer_is_refused(self) -> None:
        head = self.commit("a.txt", "a", "Add a\n\nReviewed-by: Contributor")
        status, out = self.gate("--commit", head)
        self.assertEqual(status, 1, out)
        self.assertIn("trailer", out)

    def test_absent_name_and_control_character_are_malformed(self) -> None:
        for name in ("", "   ", "x\tname"):
            with self.subTest(name=name):
                self.assertEqual(identity_issue(name, CONTRIBUTOR[1]), "is malformed")

    def test_human_coauthor_trailer_is_still_refused(self) -> None:
        trailer = "Co-" + "Authored-By: Contributor <contributor@example.org>"
        head = self.commit("a.txt", "a\n", f"Add a\n\n{trailer}")
        status, out = self.gate("--commit", head)
        self.assertEqual(status, 1, out)
        self.assertIn("attribution", out)

    def test_invalid_identity_fails_on_either_side(self) -> None:
        invalid = (
            ("Agent", "service@example.org"),
            ("Contributor", ""),
            ("Contributor", "missing-domain"),
            ("Contributor", "a@@example.org"),
            ("Contributor", "a@.example.org"),
            ("Contributor", "a b@example.org"),
            ("Assistant", "assistant@example.org"),
            ("Updater[bot]", "updater@example.org"),
            ("Updater", "123+updater[bot]@users.noreply.github.com"),
            ("Contributor", "noreply@anthropic.com"),
            ("Contributor", "agent-noreply@example.org"),
            ("Contributor", "no-reply@openai.com"),
            ("Contributor", "noreply@agent.example.org"),
            ("Contributor", "a@domain_name.example.org"),
            ("Contributor", "a..d@example.org"),
            ("Contributor", "a:b@example.org"),
            ("Contributor", "a@b..example.org"),
        )
        for index, identity in enumerate(invalid):
            for role in ("author", "committer"):
                with self.subTest(identity=identity, role=role):
                    author = identity if role == "author" else CONTRIBUTOR
                    committer = identity if role == "committer" else OTHER
                    head = self.commit(f"{role}-{index}.txt", "a\n", "Add a", author, committer)
                    status, out = self.gate("--commit", head)
                    self.assertEqual(status, 1, out)
                    self.assertIn(f": {role} identity", out)
                    self.assertIn("1 finding(s)", out)

    def test_plant_attribution_trailer_fails(self) -> None:
        head = self.commit("a.txt", "a\n", f"Add a\n\n{TRAILER}\n")
        status, out = self.gate("--commit", head)
        self.assertEqual(status, 1, out)
        self.assertIn("attribution", out)

    def test_plant_machine_path_in_an_added_line_fails(self) -> None:
        head = self.commit("a.txt", f"see {MACHINE}\n", "Add a")
        status, out = self.gate("--commit", head)
        self.assertEqual(status, 1, out)
        self.assertIn("a.txt: adds a path of one machine", out)

    def test_plant_machine_path_in_an_added_line_that_looks_like_a_header_fails(self) -> None:
        head = self.commit("a.txt", f"++ {MACHINE}\n", "Add a")
        status, out = self.gate("--commit", head)
        self.assertEqual(status, 1, out)
        self.assertIn("a.txt: adds a path of one machine", out)

    def test_plant_macos_temporary_folders_in_added_lines_fail(self) -> None:
        for name, path in (
            ("a.txt", "/" + "var/folders/d4/abc/T/x"),
            ("b.txt", "/" + "tmp/claude-501/x"),
        ):
            with self.subTest(path=path):
                head = self.commit(name, f"see {path}\n", f"Add {name}")
                status, out = self.gate("--commit", head)
                self.assertEqual(status, 1, out)
                self.assertIn(f"{name}: adds a path of one machine", out)

    def test_plant_merge_commit_fails(self) -> None:
        git(self.repo, "switch", "-q", "-c", "side")
        self.commit("side.txt", "s\n", "Side")
        git(self.repo, "switch", "-q", "main")
        self.commit("main.txt", "m\n", "Main")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "Merge side", "side")
        head = git(self.repo, "rev-parse", "HEAD")
        status, out = self.gate("--commit", head)
        self.assertEqual(status, 1, out)
        self.assertIn("merge commit", out)

    def test_an_empty_range_is_not_a_pass(self) -> None:
        status, out = self.gate("--range", f"{self.base}..{self.base}")
        self.assertEqual(status, 2, out)


if __name__ == "__main__":
    unittest.main()
