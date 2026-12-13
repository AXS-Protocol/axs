"""S2 follows the deciding modules' imports and allows only what its lists name."""

import shutil
import tempfile
import unittest
from pathlib import Path

from tools.verify.sweeps import ROOT, SweepFailedError, sweep_dependencies, sweep_pure


class Purity(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.src = Path(folder.name) / "src"
        shutil.copytree(ROOT / "src", self.src, ignore=shutil.ignore_patterns("__pycache__"))

    def plant(self, module: str, line: str) -> None:
        path = self.src / "axs" / f"{module}.py"
        path.write_text(path.read_text("utf-8") + line + "\n", encoding="utf-8")

    def test_the_unplanted_tree_passes(self) -> None:
        self.assertIn("vocabulary", sweep_pure(self.src))

    def test_the_package_initialiser_is_swept(self) -> None:
        self.plant("__init__", "import socket")
        with self.assertRaisesRegex(SweepFailedError, "socket"):
            sweep_pure(self.src)

    def test_each_plant_fails_with_its_line(self) -> None:
        for module, line, named in (
            ("rules", "from axs import store", "axs.store"),
            ("rules", "import importlib", "importlib"),
            ("outcome", "from axs import journal", "axs.journal"),
            ("record", "import pickle", "pickle"),
            ("canonical", "from importlib import resources", "importlib"),
            ("rules", "from axs.vocabulary import _load", "_load"),
            ("rules", "from axs import vocabulary\n_AGAIN = vocabulary._load()", "_load"),
            ("vocabulary", "_AGAIN = _load()", "_load"),
            ("rules", "def _a() -> object:\n    return getattr(v, '_load')()", "_load"),
            ("rules", "def _b() -> object:\n    return vars(v)['_load']()", "_load"),
            ("vocabulary", "_AGAIN = globals()['_load']()", "_load"),
        ):
            with self.subTest(module=module, line=line):
                self.setUp()
                self.plant(module, line)
                with self.assertRaisesRegex(SweepFailedError, named):
                    sweep_pure(self.src)

    def test_each_changed_reader_fails(self) -> None:
        start = "from importlib import resources\n"
        alias = "from importlib import resources as packaged\n"
        for edits in (
            [
                (start, alias),
                ('resources.files("axs")', 'packaged.files("axs")'),
                ("_RAW: Final = _load()", "_RAW: Final = _load()\n_AGAIN = _load()"),
            ],
            [("_RAW: Final = _load()", "_RAW: Final = [_load() for _ in range(2)][0]")],
            [("_RAW: Final = _load()", "_RAW: Final = _load()\n_TEXT = resources.files('axs')")],
            [
                (
                    "_RAW: Final = _load()",
                    "_RAW: Final = _load()\n\n\ndef _again() -> object:\n"
                    "    return resources.files('axs')",
                )
            ],
        ):
            with self.subTest(edits=edits):
                self.setUp()
                path = self.src / "axs" / "vocabulary.py"
                text = path.read_text("utf-8")
                for old, new in edits:
                    self.assertEqual(text.count(old), 1, old)
                    text = text.replace(old, new)
                path.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(SweepFailedError, "vocabulary.py"):
                    sweep_pure(self.src)

    def test_each_reader_shape_off_the_list_fails(self) -> None:
        read = (
            'text = resources.files("axs").joinpath("vocabulary.json").read_text(encoding="utf-8")'
        )
        call = 'resources.files("axs").joinpath("vocabulary.json").read_text(encoding="utf-8")'
        for new in (
            f"{read}\n    {read}",
            f"for _ in range(2):\n        {read}",
            f"while True:\n        {read}\n        break",
            f"text = [{call} for _ in range(2)][0]",
            f"text = (lambda: {call})()",
            f"text = {call} if PROTOCOL else ''",
            f"def _again() -> str:\n        return {call}\n\n    text = _again()",
            'path = resources.files("axs").joinpath("vocabulary.json")\n'
            '    text = path.read_text(encoding="utf-8")',
            f"{read}\n    if not text:\n        {read}",
        ):
            with self.subTest(new=new):
                self.setUp()
                path = self.src / "axs" / "vocabulary.py"
                text = path.read_text("utf-8")
                self.assertEqual(text.count(read), 1)
                path.write_text(text.replace(read, new), encoding="utf-8")
                with self.assertRaisesRegex(SweepFailedError, "reader _load"):
                    sweep_pure(self.src)

    def test_each_other_use_of_importlib_in_the_reader_fails(self) -> None:
        read = (
            'text = resources.files("axs").joinpath("vocabulary.json").read_text(encoding="utf-8")'
        )
        for new in (
            read.replace('"vocabulary.json"', '"../../spec/vocabulary.json"'),
            read.replace('files("axs")', 'files("json")'),
            read.replace(
                '.joinpath("vocabulary.json")', '.joinpath("x").joinpath("vocabulary.json")'
            ),
            read.replace('(encoding="utf-8")', "()"),
            f"{read}\n    handle = resources.files('axs')",
            f"{read}\n    return {{'text': text, 'handle': resources}}",
        ):
            with self.subTest(new=new):
                self.setUp()
                path = self.src / "axs" / "vocabulary.py"
                text = path.read_text("utf-8")
                self.assertEqual(text.count(read), 1)
                path.write_text(text.replace(read, new), encoding="utf-8")
                with self.assertRaisesRegex(SweepFailedError, "reader _load"):
                    sweep_pure(self.src)

    def test_the_verdict_names_the_one_read(self) -> None:
        verdict = sweep_pure(self.src)
        self.assertIn('vocabulary.json").read_text', verdict)
        self.assertNotIn("once", verdict.replace("called once", ""))

    def test_an_aliased_reader_passes(self) -> None:
        path = self.src / "axs" / "vocabulary.py"
        text = path.read_text("utf-8").replace(
            "from importlib import resources\n", "from importlib import resources as packaged\n"
        )
        path.write_text(text.replace('resources.files("axs")', 'packaged.files("axs")'), "utf-8")
        self.assertIn("vocabulary", sweep_pure(self.src))


if __name__ == "__main__":
    unittest.main()


class Dependencies(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.src = Path(folder.name) / "src"
        shutil.copytree(ROOT / "src", self.src, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(ROOT / "pyproject.toml", Path(folder.name) / "pyproject.toml")

    def test_the_unplanted_tree_passes(self) -> None:
        self.assertIn("dependencies = []", sweep_dependencies(self.src))

    def test_an_omitted_dependencies_field_declares_none(self) -> None:
        pyproject = self.src.parent / "pyproject.toml"
        text = pyproject.read_text("utf-8")
        lines = [line for line in text.splitlines() if not line.startswith("dependencies")]
        self.assertNotEqual(len(lines), len(text.splitlines()))
        pyproject.write_text("\n".join(lines) + "\n", "utf-8")
        self.assertIn("dependencies = []", sweep_dependencies(self.src))

    def test_a_module_imported_by_name_is_swept(self) -> None:
        for line in (
            'import importlib\n_Y = importlib.import_module("yaml")',
            '_Y = __import__("yaml")',
        ):
            with self.subTest(line=line):
                self.setUp()
                path = self.src / "axs" / "cli.py"
                path.write_text(path.read_text("utf-8") + line + "\n", "utf-8")
                with self.assertRaisesRegex(SweepFailedError, "yaml"):
                    sweep_dependencies(self.src)
