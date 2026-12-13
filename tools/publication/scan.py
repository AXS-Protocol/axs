"""Publication scan: what a repository, wiki or site would show the public that it should not.

python -I -B tools/publication/scan.py [--names FILE] [--machine] [--private-repo NAME]
    [--json FILE] ROOT...

Lists machine paths, private names and addresses, credentials, attribution lines, references to
private repositories and broken links, each with file and line. A ROOT that is a git work tree is
read as it would be published: its tracked files, the message and identities of every commit
reachable from any of its refs, and every earlier file version and path those commits hold. Exit 0
when nothing is found, 1 when something is, 2 when a root or the names file cannot be read.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import unquote

SKIP_DIRS = frozenset(
    {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".ruff_cache"}
    | {".pytest_cache", ".cache", "build", "dist"}
)
PLACEHOLDERS = frozenset({"you", "user", "username", "name", "me", "runner", "example", "USER"})
HOMES = re.compile(r"(?:/Users/|/home/|\b[A-Za-z]:\\Users\\)([<${%~]?[A-Za-z0-9._-]+)")
SCRATCH = re.compile(r"/private/(?:var|tmp)/\S*|/var/" + r"folders/\S*|file:" + r"//\S+")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")
EXAMPLE_DOMAIN = re.compile(r"(?:^|\.)(?:example\.(?:com|org|net)|example|invalid|test|localhost)$")
PRIVATE_IP = re.compile(
    r"(?<!\d)(?<!\d\.)(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}"
    r"|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2})(?!\.?\d)"
)
CREDENTIALS = {
    "GitHub token": r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})",
    "GitLab token": r"\bglpat-[A-Za-z0-9_-]{20,}",
    "Anthropic key": r"\bsk-ant-[A-Za-z0-9_-]{20,}",
    "OpenAI key": r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}",
    "AWS key id": r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9-]{10,}",
    "PyPI token": r"\bpypi-[A-Za-z0-9_-]{50,}",
    "npm token": r"\bnpm_[A-Za-z0-9]{36}\b",
    "private key": "-----BEGIN [A-Z ]*PRIVATE " + "KEY-----",
    "assigned secret": r"(?i)\b(?:api[_-]?key|secret|token|passw(?:or)?d)\b[\"']?\s*[:=]\s*"
    r"[\"'][^\"'\s]{12,}[\"']",
}
CREDENTIAL = {kind: re.compile(pattern) for kind, pattern in CREDENTIALS.items()}
ATTRIBUTION = re.compile(
    "|".join(
        [
            "co-" + "authored-by",
            "generated " + r"(?:with|by) \[?(?:claude|chatgpt|codex|copilot|gemini|an? ai\b|ai\b)",
            "claude-" + "session",
            r"created by (?:claude|an? ai\b)",
            r"with the help of (?:claude|chatgpt|codex|an? ai\b|ai\b)",
            "noreply@" + "anthropic",
            "\U0001f916",
        ]
    ),
    re.IGNORECASE,
)
ASSISTANT = re.compile(r"claude|anthropic|openai|chatgpt|codex|copilot|\[bot\]", re.IGNORECASE)
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
MD_LINK = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+[\"'][^\"']*[\"'])?\s*\)")
MD_REFERENCE = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s|$)")
HTML_LINK = re.compile(r"""\b(?:href|src)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
HTML_ID = re.compile(r"""\b(?:id|name)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
FENCE = re.compile(r"^\s{0,3}(```|~~~)")
TEMPLATED = ("{{", "{%", "${")
PERSON = re.compile(r"^(author|committer) (.*) <([^>]*)> \d+ [+-]\d{4}$")
TAGGER = re.compile(r"^tagger (.*) <([^>]*)> \d+ [+-]\d{4}$")


@dataclass(frozen=True, order=True)
class Finding:
    where: str
    line: int
    kind: str
    detail: str


@dataclass
class Root:
    path: Path
    label: str
    files: dict[str, Path] = field(default_factory=dict)
    texts: dict[str, list[str]] = field(default_factory=dict)
    unread: list[str] = field(default_factory=list)
    folders: set[str] = field(default_factory=set)
    blobs: set[str] = field(default_factory=set)
    git: bool = False


@dataclass
class Scan:
    findings: set[Finding] = field(default_factory=set)
    external: list[dict[str, object]] = field(default_factory=list)
    identities: Counter[str] = field(default_factory=Counter)
    taggers: Counter[str] = field(default_factory=Counter)
    commits: int = 0
    versions: int = 0
    versions_unread: int = 0
    refs: int | None = None


class UnreadableError(Exception):
    """A root or the names file cannot be read."""


def git_command() -> str:
    """The git program, by its full path."""
    found = shutil.which("git")
    if found is None:
        raise UnreadableError("git is not on PATH")
    return found


def git_bytes(root: Path, *args: str, given: bytes | None = None) -> bytes:
    """The output of one git command run in the root, fed the given bytes."""
    done = subprocess.run(
        [git_command(), "-C", str(root), *args],
        input=given,
        capture_output=True,
        check=False,
        timeout=600,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
    )
    if done.returncode != 0:
        raise UnreadableError(
            f"{root}: git {args[0]} failed: {done.stderr.decode(errors='replace')}"
        )
    return done.stdout


def git(root: Path, *args: str) -> str:
    """The output of one git command run in the root, as text."""
    return git_bytes(root, *args).decode("utf-8", errors="replace")


def listed(root: Path) -> tuple[list[str], bool]:
    """The files the root would publish, relative and in POSIX form, and whether it is git."""
    if (root / ".git").exists():
        return sorted(p for p in git(root, "ls-files", "-z").split("\0") if p), True
    found = []
    for folder, dirs, files in os.walk(root):
        here = Path(folder).relative_to(root)
        links = [d for d in dirs if (Path(folder) / d).is_symlink()]
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and d not in links)
        found += [(here / name).as_posix() for name in files + links]
    return sorted(found), False


def blob_id(algorithm: str, data: bytes) -> str:
    """The id git gives these bytes as a blob, in the root's object format."""
    return hashlib.new(algorithm, b"blob %d\0" % len(data) + data).hexdigest()


def read_root(given: Path, label: str) -> Root:
    """The root with every file it publishes, and the text of each that is UTF-8 text.

    A symbolic link is read as the path it holds, which is what git stores and publishes.
    """
    if not given.is_dir():
        raise UnreadableError(f"{given}: not a folder")
    root = Root(path=given, label=label)
    names, root.git = listed(given)
    algorithm = git(given, "rev-parse", "--show-object-format").strip() if root.git else ""
    root.folders = {"/".join(n.split("/")[:k]) for n in names for k in range(1, n.count("/") + 1)}
    for name in names:
        path = given / name
        root.files[name] = path
        try:
            data = os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
        except OSError:
            root.unread.append(name)
            continue
        if root.git:
            root.blobs.add(blob_id(algorithm, data))
        if b"\0" in data[:8192]:
            root.unread.append(name)
            continue
        try:
            root.texts[name] = data.decode("utf-8").split("\n")
        except UnicodeDecodeError:
            root.unread.append(name)
    return root


Terms = list[tuple[str, re.Pattern[str]]]


def term(text: str) -> tuple[str, re.Pattern[str]]:
    """A private name or address with its whole-word, case-blind pattern."""
    return text, re.compile(rf"(?<![A-Za-z0-9]){re.escape(text)}(?![A-Za-z0-9])", re.IGNORECASE)


def private_terms(names: Path | None, machine: bool) -> list[str]:
    """The private names: from the file, one per line, and this machine's when asked."""
    found: list[str] = []
    if names is not None:
        try:
            lines = names.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError) as error:
            raise UnreadableError(f"{names}: {error}") from error
        found += [s.strip() for s in lines if s.strip() and not s.strip().startswith("#")]
    if machine:
        host = socket.gethostname()
        found += [getpass.getuser(), host, host.split(".")[0], str(Path.home())]
    return sorted({t for t in found if len(t) > 1})


