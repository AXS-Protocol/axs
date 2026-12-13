"""Check that every commit of a range is linear, attributed and clean."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

HOST = ("GitHub", "noreply@github.com")
ATOM = r"[\w!#$%&'*+/=?^`{|}~-]+"
LABEL = r"[^\W_](?:[^\W_]|-(?=[^\W_]|-))*"
EMAIL_ADDRESS = re.compile(rf"{ATOM}(?:\.{ATOM})*@{LABEL}(?:\.{LABEL})+")
AUTOMATION = re.compile(
    r"\[bot\]|(?:^|[\s+._-])(?:bot|agent|assistant|dependabot|copilot|chatgpt|codex|claude[ -]code)"
    r"(?:$|[\s+._-])|(?:agent[._-]?noreply|noreply[._-]?agent)",
    re.IGNORECASE,
)


def identity_issue(name: str, email: str) -> str | None:
    """Check the two identity fields recorded by Git, without resolving an account."""
    if (
        not name.strip()
        or not name.isprintable()
        or not email.isprintable()
        or not EMAIL_ADDRESS.fullmatch(email)
    ):
        return "is malformed"
    if name.casefold() == HOST[0].casefold() or email.casefold() == HOST[1]:
        return "identifies the host"
    local, domain = email.casefold().split("@")
    if AUTOMATION.search(name) or AUTOMATION.search(local):
        return "identifies automation"
    if local in {"noreply", "no-reply"} and (
        domain in {"anthropic.com", "openai.com"}
        or AUTOMATION.search(domain)
        or "agent" in domain.split(".")
    ):
        return "identifies automation"
    return None


ATTRIBUTION = re.compile(
    r"co[-\s]?authored[-\s]?by\s*:|generated\s+with\s|claude[-\s]session\s*:"
    r"|noreply@anthropic\.com|\U0001f916",
    re.IGNORECASE,
)
MACHINE_PATH = re.compile(
    r"/(?:Users|home)/[A-Za-z0-9._-]+/|/private/(?:tmp|var/folders)/|/var/folder[s]/"
    r"|/tmp/[^/\s]+-[0-9]+/"
)
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
SEP = "\x00"


@dataclass(frozen=True)
class Commit:
    """What the gate reads of one commit."""

    sha: str
    parents: tuple[str, ...]
    author: tuple[str, str]
    committer: tuple[str, str]
    message: str
    trailers: str


def git(*args: str) -> str:
    """Run git and return its standard output; raise on failure."""
    program = shutil.which("git")
    if program is None:
        raise RuntimeError("git is not on PATH")
    done = subprocess.run([program, *args], capture_output=True, check=False)
    if done.returncode != 0:
        raise RuntimeError(done.stderr.decode("utf-8", "replace").strip() or "git failed")
    return done.stdout.decode("utf-8", "replace")


def commits(selector: list[str]) -> list[Commit]:
    """The commits a range or a single commit names, oldest first."""
    shas = git("rev-list", "--reverse", *selector).split()
    found = []
    for sha in shas:
        fields = "%x00".join(["%H", "%P", "%an", "%ae", "%cn", "%ce", "%(trailers:only)", "%B"])
        raw = git("show", "-s", f"--format={fields}", sha)
        sha_, parents, an, ae, cn, ce, trailers, message = raw.split(SEP, 7)
        found.append(Commit(sha_, tuple(parents.split()), (an, ae), (cn, ce), message, trailers))
    return found


def added_lines(commit: Commit) -> list[tuple[str, str]]:
    """(file, line) for every line the commit adds against its first parent."""
    base = commit.parents[0] if commit.parents else EMPTY_TREE
    diff = git("diff", "--no-color", "--no-ext-diff", "--unified=0", base, commit.sha)
    found, current, in_hunk = [], "", False
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            in_hunk = False
        elif line.startswith("@@ "):
            in_hunk = True
        elif in_hunk and line.startswith("+"):
            found.append((current, line[1:]))
        elif not in_hunk and line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else line[4:]
    return found


def findings(commit: Commit, *, merged: bool) -> list[str]:
    """Every finding of one commit, one line each."""
    short = commit.sha[:12]
    found = []
    if len(commit.parents) > 1:
        found.append(f"{short}: merge commit; the history of main is linear")
    for role, who in (("author", commit.author), ("committer", commit.committer)):
        if merged and role == "committer" and who == HOST:
            continue
        issue = identity_issue(*who)
        if issue:
            found.append(f"{short}: {role} identity {issue}")
    if commit.trailers.strip():
        found.append(f"{short}: message has a trailer")
    for number, line in enumerate(commit.message.split("\n"), start=1):
        if ATTRIBUTION.search(line):
            found.append(f"{short}: message line {number}: attribution")
        if MACHINE_PATH.search(line):
            found.append(f"{short}: message line {number}: path of one machine")
    for path, line in added_lines(commit):
        if MACHINE_PATH.search(line):
            found.append(f"{short}: {path}: adds a path of one machine")
    return found


def main(argv: list[str] | None = None) -> int:
    """Check the selected commits and return the exit status."""
    parser = argparse.ArgumentParser(description="The history gate.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--range", help="BASE..HEAD or a full commit ID and all its ancestors")
    group.add_argument("--commit", help="one commit")
    parser.add_argument("--merged", help="full commit ID of the verified main tip")
    args = parser.parse_args(argv)
    if args.merged is not None and not re.fullmatch(r"[0-9a-f]{40}", args.merged):
        parser.error("--merged requires a full commit ID")
    if (
        args.range is not None
        and not re.fullmatch(r"[0-9a-f]{40}", args.range)
        and (args.range.count("..") != 1 or "..." in args.range)
    ):
        print("history: --range must be BASE..HEAD or a full commit ID", file=sys.stderr)
        return 2
    selector = [args.range] if args.range is not None else ["-1", args.commit]
    try:
        selected = commits(selector)
        merged = set(git("rev-list", args.merged).split()) if args.merged else set()
    except RuntimeError as error:
        print(f"history: cannot read the commits: {error}", file=sys.stderr)
        return 2
    if not selected:
        print("history: the range holds no commits; nothing was assessed", file=sys.stderr)
        return 2
    found = [line for commit in selected for line in findings(commit, merged=commit.sha in merged)]
    for line in found:
        print(line)
    print(f"history: {len(selected)} commit(s), {len(found)} finding(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
