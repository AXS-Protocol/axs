"""Refuse inline suppressions in src/ and tools/ beyond the listed ones still to remove."""

from __future__ import annotations

import io
import re
import sys
import tokenize
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDERS = ("src", "tools")
SILENCER = re.compile(
    r"#\s*(?:noqa\b|type:\s*ignore\b|pragma:\s*no\s*cover\b|nosec\b|pylint:\s*disable"
    r"|fmt:\s*(?:off|skip)\b|(?:ruff|flake8):\s*noqa\b|mypy:|pyright:|pyre-)",
    re.IGNORECASE,
)

LISTED: Counter[tuple[str, str]] = Counter(
    {
        ("src/axs/store.py", "# noqa: S608"): 5,
    }
)


def silencers(path: Path) -> list[tuple[int, str]]:
    """(line, comment) for every comment in a Python file that silences a checker."""
    try:
        tokens = list(tokenize.tokenize(io.BytesIO(path.read_bytes()).readline))
    except (SyntaxError, tokenize.TokenError) as error:
        raise ValueError(f"{path}: {error}") from error
    return [
        (token.start[0], token.string.strip())
        for token in tokens
        if token.type == tokenize.COMMENT and SILENCER.search(token.string)
    ]


def findings(root: Path) -> list[str]:
    """Every unlisted suppression, and every listed one that is gone."""
    seen: Counter[tuple[str, str]] = Counter()
    lines: dict[tuple[str, str], list[int]] = {}
    for folder in FOLDERS:
        for path in sorted((root / folder).rglob("*.py")):
            relative = path.relative_to(root).as_posix()
            for number, comment in silencers(path):
                key = (relative, comment)
                seen[key] += 1
                lines.setdefault(key, []).append(number)
    found = []
    for key, count in sorted(seen.items()):
        extra = count - LISTED.get(key, 0)
        if extra > 0:
            where = ", ".join(str(n) for n in lines[key])
            found.append(
                f"{key[0]}: {extra} unlisted suppression(s) '{key[1]}' (lines {where}); "
                "fix the code, or turn the rule off in pyproject.toml with its reason"
            )
    for key, count in sorted(LISTED.items()):
        if seen.get(key, 0) < count:
            found.append(
                f"{key[0]}: '{key[1]}' is listed {count} time(s) but found {seen.get(key, 0)}; "
                "shrink LISTED in tools/ci/suppressions.py"
            )
    return found


def main(argv: list[str] | None = None) -> int:
    """Check the tree and return the exit status."""
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]) if args else ROOT
    try:
        found = findings(root)
    except (OSError, ValueError) as error:
        print(f"suppressions: cannot read the tree: {error}", file=sys.stderr)
        return 2
    for line in found:
        print(line)
    print(f"suppressions: {sum(LISTED.values())} listed, {len(found)} finding(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
