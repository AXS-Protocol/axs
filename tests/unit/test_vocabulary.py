"""The vocabulary: the packaged copy, the specification's tables, and the codes the code uses."""

from __future__ import annotations

import ast
import json
import re
import unittest

from axs import outcome, vocabulary

from .support import PACKAGE, REPOSITORY

SPECIFICATION = REPOSITORY / "spec" / "AXS-1.md"


def _source_strings(path_name: str) -> set[str]:
    """Return every string constant in one module of the package."""
    tree = ast.parse((PACKAGE / path_name).read_text(encoding="utf-8"))
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


def _codes_in_line(prefix: str) -> list[str]:
    """Return the back-quoted codes on the specification line that starts with ``prefix``."""
    for line in SPECIFICATION.read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            return re.findall(r"`([a-z_]+)`", line)
    raise AssertionError(f"no line starts with {prefix!r}")


class VocabularyCopy(unittest.TestCase):
    """The packaged vocabulary is the specification's, byte for byte."""

    def test_packaged_copy_is_identical(self) -> None:
        packaged = (PACKAGE / "vocabulary.json").read_bytes()
        specified = (REPOSITORY / "spec" / "vocabulary.json").read_bytes()
        self.assertEqual(packaged, specified)

    def test_loaded_sets_match_the_file(self) -> None:
        raw = json.loads((REPOSITORY / "spec" / "vocabulary.json").read_text(encoding="utf-8"))
        self.assertEqual(vocabulary.KINDS, tuple(raw["kinds"]))
        self.assertEqual(vocabulary.REFUSALS, tuple(raw["refusals"]))
        self.assertEqual(vocabulary.FAILURES, tuple(raw["failures"]))
        self.assertEqual(vocabulary.EVENTS, tuple(raw["events"]))
        self.assertEqual(vocabulary.BODY_BYTES, raw["limits"]["body_bytes"])
        self.assertEqual(vocabulary.REPLY_BODY_BYTES, raw["limits"]["reply_body_bytes"])
        self.assertEqual(vocabulary.ARTIFACT_BYTES, 8 * 1024 * 1024)


class SpecificationTables(unittest.TestCase):
    """The specification's lists of codes and events say what the vocabulary says."""

    def test_refusal_codes(self) -> None:
        self.assertEqual(tuple(_codes_in_line("Refusal codes:")), vocabulary.REFUSALS)

    def test_failure_codes(self) -> None:
        self.assertEqual(tuple(_codes_in_line("Failure codes:")), vocabulary.FAILURES)

    def test_event_types(self) -> None:
        text = SPECIFICATION.read_text(encoding="utf-8")
        found = tuple(re.findall(r"^\| `([a-z]+\.[a-z_]+)` \|", text, re.MULTILINE))
        self.assertEqual(found, vocabulary.EVENTS)

    def test_kinds(self) -> None:
        text = SPECIFICATION.read_text(encoding="utf-8")
        section = text.split("### 4.3 Kinds", 1)[1].split("###", 1)[0]
        found = tuple(re.findall(r"^\| `([a-z]+)` \|", section, re.MULTILINE))
        self.assertEqual(found, vocabulary.KINDS)

    def test_exit_statuses(self) -> None:
        text = SPECIFICATION.read_text(encoding="utf-8")
        section = text.split("## 10. How a command ends", 1)[1].split("##", 1)[0]
        found = tuple(int(status) for status in re.findall(r"^\| (\d+) \|", section, re.MULTILINE))
        self.assertEqual(found, vocabulary.EXIT_STATUSES)


class CodesComeFromTheVocabulary(unittest.TestCase):
    """No module spells a code, an event type or a kind itself: all come from vocabulary.py."""

    def test_no_module_spells_a_closed_set_member(self) -> None:
        closed = (
            set(vocabulary.REFUSALS)
            | set(vocabulary.FAILURES)
            | set(vocabulary.EVENTS)
            | set(vocabulary.KINDS)
        )
        for path in sorted(PACKAGE.glob("*.py")):
            if path.name == "vocabulary.py":
                continue
            with self.subTest(module=path.name):
                self.assertEqual(_source_strings(path.name) & closed, set())

    def test_vocabulary_names_only_members(self) -> None:
        tree = ast.parse((PACKAGE / "vocabulary.py").read_text(encoding="utf-8"))
        members = (
            set(vocabulary.KINDS) | set(vocabulary.RECORD_STATES) | set(vocabulary.ANSWER_STATES)
        )
        members |= set(vocabulary.REFUSALS) | set(vocabulary.FAILURES) | set(vocabulary.EVENTS)
        members |= set(vocabulary.SIGNAL_OUTCOMES) | set(vocabulary.ADMISSION_SIGNAL_OUTCOMES)
        named = [
            node.args[0].value
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_member"
            and isinstance(node.args[0], ast.Constant)
        ]
        self.assertGreater(len(named), 40)
        self.assertTrue(set(named) <= members, set(named) - members)

    def test_every_refusal_and_failure_code_has_a_constant(self) -> None:
        values = {
            value
            for name, value in vars(vocabulary).items()
            if name.isupper() and isinstance(value, str)
        }
        self.assertTrue(set(vocabulary.REFUSALS) <= values)
        self.assertTrue(set(vocabulary.FAILURES) <= values)
        self.assertTrue(set(vocabulary.EVENTS) <= values)

    def test_exit_statuses_of_the_endings(self) -> None:
        statuses = {
            outcome.Success({}).exit_status(),
            outcome.Success({}, not_yet=True).exit_status(),
            outcome.Refusal(vocabulary.NOT_ENROLLED, "x").exit_status(),
            outcome.Failure(vocabulary.STORAGE_ERROR, outcome.COMMITTED_NO, "x").exit_status(),
            outcome.Failure(vocabulary.STORAGE_ERROR, outcome.COMMITTED_UNKNOWN, "x").exit_status(),
            outcome.Usage("x").exit_status(),
            vocabulary.EXIT_OUTPUT,
        }
        self.assertEqual(statuses, set(vocabulary.EXIT_STATUSES))

    def test_endings_refuse_unknown_codes(self) -> None:
        with self.assertRaises(ValueError):
            outcome.Refusal("no_such_code", "x")
        with self.assertRaises(ValueError):
            outcome.Failure("no_such_code", outcome.COMMITTED_NO, "x")
        with self.assertRaises(ValueError):
            outcome.Failure(vocabulary.STORAGE_ERROR, "maybe", "x")


if __name__ == "__main__":
    unittest.main()
