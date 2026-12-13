"""The claim tracer maps each factual claim in the launch documents to a
recorded run or a test, and lists claims with no backing.

A document can state a count the code has outgrown, or deny a run that was made, and nothing
notices while no sentence is tied to evidence. The tracer lists every claim that no test,
specification section or recorded run backs, before a first reader finds it:

    python -B -m tools.verify.claims DOC... --runs DIR [--ledger FILE]... [--page FILE] [--plant N]

DOC is a Markdown, HTML or SVG file, or a folder of them. An SVG illustration's title, description
and text elements are read as blocks so the illustrations can be checked alongside the text.
A sentence is a claim when it states a number, a bound, a quantifier or a guarantee (PATTERNS
below); code blocks and markup are not read. Each claim has an id, the first 12 hex digits of
the SHA-256 of its text with case and spacing folded, so the same sentence in two documents is
one claim.

The ledger (JSON) maps claim ids to their backing, kept beside the documents, never in them:

    {"claims": {"ID": {"text": "...", "backing": ["run:run-6/p1#G12", "test:tests/x.py::name"]},
                "ID": {"text": "...", "not_a_claim": "a definition of the text, section 2"}}}

Each author can keep a separate ledger. Pass --ledger once per file. The ledgers are merged,
and conflicting entries for the same id are refused. The site's specification page is the
generated normative text and is dismissed as a whole, so a ledger may also dismiss documents:

    {"documents": {"specification.html": {"not_a_claim": "generated normative text, 1-12"}}}

A document is named by its file name or by the end of its path. A claim is dismissed this way
only when every document it appears in is: a sentence the README shares with the specification
page still needs the README's own entry. An entry under "claims" takes precedence. --plant adds no
claims to a document dismissed as a whole, and its proof names those documents.

A backing is one of: `run:LIVE/PHASE` (a phase folder under DIR/LIVE/evidence/rounds holding
call files), with `#G<n>` the guarantee its judged page shows kept; `test:PATH::NAME` (a test
function in this repository); `row:NAME` (a row of the scenario judge); `report:PATH` (a file
under DIR); `spec:SECTION` (a heading of spec/AXS-1.md: spec:6.1, spec:A) and `vocab:KEY` (a value
in spec/vocabulary.json: vocab:limits.recipients), the two forms for claims
that summarise the normative text. test:, row:, spec: and vocab: resolve in the checkout the
tracer runs from, so run it from the traced head. A backing that does not resolve is broken.
`not_a_claim` dismisses a match with its written reason, and the page lists every dismissal.

--plant N copies the documents into a scratch folder, adds N unbacked claims to each and gives
one of them an unresolved run:, spec: and vocab: backing in the ledger, and requires every one
to be reported: the tracer's own proof.

Exit 0 when every claim is backed or dismissed, 1 when one is unbacked or broken, 2 when the
input is unusable or a planted claim went unreported.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import html.parser
import json
import re
import shutil
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SUFFIXES = (".md", ".html", ".htm", ".svg")
MARKUP_SUFFIXES = (".html", ".htm", ".svg")
# A factual sentence states a number (in digits or words), a bound, a quantifier, a negation of
# capability, or a status of testing. Each alternative is a word boundary match, case folded.
PATTERNS = re.compile(
    r"\d|\b(?:always|never|every|each|all|none|no|nothing|only|exactly|at most|at least|"
    r"within|cannot|can't|does not|do not|is not|guarantee[sd]?|promise[sd]?|durable|lost|"
    r"duplicat\w*|tested|exercised|measured|proven|passe[sd]|verified|recorded|run|runs|"
    r"one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|sixteen|twenty|hundred|"
    r"thousand|million|single|both|twice|half|first|second|third|last)\b",
    re.IGNORECASE,
)
FENCE = re.compile(r"^\s*(```|~~~)")
TABLE_RULE = re.compile(r":?-{3,}:?")
ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`*\"(\[])")
# Emphasis marks are stripped only at a word's edge: a page that names AXS_SESSION must not
# be read as "AXSSESSION", which stripping every underscore would make of it.
MARKUP = re.compile(r"!?\[([^\]]*)\]\([^)]*\)|(?<!\w)[*_]+|[*_]+(?!\w)|[`>#|]+")
RUN = re.compile(r"run:([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)(?:#(G[0-9]+[a-z]?))?")
TEST = re.compile(r"test:([A-Za-z0-9_./-]+\.py)::([A-Za-z0-9_:]+)")
ROW = re.compile(r"row:([A-Z][0-9A-Za-z]*)")
REPORT = re.compile(r"report:([A-Za-z0-9_./-]+)")
SPEC = re.compile(r"spec:([0-9]+(?:\.[0-9]+)*|[A-Z])")
VOCAB = re.compile(r"vocab:([A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*)")
# Backings the plant proof must see reported as broken (an unresolved section and
# key as proof, beside an unresolved run).
PLANTED_BROKEN = ("run:no-such-run/no-such-phase", "spec:99.99", "vocab:no_such.key")
CALL_FILE = re.compile(r"[0-9]+-[a-z0-9-]+\.json")
PLANTED = "AXS delivers every record to its reader within {n} microseconds (planted {n})."


class TextOf(html.parser.HTMLParser):
    """The text of an HTML page, a block element per line; scripts, styles, code blocks and
    headings left out (a heading names a section and states nothing, as in Markdown). Inline
    <code> stays, as inline code does in Markdown: the specification page's sentences name
    their commands and members in it, and without it they read "Success carries , where"."""

    SKIPPED = frozenset({"script", "style", "pre", "h1", "h2", "h3", "h4", "h5", "h6"})
    BLOCKS = frozenset(
        {"p", "li", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6", "div", "br"}
        | {"title", "desc", "text"}  # an SVG's accessible name, description and labels
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIPPED:
            self.skip += 1
        if tag in self.BLOCKS:
            self.parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIPPED and self.skip:
            self.skip -= 1
        if tag in self.BLOCKS:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def blocks(path: Path) -> list[str]:
    """The prose blocks of a document: paragraphs and list items, code left out."""
    text = path.read_text("utf-8")
    if path.suffix in MARKUP_SUFFIXES:
        parser = TextOf()
        parser.feed(text)
        text = "".join(parser.parts)
    else:
        kept: list[str] = []
        fenced = False
        for line in text.splitlines():
            if FENCE.match(line):
                fenced = not fenced
                kept.append("")
                continue
            if fenced or line.startswith("    "):
                kept.append("")
                continue
            if line.lstrip().startswith("#"):
                kept.append("")  # a heading names a section and states nothing
                continue
            if line.lstrip().startswith("|"):
                # each table cell is a block of its own; the separator row holds none
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                kept += [x for c in cells if c and not TABLE_RULE.fullmatch(c) for x in ("", c)]
                kept.append("")
                continue
            if ITEM.match(line):
                kept.append("")  # a list item starts a block of its own
            kept.append(ITEM.sub("", line))
        text = "\n".join(kept)
    return [" ".join(b.split()) for b in re.split(r"\n\s*\n", text) if b.strip()]


def sentences(block: str) -> list[str]:
    plain = MARKUP.sub(lambda m: m.group(1) or "", block)
    return [s.strip() for s in SENTENCE_END.split(" ".join(plain.split())) if s.strip()]


def claim_id(text: str) -> str:
    folded = " ".join(text.lower().split())
    return hashlib.sha256(folded.encode("utf-8")).hexdigest()[:12]


def documents(paths: Iterable[Path]) -> list[Path]:
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found += sorted(p for p in path.rglob("*") if p.suffix in SUFFIXES and p.is_file())
        elif path.is_file() and path.suffix in SUFFIXES:
            found.append(path)
        else:
            raise ValueError(f"not a Markdown, HTML or SVG file or folder: {path}")
    return found


def claims_in(docs: list[Path]) -> dict[str, dict[str, Any]]:
    """Every claim by id, with the documents and the text it was found in."""
    found: dict[str, dict[str, Any]] = {}
    for doc in docs:
        for block in blocks(doc):
            for text in sentences(block):
                if PATTERNS.search(text) is None or len(text) < 12:
                    continue
                entry = found.setdefault(claim_id(text), {"text": text, "in": []})
                if str(doc) not in entry["in"]:
                    entry["in"].append(str(doc))
    return found


def run_backing(m: re.Match[str], runs: Path) -> str | None:
    live, phase, guarantee = m.groups()
    folder = runs / live / "evidence" / "rounds" / phase
    if not any(CALL_FILE.fullmatch(p.name) for p in folder.glob("*.json")):
        return f"no call files in {live}/evidence/rounds/{phase}"
    if guarantee is None:
        return None
    judged = runs / live / "evidence" / "judge" / phase / "judge.json"
    try:
        verdict = json.loads(judged.read_text("utf-8"))["guarantees"][guarantee]["verdict"]
    except (OSError, ValueError, KeyError, TypeError):
        return f"no judged verdict for {guarantee} in {live}/evidence/judge/{phase}"
    return None if verdict == "kept" else f"{guarantee} is {verdict} in {live}/{phase}"


def declares(tree: ast.Module, parts: list[str]) -> bool:
    """Whether the parsed file declares the test PARTS names. One name is a function or method of
    that name at any depth, as the ledgers write them; more parts are classes from the module down,
    ending in a function. A `def` in a comment or a string is not a declaration,
    and a name matched as text would let a missing class resolve."""
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    if len(parts) == 1:
        return any(isinstance(n, functions) and n.name == parts[0] for n in ast.walk(tree))
    body: list[ast.stmt] = tree.body
    for part in parts[:-1]:
        found = [n for n in body if isinstance(n, ast.ClassDef) and n.name == part]
        if not found:
            return False
        body = found[0].body
    return any(isinstance(n, functions) and n.name == parts[-1] for n in body)


def test_backing(m: re.Match[str], runs: Path) -> str | None:
    path, name = m.groups()
    try:
        tree = ast.parse((ROOT / path).read_text("utf-8"))
    except (OSError, SyntaxError, ValueError):
        return f"no test {name} in {path}"
    return None if declares(tree, name.split("::")) else f"no test {name} in {path}"


def row_backing(m: re.Match[str], runs: Path) -> str | None:
    judge = (ROOT / "tools" / "verify" / "judge.py").read_text("utf-8")
    declared = re.search(rf'@row\(\s*"{re.escape(m.group(1))}",', judge) is not None
    return None if declared else f"no judge row {m.group(1)}"


def report_backing(m: re.Match[str], runs: Path) -> str | None:
    target = (runs / m.group(1)).resolve()
    inside = target.is_relative_to(runs.resolve()) and target.is_file()
    return None if inside else f"no report {m.group(1)} under the runs"


def spec_backing(m: re.Match[str], runs: Path) -> str | None:
    """A section of spec/AXS-1.md in the traced checkout: its heading's number exactly, so spec:6
    is "## 6. Commands" and never "### 6.1"; a letter names an appendix."""
    section = re.escape(m.group(1))
    heading = rf"^#+ (?:Appendix )?{section}(?:\. | )"
    source = ROOT / "spec" / "AXS-1.md"
    found = source.is_file() and re.search(heading, source.read_text("utf-8"), re.M) is not None
    return None if found else f"no section {m.group(1)} in spec/AXS-1.md"


def vocab_backing(m: re.Match[str], runs: Path) -> str | None:
    """A value in spec/vocabulary.json in the traced checkout, by dotted path; the last part may
    also be a member of a list, as vocab:record_states.received."""
    try:
        node: Any = json.loads((ROOT / "spec" / "vocabulary.json").read_text("utf-8"))
    except (OSError, ValueError):
        return "no spec/vocabulary.json"
    for part in m.group(1).split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part in node:
            node = part
        else:
            return f"no {m.group(1)} in spec/vocabulary.json"
    return None


FORMS = (
    (RUN, run_backing),
    (TEST, test_backing),
    (ROW, row_backing),
    (REPORT, report_backing),
    (SPEC, spec_backing),
    (VOCAB, vocab_backing),
)


def resolve(backing: str, runs: Path) -> str | None:
    """None when the backing resolves; otherwise what is missing."""
    for form, check in FORMS:
        if m := form.fullmatch(backing):
            return check(m, runs)
    return f"not a backing form: {backing}"


def merge(ledgers: list[tuple[str, Any]]) -> dict[str, Any]:
    """One ledger from several. An id or a document
    that two ledgers give different entries is refused."""
    merged: dict[str, dict[str, Any]] = {"claims": {}, "documents": {}}
    origin: dict[tuple[str, str], str] = {}
    for name, ledger in ledgers:
        if not isinstance(ledger, dict):
            raise ValueError(f"the ledger {name} is not a JSON object")
        for key in ("claims", "documents"):
            entries = ledger.get(key) or {}
            if not isinstance(entries, dict):
                raise ValueError(f"the ledger {name}'s {key} is not an object")
            for ident, entry in entries.items():
                checked(name, key, ident, entry)
                if ident in merged[key] and merged[key][ident] != entry:
                    first = origin[(key, ident)]
                    raise ValueError(f"{key} {ident} differs between {first} and {name}")
                merged[key][ident] = entry
                origin[(key, ident)] = name
    return merged


def checked(name: str, key: str, ident: str, entry: Any) -> None:
    """Refuse an entry the trace could not read: every entry is an object, a backing is a list of
    strings and a dismissal a string, so an entry such as [1] or "backing": 1 ends in the
    unusable-input status 2, not a traceback."""
    where = f"the ledger {name}'s {key} {ident}"
    if not isinstance(entry, dict):
        raise ValueError(f"{where} is not an object")
    backing = entry.get("backing")
    if backing is not None and not (
        isinstance(backing, list) and all(isinstance(b, str) for b in backing)
    ):
        raise ValueError(f"{where} has a backing that is not a list of strings")
    if "not_a_claim" in entry and not isinstance(entry["not_a_claim"], str):
        raise ValueError(f"{where} has a not_a_claim that is not a string")


def names(doc: str, name: str) -> bool:
    return doc == name or doc.endswith("/" + name.lstrip("/"))


def whole_reasons(ledger: dict[str, Any]) -> dict[str, str]:
    """The documents a ledger dismisses as a whole, each with its reason; a blank reason is none."""
    out: dict[str, str] = {}
    for name, entry in (ledger.get("documents") or {}).items():
        reason = entry.get("not_a_claim") if isinstance(entry, dict) else None
        if isinstance(reason, str) and reason.strip():
            out[name] = reason
    return out


def whole_reason(paths: list[str], whole: dict[str, str]) -> str | None:
    """The reason a claim is dismissed with its documents, when every one of them is."""
    reasons = []
    for doc in paths:
        hits = [reason for name, reason in whole.items() if names(doc, name)]
        if not hits:
            return None
        reasons.append(hits[0])
    return "; ".join(dict.fromkeys(reasons))


def trace(docs: list[Path], ledger: dict[str, Any], runs: Path) -> dict[str, Any]:
    found = claims_in(docs)
    entries = ledger.get("claims") or {}
    if not isinstance(entries, dict):
        raise ValueError("the ledger's claims is not an object")
    whole = whole_reasons(ledger)
    backed: list[dict[str, Any]] = []
    broken: list[dict[str, Any]] = []
    unbacked: list[dict[str, Any]] = []
    dismissed: list[dict[str, Any]] = []
    for cid, claim in sorted(found.items(), key=lambda kv: (kv[1]["in"][0], kv[1]["text"])):
        entry = entries.get(cid) or {}
        row = {"id": cid, **claim}
        if isinstance(entry.get("not_a_claim"), str) and entry["not_a_claim"].strip():
            dismissed.append(row | {"reason": entry["not_a_claim"]})
            continue
        if cid not in entries and (reason := whole_reason(claim["in"], whole)) is not None:
            dismissed.append(row | {"reason": reason, "whole_document": True})
            continue
        refs = entry.get("backing") or []
        if not refs:
            unbacked.append(row)
            continue
        missing = [f"{r}: {why}" for r in refs if (why := resolve(str(r), runs)) is not None]
        (broken if missing else backed).append(row | {"backing": refs, "missing": missing})
    stale = sorted(set(entries) - set(found))
    by_document = {str(d): 0 for d in docs}
    for row in unbacked + broken:
        for doc in row["in"]:
            by_document[doc] += 1
    return {
        "documents": [str(d) for d in docs],
        "claims": len(found),
        "backed": backed,
        "broken": broken,
        "unbacked": unbacked,
        "dismissed": dismissed,
        "ledger_entries_without_a_claim": stale,
        "ledger_documents_without_a_file": sorted(
            name for name in whole if not any(names(str(d), name) for d in docs)
        ),
        "unbacked_or_broken_by_document": by_document,
    }


def page(result: dict[str, Any]) -> str:
    lines = [
        "# Claim trace",
        "",
        f"{result['claims']} claims in {len(result['documents'])} documents: "
        f"{len(result['backed'])} backed, {len(result['broken'])} broken, "
        f"{len(result['unbacked'])} unbacked, {len(result['dismissed'])} dismissed.",
    ]
    lines += ["", "## Unbacked or broken, by document", ""]
    lines += [f"- {n} {doc}" for doc, n in result["unbacked_or_broken_by_document"].items()]
    for key, title in (
        ("unbacked", "Unbacked"),
        ("broken", "Broken backing"),
        ("dismissed", "Dismissed, with the reason"),
        ("backed", "Backed"),
    ):
        lines += ["", f"## {title}", ""]
        for row in result[key]:
            where = ", ".join(Path(d).name for d in row["in"])
            extra = row.get("reason") or "; ".join(row.get("missing") or row.get("backing") or [])
            lines.append(
                f"- `{row['id']}` ({where}) {row['text']}" + (f" — {extra}" if extra else "")
            )
        if not result[key]:
            lines.append("- none")
    if result["ledger_documents_without_a_file"]:
        lines += ["", "## Documents dismissed in a ledger that were not traced", ""]
        lines += [f"- {name}" for name in result["ledger_documents_without_a_file"]]
    if result["ledger_entries_without_a_claim"]:
        lines += ["", "## Ledger entries whose sentence is no longer in the documents", ""]
        lines += [f"- `{cid}`" for cid in result["ledger_entries_without_a_claim"]]
    return "\n".join(lines) + "\n"


def plant(docs: list[Path], ledger: dict[str, Any], runs: Path, count: int) -> dict[str, Any]:
    """Copy the documents, add COUNT unbacked claims to each and one broken backing to the
    ledger, and report which were caught."""
    whole = whole_reasons(ledger)
    not_planted = [str(d) for d in docs if any(names(str(d), name) for name in whole)]
    with tempfile.TemporaryDirectory(prefix="claims-plant-") as scratch:
        copies: list[Path] = []
        planted: list[str] = []
        n = 0
        for i, doc in enumerate(docs):
            copy = Path(scratch) / f"{i}-{doc.name}"
            shutil.copyfile(doc, copy)
            copies.append(copy)
            if str(doc) in not_planted:
                continue  # dismissed as a whole: a claim added there is dismissed too
            added = []
            for _ in range(count):
                n += 1
                added.append(PLANTED.format(n=n))
            planted += added
            text = copy.read_text("utf-8")
            if copy.suffix in MARKUP_SUFFIXES:
                tag = "text" if copy.suffix == ".svg" else "p"
                extra = "".join(f"<{tag}>{a}</{tag}>" for a in added)
                end = "</svg>" if copy.suffix == ".svg" else "</body>"
                text = text.replace(end, extra + end) if end in text else text + extra
            else:
                text = text.rstrip("\n") + "\n\n" + "\n\n".join(added) + "\n"
            copy.write_text(text, "utf-8")
        broken_entry = dict(ledger.get("claims") or {})
        target = claim_id(planted[0]) if planted else None
        if target is not None:
            broken_entry[target] = {"text": planted[0], "backing": list(PLANTED_BROKEN)}
        result = trace(copies, {"claims": broken_entry}, runs)
    reported = {r["text"] for r in result["unbacked"]} | {r["text"] for r in result["broken"]}
    missed = [p for p in planted if p not in reported]
    seen = [m for r in result["broken"] if r["id"] == target for m in r["missing"]]
    backings = {b: any(m.startswith(b + ": ") for m in seen) for b in PLANTED_BROKEN}
    return {
        "planted": len(planted),
        "caught": len(planted) - len(missed),
        "missed": missed,
        "broken_backing_caught": target is not None and all(backings.values()),
        "broken_backings": backings,
        "not_planted": not_planted,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("docs", nargs="+", type=Path, help="Markdown, HTML or SVG files or folders")
    parser.add_argument("--runs", type=Path, required=True, help="the validation folder")
    parser.add_argument(
        "--ledger", type=Path, action="append", default=[], help="a claim ledger (JSON); repeatable"
    )
    parser.add_argument("--page", type=Path, help="write the Markdown page here (must not exist)")
    parser.add_argument("--plant", type=int, default=0, help="planted claims per document")
    args = parser.parse_args(argv)
    try:
        docs = documents(args.docs)
        ledger = merge([(str(p), json.loads(p.read_text("utf-8"))) for p in args.ledger])
        result = trace(docs, ledger, args.runs)
        if args.plant > 0:
            result["plant"] = plant(docs, ledger, args.runs, args.plant)
    except (OSError, ValueError, UnicodeDecodeError) as error:
        print(json.dumps({"ok": False, "unusable": str(error)}))
        return 2
    if args.page is not None:
        try:  # never over an existing page; a page that cannot be written is unusable output
            with args.page.open("x", encoding="utf-8") as out:
                out.write(page(result))
        except OSError as error:
            print(json.dumps({"ok": False, "unusable": f"the page {args.page}: {error}"}))
            return 2
    print(json.dumps(result, indent=2))
    proof = result.get("plant")
    # A proof that planted nothing (every document dismissed whole) has no broken backing to
    # catch, and fails only on a missed plant.
    if proof is not None and (
        proof["missed"] or (proof["planted"] and not proof["broken_backing_caught"])
    ):
        return 2
    return 1 if result["broken"] or result["unbacked"] else 0


if __name__ == "__main__":
    sys.exit(main())
