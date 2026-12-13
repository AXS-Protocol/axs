"""Plumbing for the tests of the CI tools: run a tool as CI runs it, in a child process."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "tools" / "ci"
CONTRIBUTOR = ("Contributor", "contributor@example.org")


def tool(name: str, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run tools/ci/<name>.py with -I -B, as the workflow does."""
    return subprocess.run(
        [sys.executable, "-I", "-B", str(TOOLS / f"{name}.py"), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd or REPO,
        timeout=120,
    )


def git_env(
    author: tuple[str, str] = CONTRIBUTOR, committer: tuple[str, str] = CONTRIBUTOR
) -> dict[str, str]:
    """An environment for git that reads no user configuration and fixes both identities."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME=author[0],
        GIT_AUTHOR_EMAIL=author[1],
        GIT_COMMITTER_NAME=committer[0],
        GIT_COMMITTER_EMAIL=committer[1],
    )
    return env


def git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    """Run git in a scratch repository and return its output."""
    done = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "init.defaultBranch=main", *args],
        cwd=repo,
        env=env or git_env(),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()
