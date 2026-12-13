"""The publication scan passes a clean tree and lists each planted finding with file and line."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.ci.support import REPO, git, git_env

TOOL = REPO / "tools" / "publication" / "scan.py"
HOME = "/" + "Users/"
HUMAN = ("Ada Tester", "ada@example.com")
TOKEN = "gh" + "p_" + "A" * 36


def found(output: str) -> set[str]:
    """The 'where:line: kind' of every finding line the scan printed."""
    shape = re.compile(
        r"^(\S+(?: commit [0-9a-f]{12}| history [0-9a-f]{12}:\S+| tag [0-9a-f]{12}(?: message)?)?"
        r":\d+: [a-z_]+): "
    )
    return {m.group(1) for line in output.splitlines() if (m := shape.match(line))}


class Publication(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.root = Path(self.scratch.name) / "tree"
        self.root.mkdir()

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def put(self, name: str, *lines: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def scan(self, *args: str, roots: tuple[Path, ...] = ()) -> tuple[int, str]:
        done = subprocess.run(
            [sys.executable, "-I", "-B", str(TOOL), *args, *map(str, roots or (self.root,))],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
            env=git_env(),
        )
        return done.returncode, done.stdout + done.stderr

    def names(self, *terms: str) -> Path:
        path = Path(self.scratch.name) / "names.txt"
        path.write_text("\n".join(terms) + "\n", encoding="utf-8")
        return path

    def commit(self, message: str, *paths: str) -> str:
        git(self.root, "add", *paths)
        git(self.root, "commit", "-q", "-m", message, env=git_env(HUMAN, HUMAN))
        return git(self.root, "rev-parse", "HEAD")

    def test_baseline_a_clean_tree_passes_and_lists_external_links(self) -> None:
        self.put(
            "README.md",
            "# Quick start",
            "See [the guide](docs/guide.md#install), [above](#quick-start) and [docs](docs/).",
            f"Write to someone@example.com; paths {HOME}<you>/x, {HOME}you/x and /"
            + "home/runner/w.",
            "Read [the site](https://example.org/page) and `[code](nowhere.md)`.",
            'Write `<a href="nowhere.html">` in a page.',
            "```",
            "[fenced](nowhere.md)",
            "```",
        )
        self.put("docs/guide.md", "## Install", "Back to [the start](../README.md#quick-start).")
        status, out = self.scan()
        self.assertEqual(status, 0, out)
        self.assertIn("publication: 0 finding(s) in 2 file(s)", out)
        self.assertIn("external links listed, not fetched: 1", out)

    def test_plant_each_kind_is_listed_with_file_and_line(self) -> None:
        names = Path(self.scratch.name) / "names.txt"
        names.write_text("# private\nZorblat Quimby\n", encoding="utf-8")
        self.put("paths.md", f"Built in {HOME}alice/project.", "Kept in /private/" + "tmp/x.")
        self.put(
            "people.md",
            "Thanks to zorblat quimby.",
            "Mail zorblat" + "@quimby.dev.",
            "Host 192." + "168.1.20.",
        )
        self.put(
            "secrets.py",
            "a = 'gh" + "p_" + "A" * 36 + "'",
            "b = 'glpat" + "-" + "B" * 20 + "'",
            "c = 'sk-" + "ant-" + "C" * 30 + "'",
            "d = 'AKIA" + "D" * 16 + "'",
            "e = 'xox" + "b-" + "E" * 20 + "'",
            "f = 'pypi" + "-" + "F" * 60 + "'",
            "-----BEGIN RSA PRIVATE " + "KEY-----",
            'api_key = "' + "G" * 20 + '"',
        )
        self.put(
            "credits.md",
            "Co-" + "Authored-By: Someone",
            "Generated " + "with Claude Code.",
            "A lock generated " + "with hashes.",
        )
        self.put(
            "links.md",
            "[gone](missing.md)",
            "[bad anchor](guide.md#nowhere)",
            '<a href="../outside.html">up</a>',
            "Source in example-private.",
        )
        self.put("guide.md", "## Here")
        self.put("docs/deep.md", "[out](../../guide.md)")
        status, out = self.scan("--names", str(names), "--private-repo", "example-private")
        self.assertEqual(status, 1, out)
        expected = {
            "tree/paths.md:1: machine_path",
            "tree/paths.md:2: machine_path",
            "tree/people.md:1: private_name",
            "tree/people.md:2: address",
            "tree/people.md:3: address",
            *(f"tree/secrets.py:{n}: credential" for n in range(1, 9)),
            "tree/credits.md:1: attribution",
            "tree/credits.md:2: attribution",
            "tree/links.md:1: broken_link",
            "tree/links.md:2: broken_link",
            "tree/links.md:3: broken_link",
            "tree/links.md:4: private_repository",
            "tree/docs/deep.md:1: broken_link",
        }
        self.assertEqual(found(out), expected, out)
        self.assertNotIn("A" * 36, out)

    def test_plant_a_git_root_is_read_as_published_with_its_history(self) -> None:
        self.put("README.md", "See [the notes](notes.md) and [ok](ok.md).")
        self.put("ok.md", "Fine.")
        git(self.root, "init", "-q")
        git(self.root, "add", "README.md", "ok.md")
        message = "Add the docs\n\n" + "Co-" + "Authored-By: Someone <s@example.com>"
        git(self.root, "commit", "-q", "-m", message, env=git_env(HUMAN, HUMAN))
        self.put("ok.md", "Fine again.")
        git(self.root, "add", "ok.md")
        assistant = ("Claude", "noreply@" + "anthropic.com")
        git(self.root, "commit", "-q", "-m", "Edit", env=git_env(assistant, HUMAN))
        self.put("notes.md", "token 'gh" + "p_" + "A" * 36 + "'")
        first, second = git(self.root, "log", "--format=%H").splitlines()[::-1]
        status, out = self.scan()
        self.assertEqual(status, 1, out)
        expected = {
            "tree/README.md:1: broken_link",
            f"tree commit {first[:12]}:3: attribution",
            f"tree commit {second[:12]}:0: attribution",
        }
        self.assertEqual(found(out), expected, out)
        self.assertIn("in 2 file(s) and 2 commit(s)", out)
        self.assertIn("commit identity: Ada Tester <ada@example.com> (3)", out)

    def test_plant_a_secret_deleted_from_the_tree_is_found_in_its_history(self) -> None:
        self.put("ok.md", "Fine.")
        self.put("old.txt", "kept 'gh" + "p_" + "A" * 36 + "'", f"built in {HOME}alice/x")
        git(self.root, "init", "-q")
        git(self.root, "add", "ok.md", "old.txt")
        git(self.root, "commit", "-q", "-m", "Add", env=git_env(HUMAN, HUMAN))
        git(self.root, "rm", "-q", "old.txt")
        self.put("ok.md", "Kept in /private/" + "tmp/y.")
        git(self.root, "add", "ok.md")
        git(self.root, "commit", "-q", "-m", "Remove", env=git_env(HUMAN, HUMAN))
        first = git(self.root, "log", "--format=%H").splitlines()[-1]
        status, out = self.scan()
        self.assertEqual(status, 1, out)
        expected = {
            f"tree history {first[:12]}:old.txt:1: credential",
            f"tree history {first[:12]}:old.txt:2: machine_path",
            "tree/ok.md:1: machine_path",
        }
        self.assertEqual(found(out), expected, out)
        self.assertIn("earlier file versions read: 2 (not text: 0)", out)
        self.assertNotIn("A" * 36, out)

    def test_baseline_binary_files_are_counted_and_json_lists_everything(self) -> None:
        (self.root / "logo.png").write_bytes(b"\x89PNG\0\0" + HOME.encode() + b"x/")
        self.put("index.html", '<a href="logo.png">logo</a> <a href="https://example.org">x</a>')
        report = Path(self.scratch.name) / "report.json"
        status, out = self.scan("--json", str(report))
        self.assertEqual(status, 0, out)
        self.assertIn("files not read as UTF-8 text: 1", out)
        document = json.loads(report.read_text("utf-8"))
        self.assertEqual(document["findings"], [])
        self.assertEqual(document["unread"], ["tree/logo.png"])
        self.assertEqual([e["url"] for e in document["external_links"]], ["https://example.org"])

    def test_plant_annotated_tags_are_read_like_commits_never_as_files(self) -> None:
        self.put("ok.md", "Fine.")
        git(self.root, "init", "-q")
        self.commit("Add", "ok.md")
        human = git_env(HUMAN, HUMAN)
        git(self.root, "tag", "-a", "v1-quimby", "-m", "Notes for Quimby", env=human)
        assistant = git_env(HUMAN, ("Claude", "noreply@" + "anthropic.com"))
        git(self.root, "tag", "-a", "v2", "-m", "Plain", env=assistant)
        named = git(self.root, "rev-parse", "v1-quimby")
        bot = git(self.root, "rev-parse", "v2")
        status, out = self.scan("--names", str(self.names("Quimby")))
        self.assertEqual(status, 1, out)
        expected = {
            f"tree tag {named[:12]}:3: private_name",
            f"tree tag {named[:12]} message:1: private_name",
            f"tree tag {bot[:12]}:0: attribution",
        }
        self.assertEqual(found(out), expected, out)
        self.assertIn("earlier file versions read: 0", out)
        self.assertIn("tag identity: Ada Tester <ada@example.com> (1)", out)

    def test_plant_a_tag_on_a_tree_and_a_lightweight_tag_leave_a_clean_root_clean(self) -> None:
        self.put("ok.md", "Fine.")
        git(self.root, "init", "-q")
        self.commit("Add", "ok.md")
        human = git_env(HUMAN, HUMAN)
        git(self.root, "tag", "-a", "snapshot", "-m", "Tree", "HEAD^{tree}", env=human)
        git(self.root, "tag", "light", env=human)
        status, out = self.scan()
        self.assertEqual(status, 0, out)
        self.assertEqual(found(out), set(), out)
        self.assertIn("tag identity: Ada Tester <ada@example.com> (1)", out)

    def remote_listing(self) -> Path:
        self.put("ok.md", "Fine.")
        git(self.root, "init", "-q")
        self.commit("Add", "ok.md")
        remote = Path(self.scratch.name) / "remote.git"
        git(Path(self.scratch.name), "clone", "-q", "--bare", str(self.root), str(remote))
        git(remote, "tag", "-a", "v1", "-m", "One", env=git_env(HUMAN, HUMAN))
        git(remote, "branch", "fix/quimby-notes")
        git(remote, "tag", "acme-site-draft")
        listing = Path(self.scratch.name) / "refs.txt"
        listing.write_text(git(remote, "ls-remote", ".") + "\n", encoding="utf-8")
        return listing

    def test_plant_ref_names_a_remote_lists_are_read_as_names(self) -> None:
        listing = self.remote_listing()
        names = self.names("Quimby")
        status, out = self.scan(
            "--names", str(names), "--private-repo", "acme-site", "--refs", str(listing)
        )
        self.assertEqual(status, 1, out)
        expected = {
            "ref:refs/heads/fix/quimby-notes:0: private_name",
            "ref:refs/tags/acme-site-draft:0: private_repository",
        }
        self.assertEqual(found(out), expected, out)
        self.assertIn("ref names read: 5", out)

    def test_baseline_clean_ref_names_pass_and_an_empty_listing_is_unreadable(self) -> None:
        listing = self.remote_listing()
        status, out = self.scan("--refs", str(listing))
        self.assertEqual(status, 0, out)
        self.assertIn("ref names read: 5", out)
        listing.write_text("", encoding="utf-8")
        status, out = self.scan("--refs", str(listing))
        self.assertEqual(status, 2, out)
        self.assertIn("no ref names", out)

    def test_plant_a_message_with_a_field_separator_is_still_read(self) -> None:
        self.put("ok.md", "Fine.")
        git(self.root, "init", "-q")
        message = "Add\x1fthe docs\n\n" + "Co-" + "Authored-By: Someone <s@example.com>"
        first = self.commit(message, "ok.md")
        status, out = self.scan()
        self.assertEqual(status, 1, out)
        self.assertEqual(found(out), {f"tree commit {first[:12]}:3: attribution"}, out)
        self.assertIn("commit identity: Ada Tester <ada@example.com> (2)", out)

    def test_plant_a_committed_secret_under_an_unstaged_edit_is_found(self) -> None:
        self.put("notes.md", f"token '{TOKEN}'")
        git(self.root, "init", "-q")
        first = self.commit("Add", "notes.md")
        self.put("notes.md", "Clean now.")
        status, out = self.scan()
        self.assertEqual(status, 1, out)
        self.assertEqual(found(out), {f"tree history {first[:12]}:notes.md:1: credential"}, out)
        self.assertNotIn(TOKEN, out)

    def test_plant_a_name_in_a_renamed_path_is_found_in_history(self) -> None:
        self.put("zorblat/quimby-notes.md", "Fine.")
        git(self.root, "init", "-q")
        first = self.commit("Add", "zorblat/quimby-notes.md")
        git(self.root, "mv", "zorblat/quimby-notes.md", "notes.md")
        self.commit("Rename", "notes.md")
        status, out = self.scan("--names", str(self.names("Quimby")))
        self.assertEqual(status, 1, out)
        expected = {f"tree history {first[:12]}:zorblat/quimby-notes.md:0: private_name"}
        self.assertEqual(found(out), expected, out)
        self.assertIn("earlier file versions read: 0", out)

    def test_plant_roots_sharing_a_folder_name_are_told_apart(self) -> None:
        other = Path(self.scratch.name) / "second" / "tree"
        other.mkdir(parents=True)
        (other / "a.md").write_text("[gone](missing.md)\n", encoding="utf-8")
        self.put("a.md", "[gone](missing.md)")
        status, out = self.scan(roots=(self.root, other))
        self.assertEqual(status, 1, out)
        expected = {"tree[1]/a.md:1: broken_link", "tree[2]/a.md:1: broken_link"}
        self.assertEqual(found(out), expected, out)

    def test_plant_a_link_is_read_as_the_path_it_holds_never_followed(self) -> None:
        (Path(self.scratch.name) / "outside.txt").write_text("zorblat\n", encoding="utf-8")
        self.put("ok.md", "Fine.")
        (self.root / "out.txt").symlink_to("../outside.txt")
        (self.root / "home.txt").symlink_to(f"{HOME}alice/x.txt")
        (self.root / "folder").symlink_to("..")
        names = str(self.names("zorblat"))
        expected = {"tree/home.txt:1: machine_path"}
        status, out = self.scan("--names", names)
        self.assertEqual((status, found(out)), (1, expected), out)
        self.assertIn("in 4 file(s)", out)
        git(self.root, "init", "-q")
        self.commit("Add", "ok.md", "out.txt", "home.txt")
        status, out = self.scan("--names", names)
        self.assertEqual((status, found(out)), (1, expected), out)
        self.assertIn("earlier file versions read: 0", out)

    def test_plant_a_credential_in_a_link_is_redacted_everywhere(self) -> None:
        self.put("a.md", f"[gone](missing-{TOKEN}.md) and [out](https://example.org/?t={TOKEN})")
        report = Path(self.scratch.name) / "report.json"
        status, out = self.scan("--json", str(report))
        expected = {"tree/a.md:1: broken_link", "tree/a.md:1: credential"}
        self.assertEqual((status, found(out)), (1, expected), out)
        self.assertIn("missing-ghp_...(credential).md", out)
        self.assertNotIn(TOKEN, out)
        self.assertNotIn(TOKEN, report.read_text("utf-8"))

    def test_plant_a_partial_clone_is_unreadable_and_nothing_is_fetched(self) -> None:
        self.put("old.md", "Old.")
        git(self.root, "init", "-q")
        self.commit("Add", "old.md")
        old = git(self.root, "rev-parse", "HEAD:old.md")
        self.put("old.md", "New.")
        self.commit("Edit", "old.md")
        git(self.root, "config", "uploadpack.allowFilter", "true")
        clone = Path(self.scratch.name) / "clone"
        git(self.root, "clone", "-q", "--filter=blob:none", self.root.as_uri(), str(clone))
        self.root = clone
        status, out = self.scan()
        self.assertEqual(status, 2, out)
        self.assertIn("publication: unreadable:", out)
        absent = subprocess.run(
            ["git", "-C", str(clone), "cat-file", "-e", old],
            env={**git_env(), "GIT_NO_LAZY_FETCH": "1"},
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(absent.returncode, 0, "the scan fetched a missing blob")

    def test_plant_unreadable_inputs_exit_2_naming_them(self) -> None:
        missing = Path(self.scratch.name) / "absent.txt"
        status, out = self.scan("--names", str(missing))
        self.assertEqual(status, 2, out)
        self.assertIn(f"publication: unreadable: {missing}", out)
        self.root.rmdir()
        status, out = self.scan()
        self.assertEqual(status, 2, out)
        self.assertIn("not a folder", out)


if __name__ == "__main__":
    unittest.main()