def path_findings(line: str) -> list[tuple[str, str]]:
    """Machine paths in one line."""
    found = []
    for match in HOMES.finditer(line):
        user = match.group(1)
        if user not in PLACEHOLDERS and not user.startswith(("<", "$", "{", "%", "~")):
            found.append(("machine_path", match.group(0)))
    found += [("machine_path", m.group(0)) for m in SCRATCH.finditer(line)]
    return found


def address_findings(line: str) -> list[tuple[str, str]]:
    """E-mail addresses outside the example domains, and private network addresses."""
    found = []
    for match in EMAIL.finditer(line):
        local, domain = match.group(0).rsplit("@", 1)
        if local != "git" and not EXAMPLE_DOMAIN.search(domain.lower()):
            found.append(("address", match.group(0)))
    found += [("address", m.group(0)) for m in PRIVATE_IP.finditer(line)]
    return found


def redacted(text: str) -> str:
    """The text with each credential cut to its first four characters."""
    for pattern in CREDENTIAL.values():
        text = pattern.sub(lambda m: f"{m.group(0)[:4]}...(credential)", text)
    return text


def line_findings(line: str, terms: Terms, repositories: Terms) -> list[tuple[str, str]]:
    """Every finding of one line of text, as (kind, detail), credentials redacted."""
    found = path_findings(line) + address_findings(line)
    found += [("private_name", text) for text, pattern in terms if pattern.search(line)]
    found += [
        ("private_repository", text) for text, pattern in repositories if pattern.search(line)
    ]
    for kind, pattern in CREDENTIAL.items():
        if match := pattern.search(line):
            found.append(("credential", f"{kind}, starting {match.group(0)[:4]!r}"))
    if match := ATTRIBUTION.search(line):
        found.append(("attribution", match.group(0)))
    return found


