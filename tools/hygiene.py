"""Repository hygiene: retired vocabulary, machine paths, attribution lines, white space.

Run from the repository root: python tools/hygiene.py
Exit status 0 when clean, 1 with one line per finding otherwise.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".json",
    ".toml",
    ".yml",
    ".yaml",
    ".txt",
    ".cfg",
    ".sh",
}
SKIP_DIRS = {
    ".git",
    ".cache",
    ".local",
    ".venv",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    "build",
    "axs_protocol.egg-info",
    "dist",
}

RETIRED = re.compile(
    r"\b(mailbox(es)?|inbox(es)?|outbox(es)?|envelopes?|doorbells?|acknowledg\w*|ack(s|ed)?"
    r"|symbionts?|symbiosis|asp)\b",
    re.IGNORECASE,
)
RETIRED_ALLOWED = {"tools/hygiene.py"}

MACHINE_PATH = re.compile(r"(/Users/|/home/)[A-Za-z0-9._-]+/")
ATTRIBUTION = re.compile(r"(co-authored-by|generated with|claude-session)", re.IGNORECASE)
ATTRIBUTION_ALLOWED = {"tools/hygiene.py"}


def tracked_text_files() -> list[Path]:
    """Every text file under the root, outside the skipped folders."""
    found = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            continue
        found.append(path)
    return found


def findings_for(path: Path) -> list[str]:
    """The hygiene findings of one file, one line each."""
    relative = path.relative_to(ROOT).as_posix()
    found = []
    text = path.read_text(encoding="utf-8")
    if text and not text.endswith("\n"):
        found.append(f"{relative}: no newline at the end of the file")
    for number, line in enumerate(text.split("\n"), start=1):
        where = f"{relative}:{number}"
        if line != line.rstrip():
            found.append(f"{where}: trailing white space")
        if "\t" in line and path.suffix in {".py", ".md", ".json", ".toml"}:
            found.append(f"{where}: tab character")
        if relative not in RETIRED_ALLOWED and (match := RETIRED.search(line)):
            found.append(f"{where}: retired word '{match.group(0)}'")
        if MACHINE_PATH.search(line):
            found.append(f"{where}: path of one machine")
        if relative not in ATTRIBUTION_ALLOWED and ATTRIBUTION.search(line):
            found.append(f"{where}: attribution line")
    return found


def vocabulary_copies() -> list[str]:
    """The packaged vocabulary must be the specification's, byte for byte."""
    spec = ROOT / "spec" / "vocabulary.json"
    packaged = ROOT / "src" / "axs" / "vocabulary.json"
    if packaged.exists() and packaged.read_bytes() != spec.read_bytes():
        return ["src/axs/vocabulary.json: differs from spec/vocabulary.json"]
    return []


def main() -> int:
    """Print every finding and return the exit status."""
    found = vocabulary_copies()
    for path in tracked_text_files():
        found.extend(findings_for(path))
    for line in found:
        print(line)
    print(f"hygiene: {len(found)} finding(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
