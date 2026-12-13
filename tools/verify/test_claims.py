"""Tests of the claim tracer (tools/verify/claims.py), each against a defect it must catch."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

from tools.verify import claims


def write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, "utf-8")
    return path


README = """# AXS

## What it promises

A record goes to exactly the recipients its author named. It is a fine tool.

```sh
axs submit --to every participant 16 times
```

    indented code is never read: always 7

- Up to 16 recipients per record.
- A friendly design.

| | |
|---|---|
| [Spec](spec.md) | Every guarantee is checked by a test |
"""


class Extraction(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())

    def texts(self, *docs: Path) -> list[str]:
        return sorted(c["text"] for c in claims.claims_in(list(docs)).values())

    def test_markdown_claims_without_code_or_headings(self) -> None:
        doc = write(self.dir, "README.md", README)
        self.assertEqual(
            self.texts(doc),
            [
                "A record goes to exactly the recipients its author named.",
                "Every guarantee is checked by a test",
                "Up to 16 recipients per record.",
            ],
        )

    def test_html_text_without_scripts_or_code(self) -> None:
        page = write(
            self.dir,
            "site/index.html",
            "<html><head><style>p{margin:0 1px}</style><script>var all = 3;</script></head>"
            "<body><h1>AXS 1.0</h1><p>Nothing admitted is ever lost.</p>"
            "<pre>axs audit --all 2</pre><p>A calm tool.</p></body></html>",
        )
        self.assertEqual(self.texts(page), ["Nothing admitted is ever lost."])

    def test_svg_title_description_and_labels(self) -> None:
        image = write(
            self.dir,
            "images/life.svg",
            '<svg xmlns="http://www.w3.org/2000/svg" role="img"><title>A record\'s life</title>'
            "<desc>Each record is admitted once and never altered.</desc>"
            "<style>text{fill:currentColor}</style>"
            '<text x="1">submit</text><text x="2"><tspan>up to 16</tspan> recipients</text></svg>',
        )
        self.assertEqual(
            self.texts(image),
            ["Each record is admitted once and never altered.", "up to 16 recipients"],
        )

    def test_plants_in_svg(self) -> None:
        image = write(
            self.dir, "a.svg", '<svg xmlns="http://www.w3.org/2000/svg"><text>x</text></svg>'
        )
        runs = self.dir / "runs"
        proof = claims.plant([image], {}, runs, 2)
        self.assertEqual((proof["caught"], proof["missed"]), (2, []))

    def test_inline_code_in_html_stays(self) -> None:
        page = write(
            self.dir, "spec.html", "<p>Success carries <code>records</code>, each one.</p>"
        )
        self.assertEqual(self.texts(page), ["Success carries records, each one."])

    def test_underscores_inside_names_stay(self) -> None:
        doc = write(
            self.dir, "i.md", "It passes the id as `AXS_SESSION`, _always_ and **every** time.\n"
        )
        self.assertEqual(
            self.texts(doc), ["It passes the id as AXS_SESSION, always and every time."]
        )

    def test_numbers_in_words(self) -> None:
        doc = write(self.dir, "kinds.md", "It has one of six kinds.\n\nIt is a calm tool.\n")
        self.assertEqual(self.texts(doc), ["It has one of six kinds."])

    def test_one_claim_across_documents(self) -> None:
        one = write(self.dir, "a.md", "Every record is durable.\n")
        two = write(self.dir, "b.md", "every   record is DURABLE.\n")
        found = claims.claims_in([one, two])
        self.assertEqual(len(found), 1)
        self.assertEqual(next(iter(found.values()))["in"], [str(one), str(two)])

    def test_folder_and_refusal_of_other_files(self) -> None:
        write(self.dir, "wiki/Home.md", "Each kind is listed.\n")
        write(self.dir, "wiki/notes.txt", "Each line is skipped.\n")
        write(self.dir, "wiki/flow.svg", "<svg><desc>Each step is shown.</desc></svg>")
        found = [p.name for p in claims.documents([self.dir / "wiki"])]
        self.assertEqual(found, ["Home.md", "flow.svg"])
        with self.assertRaises(ValueError):
            claims.documents([self.dir / "wiki" / "notes.txt"])


class Backing(unittest.TestCase):
    def setUp(self) -> None:
        base = Path(tempfile.mkdtemp())
        self.runs = base / "runs"
        write(base, "outside.md", "a file beside the runs, not under them")
        phase = self.runs / "run-9" / "evidence" / "rounds" / "p1"
        write(phase, "1797106669121556000-alpha-ab12.json", "{}")
        write(phase.parent.parent / "rounds" / "empty", "README.md", "no calls")
        verdicts = {"guarantees": {"G1": {"verdict": "kept"}, "G2": {"verdict": "broken"}}}
        write(self.runs / "run-9" / "evidence" / "judge" / "p1", "judge.json", json.dumps(verdicts))
        write(self.runs / "run-9", "RESULTS.md", "results")

    def missing(self, backing: str) -> str | None:
        return claims.resolve(backing, self.runs)

    def test_run_forms(self) -> None:
        self.assertIsNone(self.missing("run:run-9/p1"))
        self.assertIsNone(self.missing("run:run-9/p1#G1"))
        self.assertIn("G2 is broken", self.missing("run:run-9/p1#G2") or "")
        self.assertIn("no judged verdict for G3", self.missing("run:run-9/p1#G3") or "")
        self.assertIn("no call files", self.missing("run:run-9/empty") or "")
        self.assertIn("no call files", self.missing("run:run-8/p1") or "")

    def test_test_row_and_report_forms(self) -> None:
        here = "tools/verify/test_claims.py"
        self.assertIsNone(self.missing(f"test:{here}::Backing::test_run_forms"))
        self.assertIn("no test", self.missing(f"test:{here}::test_never_written") or "")
        self.assertIsNone(self.missing(f"test:{here}::test_run_forms"))  # one name, any depth
        # Every part must resolve, from the module down.
        self.assertIn("no test", self.missing(f"test:{here}::MissingClass::test_run_forms") or "")
        self.assertIn("no test", self.missing(f"test:{here}::Trace::test_run_forms") or "")
        self.assertIsNone(self.missing("row:A1"))
        self.assertIsNone(self.missing("row:A2"))  # declared on one line
        self.assertIn("no judge row", self.missing("row:Z9") or "")
        self.assertIsNone(self.missing("report:run-9/RESULTS.md"))
        self.assertIn("no report", self.missing("report:run-9/NONE.md") or "")
        self.assertIn("no report", self.missing("report:../outside.md") or "")
        self.assertIn("not a backing form", self.missing("trust me") or "")


SPEC = """# AXS 1