def add(scan: Scan, where: str, number: int, found: list[tuple[str, str]]) -> None:
    """Record the findings of one place."""
    scan.findings.update(Finding(where, number, kind, redacted(detail)) for kind, detail in found)


def slug(heading: str, seen: Counter[str]) -> str:
    """The anchor GitHub gives a Markdown heading, numbered when it repeats."""
    text = re.sub(r"<[^>]+>|[`*_~]|\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
    base = re.sub(r"[^\w\- ]", "", text).replace(" ", "-")
    count = seen[base]
    seen[base] += 1
    return base if count == 0 else f"{base}-{count}"


def anchors(name: str, lines: list[str]) -> set[str]:
    """The anchors a Markdown or HTML file offers."""
    found = {m.group(1) for line in lines for m in HTML_ID.finditer(line)}
    if name.endswith(".md"):
        seen: Counter[str] = Counter()
        fenced = False
        for line in lines:
            if FENCE.match(line):
                fenced = not fenced
            elif not fenced and (heading := HEADING.match(line)):
                found.add(slug(heading.group(1), seen))
    return found


def targets(name: str, lines: list[str]) -> list[tuple[int, str]]:
    """Each link target in a Markdown or HTML file with its line, code blocks skipped."""
    found = []
    fenced = False
    for number, line in enumerate(lines, start=1):
        if name.endswith(".md") and FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        text = line
        if name.endswith(".md"):
            text = re.sub(r"`[^`]*`", "", line)
            found += [(number, m.group(1)) for m in MD_LINK.finditer(text)]
            found += [(number, m.group(1)) for m in MD_REFERENCE.finditer(text)]
        found += [(number, m.group(1)) for m in HTML_LINK.finditer(text)]
    return found


def resolve(root: Root, name: str, target: str) -> tuple[str | None, str]:
    """The published path a relative link names, or None when it names none, and its anchor."""
    address, _, anchor = target.partition("#")
    address = unquote(address.split("?")[0])
    if not address:
        return name, anchor
    base = Path("/") if address.startswith("/") else Path("/", name).parent
    parts: list[str] = []
    for part in (base / address).parts[1:]:
        if part == "..":
            if not parts:
                return None, anchor
            parts.pop()
        elif part != ".":
            parts.append(part)
    path = "/".join(parts)
    if path in root.files or path in root.folders or not path:
        return path, anchor
    return None, anchor


def link_findings(root: Root, scan: Scan) -> None:
    """Broken relative links and anchors; external links listed, never fetched."""
    offered: dict[str, set[str]] = {}
    for name, lines in sorted(root.texts.items()):
        if not name.endswith((".md", ".html", ".htm")):
            continue
        for number, target in targets(name, lines):
            where = f"{root.label}/{name}"
            if any(mark in target for mark in TEMPLATED):
                continue
            if SCHEME.match(target):
                if target.lower().startswith(("http://", "https://")):
                    scan.external.append({"where": where, "line": number, "url": redacted(target)})
                continue
            path, anchor = resolve(root, name, target)
            if path is None:
                scan.findings.add(Finding(where, number, "broken_link", redacted(target)))
                continue
            if not anchor or re.fullmatch(r"L\d+(?:-L\d+)?", anchor) or path not in root.texts:
                continue
            if not path.endswith((".md", ".html", ".htm")):
                continue
            if path not in offered:
                offered[path] = anchors(path, root.texts[path])
            if anchor not in offered[path]:
                scan.findings.add(Finding(where, number, "broken_link", redacted(target)))


def contents(root: Root, ids: list[str]) -> dict[str, bytes]:
    """The bytes of each object, read in one batch; a missing object makes the root unreadable."""
    out = git_bytes(root.path, "cat-file", "--batch", given="".join(f"{i}\n" for i in ids).encode())
    found: dict[str, bytes] = {}
    at = 0
    while at < len(out):
        end = out.index(b"\n", at)
        header = out[at:end].decode(errors="replace").split(" ")
        if len(header) != 3:
            raise UnreadableError(f"{root.path}: object {' '.join(header)}")
        start = end + 1
        found[header[0]] = out[start : start + int(header[2])]
        at = start + int(header[2]) + 1
    return found


def people(head: str) -> dict[str, str]:
    """The author and committer named in a raw commit's headers."""
    found = {}
    for line in head.split("\n"):
        if match := PERSON.match(line):
            found[match.group(1)] = f"{match.group(2)} <{match.group(3)}>"
    return found


def history(root: Root, scan: Scan, terms: Terms, private: Terms) -> None:
    """Every commit's message, and any assistant identity, of a git root, from the raw commits."""
    ids = git(root.path, "rev-list", "--all").split()
    for sha, data in sorted(contents(root, ids).items()):
        head, _, message = data.decode("utf-8", errors="replace").partition("\n\n")
        named = people(head)
        if set(named) != {"author", "committer"}:
            raise UnreadableError(f"{root.path}: commit {sha} has no author or committer")
        scan.commits += 1
        where = f"{root.label} commit {sha[:12]}"
        for role in ("author", "committer"):
            scan.identities[named[role]] += 1
            if ASSISTANT.search(named[role]):
                scan.findings.add(Finding(where, 0, "attribution", f"{role} {named[role]}"))
        for number, line in enumerate(message.rstrip("\n").split("\n"), start=1):
            add(scan, where, number, line_findings(line, terms, private))


def of_type(root: Root, ids: dict[str, str] | list[str], kind: str) -> set[str]:
    """The given objects that are of the kind: --objects listings also name tag objects."""
    if not ids:
        return set()
    out = git_bytes(
        root.path,
        "cat-file",
        "--batch-check=%(objectname) %(objecttype)",
        given="".join(f"{i}\n" for i in ids).encode(),
    ).decode(errors="replace")
    return {line.split(" ")[0] for line in out.splitlines() if line.endswith(f" {kind}")}


def tags(root: Root, scan: Scan, terms: Terms, private: Terms) -> None:
    """Every annotated tag's name, message and tagger, from the raw tag objects."""
    refs = git(root.path, "for-each-ref", "--format=%(objectname)", "refs/tags").split()
    for sha, data in sorted(contents(root, sorted(of_type(root, refs, "tag"))).items()):
        head, _, message = data.decode("utf-8", errors="replace").partition("\n\n")
        where = f"{root.label} tag {sha[:12]}"
        tagger = None
        for number, line in enumerate(head.split("\n"), start=1):
            if match := TAGGER.match(line):
                tagger = f"{match.group(1)} <{match.group(2)}>"
            elif line.startswith("tag "):
                add(scan, where, number, line_findings(line[4:], terms, private))
        if tagger is None:
            raise UnreadableError(f"{root.path}: tag {sha} has no tagger")
        scan.taggers[tagger] += 1
        if ASSISTANT.search(tagger):
            scan.findings.add(Finding(where, 0, "attribution", f"tagger {tagger}"))
        for number, line in enumerate(message.rstrip("\n").split("\n"), start=1):
            add(scan, f"{where} message", number, line_findings(line, terms, private))


def ref_names(listing: Path, scan: Scan, terms: Terms, private: Terms) -> None:
    """Every ref name a remote lists (git ls-remote output, or one name per line), as a name."""
    try:
        lines = listing.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise UnreadableError(f"{listing}: {error}") from error
    names = {line.split("\t")[-1].strip().removesuffix("^{}") for line in lines}
    names.discard("")
    if not names:
        raise UnreadableError(f"{listing}: no ref names")
    scan.refs = len(names)
    for name in sorted(names):
        add(scan, f"ref:{name}", 0, line_findings(name, terms, private))


def introduced(root: Root, sha: str) -> str:
    """The first commit, oldest first, that holds the object."""
    commits = git(root.path, "log", "--all", "--format=%H", f"--find-object={sha}").split()
    return commits[-1][:12] if commits else sha[:12]


def entries(tree: bytes, width: int) -> list[str]:
    """The names a raw tree object holds."""
    names = []
    at = 0
    while at < len(tree):
        space = tree.index(b" ", at)
        end = tree.index(b"\0", space)
        names.append(tree[space + 1 : end].decode("utf-8", errors="replace"))
        at = end + 1 + width
    return names


def earlier_paths(root: Root, scan: Scan, terms: Terms, private: Terms) -> None:
    """Every path a ref reaches that the tree does not hold now, checked as a name."""
    commits = set(git(root.path, "rev-list", "--all").split())
    listing = git(root.path, "rev-list", "--all", "--objects", "--filter=object:type=tree")
    trees: dict[str, str] = {}
    for line in listing.splitlines():
        sha, _, name = line.partition(" ")
        if sha not in commits:
            trees.setdefault(sha, name)
    kept = of_type(root, trees, "tree")
    trees = {sha: name for sha, name in trees.items() if sha in kept}
    if not trees:
        return
    width = len(next(iter(trees))) // 2
    seen = set(root.files) | root.folders
    for sha, data in sorted(contents(root, sorted(trees)).items()):
        for entry in entries(data, width):
            name = f"{trees[sha]}/{entry}" if trees[sha] else entry
            if name in seen:
                continue
            seen.add(name)
            if found := line_findings(name, terms, private):
                add(scan, f"{root.label} history {introduced(root, sha)}:{name}", 0, found)


def earlier_versions(root: Root, scan: Scan, terms: Terms, private: Terms) -> None:
    """Every file version any ref reaches that the scan did not read in the tree, line by line."""
    listing = git(root.path, "rev-list", "--all", "--objects", "--filter=object:type=blob")
    paths: dict[str, str] = {}
    for line in listing.splitlines():
        sha, _, name = line.partition(" ")
        if name and sha not in root.blobs:
            paths.setdefault(sha, name)
    kept = of_type(root, paths, "blob")
    paths = {sha: name for sha, name in paths.items() if sha in kept}
    if not paths:
        return
    for sha, data in contents(root, sorted(paths)).items():
        scan.versions += 1
        try:
            text = data.decode("utf-8") if b"\0" not in data[:8192] else None
        except UnicodeDecodeError:
            text = None
        if text is None:
            scan.versions_unread += 1
            continue
        found = [
            (number, line_findings(line, terms, private))
            for number, line in enumerate(text.split("\n"), start=1)
        ]
        if not any(f for _, f in found):
            continue
        where = f"{root.label} history {introduced(root, sha)}:{paths[sha]}"
        for number, lines in found:
            add(scan, where, number, lines)


def scan_root(root: Root, scan: Scan, terms: Terms, private: Terms) -> None:
    """Every finding of one root: file names, file lines, links and, for git, its history."""
    for name in root.files:
        add(scan, f"{root.label}/{name}", 0, line_findings(name, terms, private))
    for name, lines in root.texts.items():
        for number, line in enumerate(lines, start=1):
            add(scan, f"{root.label}/{name}", number, line_findings(line, terms, private))
    link_findings(root, scan)
    if root.git:
        history(root, scan, terms, private)
        tags(root, scan, terms, private)
        earlier_versions(root, scan, terms, private)
        earlier_paths(root, scan, terms, private)


def summary(roots: list[Root], scan: Scan) -> list[str]:
    """The closing lines: totals, kinds, links not fetched, files not read, identities."""
    kinds = Counter(f.kind for f in scan.findings)
    files = sum(len(r.files) for r in roots)
    lines = [
        f"publication: {len(scan.findings)} finding(s) in {files} file(s) and {scan.commits} "
        f"commit(s) under {len(roots)} root(s)",
        "by kind: " + (", ".join(f"{k} {n}" for k, n in sorted(kinds.items())) or "none"),
        f"external links listed, not fetched: {len(scan.external)}",
        f"files not read as UTF-8 text: {sum(len(r.unread) for r in roots)}",
        f"earlier file versions read: {scan.versions - scan.versions_unread} "
        f"(not text: {scan.versions_unread})",
    ]
    lines += [f"commit identity: {who} ({n})" for who, n in sorted(scan.identities.items())]
    lines += [f"tag identity: {who} ({n})" for who, n in sorted(scan.taggers.items())]
    if scan.refs is not None:
        lines.append(f"ref names read: {scan.refs}")
    return lines


def labels(paths: list[Path]) -> list[str]:
    """Each root's name in the report; roots sharing a folder name are numbered in order."""
    names = [p.resolve().name for p in paths]
    count = Counter(names)
    seen: Counter[str] = Counter()
    found = []
    for name in names:
        seen[name] += 1
        found.append(f"{name}[{seen[name]}]" if count[name] > 1 else name)
    return found


def main(argv: list[str] | None = None) -> int:
    """Print every finding, one per line, then the summary; return the exit status."""
    parser = argparse.ArgumentParser(prog="publication", description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path)
    parser.add_argument("--names", type=Path, help="private names and addresses, one per line")
    parser.add_argument("--machine", action="store_true", help="add this machine's user and host")
    parser.add_argument("--private-repo", action="append", default=[], help="a private repository")
    parser.add_argument("--json", type=Path, help="also write the findings as JSON to this file")
    parser.add_argument("--refs", type=Path, help="git ls-remote output; every ref name is read")
    args = parser.parse_args(argv)
    try:
        terms = [term(t) for t in private_terms(args.names, args.machine)]
        private = [term(r) for r in sorted(set(args.private_repo))]
        roots = [
            read_root(r, label) for r, label in zip(args.roots, labels(args.roots), strict=True)
        ]
        scan = Scan()
        for root in roots:
            scan_root(root, scan, terms, private)
        if args.refs is not None:
            ref_names(args.refs, scan, terms, private)
    except UnreadableError as error:
        print(f"publication: unreadable: {error}", file=sys.stderr)
        return 2
    for f in sorted(scan.findings):
        print(f"{f.where}:{f.line}: {f.kind}: {f.detail}")
    for line in summary(roots, scan):
        print(line)
    if args.json is not None:
        document = {
            "findings": [asdict(f) for f in sorted(scan.findings)],
            "external_links": scan.external,
            "unread": [f"{r.label}/{n}" for r in roots for n in r.unread],
            "identities": dict(sorted(scan.identities.items())),
            "taggers": dict(sorted(scan.taggers.items())),
            "commits": scan.commits,
            "earlier_versions": scan.versions,
            "ref_names": scan.refs,
        }
        args.json.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", "utf-8")
    return 1 if scan.findings else 0


if __name__ == "__main__":
    sys.exit(main())
