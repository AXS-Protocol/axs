"""The history gate passes a linear, clean range and fails each planted defect."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.ci.support import CONTRIBUTOR, git, git_env, tool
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