## 6. Commands

### 6.1 For a participant

### 6.10 Planted to catch a prefix match

## Appendix A. Command-line conventions
"""
VOCAB = {"limits": {"recipients": 16}, "record_states": ["drafted", "admitted"]}


class NormativeBacking(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        write(self.root / "spec", "AXS-1.md", SPEC)
        write(self.root / "spec", "vocabulary.json", json.dumps(VOCAB))
        patch = mock.patch.object(claims, "ROOT", self.root)
        patch.start()
        self.addCleanup(patch.stop)

    def missing(self, backing: str) -> str | None:
        return claims.resolve(backing, self.root)

    def test_spec_sections(self) -> None:
        for found in ("spec:6", "spec:6.1", "spec:6.10", "spec:A"):
            self.assertIsNone(self.missing(found), found)
        for absent in ("spec:6.2", "spec:1", "spec:B", "spec:99.99"):
            self.assertIn("no section", self.missing(absent) or "", absent)
        self.assertIn("not a backing form", self.missing("spec:six") or "")

    def test_spec_number_is_matched_whole(self) -> None:
        write(self.root / "spec", "AXS-1.md", "## 4.1 Fields\n\n## 4.10 More\n")
        self.assertIn("no section 4", self.missing("spec:4") or "")
        self.assertIn("no section 4.11", self.missing("spec:4.11") or "")
        self.assertIsNone(self.missing("spec:4.1"))

    def test_a_def_in_a_comment_or_string_is_no_test(self) -> None:
        source = '# def test_in_comment(): pass\nNOTE = "def test_in_string(): pass"\n\n\n'
        source += "class Real:\n    def test_real(self) -> None:\n        pass\n"
        write(self.root / "tests", "test_fake.py", source)
        for absent in ("test_in_comment", "test_in_string", "Real::test_in_string"):
            self.assertIn("no test", self.missing(f"test:tests/test_fake.py::{absent}") or "")
        self.assertIsNone(self.missing("test:tests/test_fake.py::Real::test_real"))
        write(self.root / "tests", "test_broken.py", "def test_x(:\n")
        self.assertIn("no test", self.missing("test:tests/test_broken.py::test_x") or "")

    def test_vocab_keys(self) -> None:
        for found in ("vocab:limits", "vocab:limits.recipients", "vocab:record_states.admitted"):
            self.assertIsNone(self.missing(found), found)
        for absent in ("vocab:limits.causes", "vocab:record_states.answered", "vocab:no_such.key"):
            self.assertIn("in spec/vocabulary.json", self.missing(absent) or "", absent)
        (self.root / "spec" / "vocabulary.json").unlink()
        self.assertEqual(self.missing("vocab:limits"), "no spec/vocabulary.json")


class Trace(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp())
        self.runs = self.dir / "runs"
        write(self.runs / "run-9" / "evidence" / "rounds" / "p1", "1-alpha-a.json", "{}")
        self.doc = write(
            self.dir,
            "README.md",
            "Every record is durable.\n\nIt has one of six kinds.\n\n"
            "Each participant has a name.\n\nA retry never duplicates.\n",
        )
        self.ids = {c["text"]: cid for cid, c in claims.claims_in([self.doc]).items()}

    def ledger(self) -> dict[str, object]:
        ids = self.ids
        return {
            "claims": {
                ids["Every record is durable."]: {"backing": ["run:run-9/p1"]},
                ids["It has one of six kinds."]: {"backing": ["run:run-9/missing"]},
                ids["Each participant has a name."]: {"not_a_claim": "a definition"},
                "000000000000": {"backing": ["row:A1"]},
            }
        }

    def test_each_outcome(self) -> None:
        result = claims.trace([self.doc], self.ledger(), self.runs)
        self.assertEqual([r["text"] for r in result["backed"]], ["Every record is durable."])
        self.assertEqual([r["text"] for r in result["broken"]], ["It has one of six kinds."])
        self.assertEqual([r["text"] for r in result["unbacked"]], ["A retry never duplicates."])
        self.assertEqual([r["reason"] for r in result["dismissed"]], ["a definition"])
        self.assertEqual(result["ledger_entries_without_a_claim"], ["000000000000"])
        # one unbacked and one broken in the README
        self.assertEqual(result["unbacked_or_broken_by_document"], {str(self.doc): 2})

    def test_blank_dismissal_is_not_one(self) -> None:
        ledger = {"claims": {self.ids["A retry never duplicates."]: {"not_a_claim": "  "}}}
        result = claims.trace([self.doc], ledger, self.runs)
        self.assertIn("A retry never duplicates.", [r["text"] for r in result["unbacked"]])

    def test_plants_are_caught(self) -> None:
        proof = claims.plant([self.doc], self.ledger(), self.runs, 3)
        self.assertEqual((proof["planted"], proof["caught"], proof["missed"]), (3, 3, []))
        self.assertTrue(proof["broken_backing_caught"])
        self.assertEqual(proof["broken_backings"], dict.fromkeys(claims.PLANTED_BROKEN, True))

    def test_proof_fails_when_one_broken_backing_resolves(self) -> None:
        backings = ("run:no-such-run/no-such-phase", "row:A1", "vocab:no_such.key")
        with mock.patch.object(claims, "PLANTED_BROKEN", backings):
            proof = claims.plant([self.doc], {}, self.runs, 1)
        self.assertFalse(proof["broken_backing_caught"])
        self.assertEqual(
            proof["broken_backings"], dict(zip(backings, (True, False, True), strict=True))
        )

    def test_a_plant_hidden_by_the_ledger_is_reported_missed(self) -> None:
        hidden = claims.PLANTED.format(n=2)
        ledger = {"claims": {claims.claim_id(hidden): {"not_a_claim": "hides a plant"}}}
        proof = claims.plant([self.doc], ledger, self.runs, 3)
        self.assertEqual((proof["caught"], proof["missed"]), (2, [hidden]))

    def test_plants_in_html(self) -> None:
        page = write(self.dir, "index.html", "<html><body><p>Hello.</p></body></html>")
        proof = claims.plant([page], {}, self.runs, 2)
        self.assertEqual((proof["caught"], proof["missed"]), (2, []))

    def run_main(self, *argv: str) -> tuple[int, dict[str, Any]]:
        out = io.StringIO()
        with redirect_stdout(out):
            status = claims.main(list(argv))
        return status, json.loads(out.getvalue())

    def test_whole_document_dismissal(self) -> None:
        spec = write(
            self.dir,
            "site/specification.html",
            "<html><body><p>Every record is durable.</p><p>Each name has 1 to 32 letters.</p>"
            "<p>All reads are logged.</p></body></html>",
        )
        whole = {"documents": {"site/specification.html": {"not_a_claim": "normative, 1-12"}}}
        logged = claims.claim_id("All reads are logged.")
        ledger = whole | {"claims": {logged: {"backing": ["run:run-9/p1"]}}}
        result = claims.trace([self.doc, spec], ledger, self.runs)
        dismissed = {r["text"]: r for r in result["dismissed"]}
        self.assertEqual(dismissed["Each name has 1 to 32 letters."]["reason"], "normative, 1-12")
        self.assertTrue(dismissed["Each name has 1 to 32 letters."]["whole_document"])
        # shared with the README: still needs the README's own entry
        self.assertIn("Every record is durable.", [r["text"] for r in result["unbacked"]])
        # an entry under claims takes precedence over the document's dismissal
        self.assertEqual([r["text"] for r in result["backed"]], ["All reads are logged."])
        counts = result["unbacked_or_broken_by_document"]
        self.assertEqual((counts[str(self.doc)], counts[str(spec)]), (4, 1))
        self.assertEqual(result["ledger_documents_without_a_file"], [])

    def test_whole_dismissal_needs_a_reason_and_a_file(self) -> None:
        ledger = {
            "documents": {"README.md": {"not_a_claim": " "}, "gone.html": {"not_a_claim": "x"}}
        }
        result = claims.trace([self.doc], ledger, self.runs)
        self.assertEqual(len(result["unbacked"]), 4)
        self.assertEqual(result["ledger_documents_without_a_file"], ["gone.html"])

    def test_plants_skip_documents_dismissed_whole(self) -> None:
        spec = write(self.dir, "specification.html", "<html><body><p>Hi.</p></body></html>")
        ledger = {"documents": {"specification.html": {"not_a_claim": "normative"}}}
        proof = claims.plant([self.doc, spec], ledger, self.runs, 2)
        self.assertEqual((proof["planted"], proof["caught"], proof["missed"]), (2, 2, []))
        self.assertEqual(proof["not_planted"], [str(spec)])

    def test_ledgers_merge_and_conflicts_are_refused(self) -> None:
        one = {
            "claims": {"a": {"backing": ["row:A1"]}},
            "documents": {"x.html": {"not_a_claim": "n"}},
        }
        two = {"claims": {"a": {"backing": ["row:A1"]}, "b": {"not_a_claim": "d"}}}
        merged = claims.merge([("one", one), ("two", two)])
        self.assertEqual(sorted(merged["claims"]), ["a", "b"])
        self.assertEqual(sorted(merged["documents"]), ["x.html"])
        three = {"claims": {"a": {"backing": ["row:A2"]}}}
        with self.assertRaisesRegex(ValueError, "claims a differs between one and three"):
            claims.merge([("one", one), ("three", three)])
        with self.assertRaises(ValueError):
            claims.merge([("bad", [1])])
        # Entries the trace could not read are refused here, not in a traceback.
        for entry in ([1], {"backing": 1}, {"backing": [1]}, {"not_a_claim": 2}):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                claims.merge([("bad", {"claims": {"a": entry}})])
        with self.assertRaises(ValueError):
            claims.merge([("bad", {"documents": {"x.html": "normative"}})])

    def test_two_ledgers_on_the_command_line(self) -> None:
        ids = list(self.ids.values())
        first = write(
            self.dir, "a.json", json.dumps({"claims": {i: {"not_a_claim": "d"} for i in ids[:2]}})
        )
        second = write(
            self.dir, "b.json", json.dumps({"claims": {i: {"not_a_claim": "d"} for i in ids[2:]}})
        )
        args = (
            str(self.doc),
            "--runs",
            str(self.runs),
            "--ledger",
            str(first),
            "--ledger",
            str(second),
        )
        self.assertEqual(self.run_main(*args)[0], 0)
        clash = write(
            self.dir, "c.json", json.dumps({"claims": {ids[0]: {"not_a_claim": "other"}}})
        )
        status, result = self.run_main(*args, "--ledger", str(clash))
        self.assertEqual((status, result["ok"]), (2, False))

    def test_exit_status_and_page(self) -> None:
        ledger = write(self.dir, "ledger.json", json.dumps(self.ledger()))
        page = self.dir / "trace.md"
        args = (str(self.doc), "--runs", str(self.runs), "--ledger", str(ledger))
        status, result = self.run_main(*args, "--page", str(page), "--plant", "2")
        self.assertEqual(status, 1)
        self.assertEqual(result["plant"]["missed"], [])
        text = page.read_text("utf-8")
        self.assertIn("4 claims in 1 documents: 1 backed, 1 broken, 1 unbacked, 1 dismissed.", text)
        self.assertIn("## Ledger entries whose sentence is no longer in the documents", text)
        # An existing page is never overwritten, and the run is unusable (2).
        before = page.read_bytes()
        status, refused = self.run_main(*args, "--page", str(page))
        self.assertEqual((status, refused["ok"]), (2, False))
        self.assertEqual(page.read_bytes(), before)
        status, refused = self.run_main(*args, "--page", str(self.dir / "no" / "trace.md"))
        self.assertEqual((status, refused["ok"]), (2, False))
        all_backed = {"claims": {cid: {"backing": ["run:run-9/p1"]} for cid in self.ids.values()}}
        write(self.dir, "ledger.json", json.dumps(all_backed))
        self.assertEqual(self.run_main(*args)[0], 0)

    def test_unusable_input(self) -> None:
        bad = write(self.dir, "bad.json", "[1, 2]")
        status, result = self.run_main(
            str(self.doc), "--runs", str(self.runs), "--ledger", str(bad)
        )
        self.assertEqual((status, result["ok"]), (2, False))
        cid = next(iter(self.ids.values()))
        for entry in ([1], {"backing": 1}):
            bad = write(self.dir, "bad.json", json.dumps({"claims": {cid: entry}}))
            status, result = self.run_main(
                str(self.doc), "--runs", str(self.runs), "--ledger", str(bad)
            )
            self.assertEqual((status, result["ok"]), (2, False))

    def test_a_proof_with_nothing_to_plant_follows_the_trace(self) -> None:
        """Every document dismissed whole plants nothing; that is not a failure."""
        whole = {"documents": {"README.md": {"not_a_claim": "generated"}}}
        ledger = write(self.dir, "whole.json", json.dumps(whole))
        args = (str(self.doc), "--runs", str(self.runs), "--ledger", str(ledger), "--plant", "1")
        status, result = self.run_main(*args)
        self.assertEqual((result["plant"]["planted"], result["plant"]["missed"]), (0, []))
        self.assertEqual(status, 0)


if __name__ == "__main__":
    unittest.main()
