"""The closure check passes the real package and fails each planted import."""

from __future__ import annotations

import importlib.util
import itertools
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from collections.abc import Callable
from pathlib import Path

from tests.ci.support import REPO, TOOLS, tool

HEADER = "from importlib import import_module as load\nload('json')\n"
NAMES = ("load", "import_module", "__import__")


def binding_forms() -> list[str]:
    """Each way Python binds a name, as one statement binding {n}."""
    forms = [
        "{n} = 1",
        "{n}: int = 1",
        "{n} += 1",
        "del {n}",
        "for {n} in (): pass",
        "with open('x') as {n}: pass",
        "try:\n    pass\nexcept Exception as {n}:\n    pass",
        "import os as {n}",
        "from os import path as {n}",
        "from importlib import util as {n}",
        "def {n}(): pass",
        "async def {n}(): pass",
        "class {n}: pass",
        "def f({n}): pass",
        "def f(*{n}): pass",
        "def f(**{n}): pass",
        "def f(*, {n}): pass",
        "def f({n}, /): pass",
        "f = lambda {n}: 0",
        "x = [{n} for {n} in ()]",
        "x = ({n} := 1)",
        "match 1:\n    case {n}: pass",
        "match []:\n    case [*{n}]: pass",
        "match {{}}:\n    case {{**{n}}}: pass",
        "match 1:\n    case int() as {n}: pass",
    ]
    if sys.version_info >= (3, 12):
        forms += ["type {n} = int", "def f[{n}](): pass", "def f[*{n}](): pass"]
    return forms


def nest(header: str) -> Callable[[str], str]:
    """Place a statement inside a block that starts with the header."""
    return lambda body: header + "\n" + textwrap.indent(body, "    ")


POSITIONS: tuple[Callable[[str], str], ...] = (
    lambda body: body,
    nest("def outer():"),
    nest("class Outer:"),
    lambda body: nest("def outer():")(nest("def inner():")(body)),
)


class ImportClosure(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        root = Path(self.scratch.name)
        self.package = root / "src" / "axs"
        shutil.copytree(REPO / "src" / "axs", self.package)
        shutil.copy(REPO / "pyproject.toml", root / "pyproject.toml")

    def tearDown(self) -> None:
        self.scratch.cleanup()

    def plant(self, line: str) -> None:
        path = self.package / "rules.py"
        path.write_text(path.read_text("utf-8") + "\n" + line + "\n", encoding="utf-8")

    def check(self) -> tuple[int, str]:
        done = tool("closure", str(self.package))
        return done.returncode, done.stdout + done.stderr

    def expect_each(self, cases: dict[str, str]) -> None:
        for line, expected in cases.items():
            with self.subTest(line=line):
                self.tearDown()
                self.setUp()
                self.plant(line)
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn(expected, out)

    def test_baseline_the_repository_package_passes(self) -> None:
        done = tool("closure")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_baseline_the_copy_passes(self) -> None:
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_third_party_import_fails(self) -> None:
        self.plant("import requests")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("axs/rules.py", out)
        self.assertIn("'requests'", out)

    def test_plant_third_party_from_import_fails(self) -> None:
        self.plant("from yaml import safe_load")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("'yaml'", out)

    def test_plant_dynamic_import_fails(self) -> None:
        self.plant("import importlib\nimportlib.import_module('numpy')")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("'numpy'", out)

    def test_baseline_standard_dynamic_imports_and_resources_pass(self) -> None:
        self.plant(
            "__import__('json')\n"
            "__import__(name='json')\n"
            "from importlib import resources\n"
            "resources.files('axs')\n"
            "resources.files(anchor='json')\n"
            "resources.files()\n"
            "resources.files(None)\n"
            "resources.as_file(stream)\n"
            "import json\n"
            "json.load(stream)"
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_baseline_absolute_import_module_names_add_no_finding(self) -> None:
        self.plant(
            "from importlib import import_module as load\n"
            "load('json')\n"
            "load(name='json')\n"
            "__import__('json', level=0)"
        )
        status, out = self.check()
        self.assertEqual(status, 1, out)
        found = [line for line in out.splitlines() if line.startswith("axs/")]
        self.assertEqual(len(found), 1, out)
        self.assertIn("imports 'importlib', a module not on the allowed list", found[0])

    def test_plant_a_dynamic_import_of_the_package_or_a_relative_name_fails(self) -> None:
        found = "a dynamic import of the package or a relative name"
        self.expect_each(
            {
                "from importlib import import_module as load\nload('.rules', 'axs')": found,
                "from importlib import import_module as load\nload('.rules', package='axs')": found,
                "import importlib\nimportlib.import_module('axs.signal')": found,
                "import importlib\nimportlib.import_module('.signal', 'axs')._stop": found,
                "helper = __import__('axs.signal', fromlist=['_stop'])._stop": found,
                "helper = __import__('axs').signal._stop": found,
                "__import__('.signal', fromlist=['_stop'])": found,
                "__import__('signal', globals(), None, ['_stop'], 1)": found,
                "__import__('signal', level=1)": found,
                "__import__('json', level=depth)": found,
            }
        )

    def test_plant_indirect_module_loads_fail(self) -> None:
        self.expect_each(
            {
                "import runpy\nrunpy.run_module('requests')": "'runpy', a module not on the",
                "import pkgutil\npkgutil.resolve_name('requests:get')": "'pkgutil', a module",
                "import importlib.util\nspec = importlib.util.find_spec('requests')\n"
                "spec.loader.exec_module(importlib.util.module_from_spec(spec))": (
                    "'importlib.util', a module not on the allowed list"
                ),
                "import importlib\ngetattr(importlib, 'import_' + 'module')('requests')": (
                    "'importlib', a module not on the allowed list"
                ),
                "import builtins\ngetattr(builtins, '__im' + 'port__')('requests')": (
                    "'builtins', a module not on the allowed list"
                ),
            }
        )

    def test_plant_a_module_not_on_the_allowed_list_fails(self) -> None:
        self.expect_each(
            {
                f"{statement} {name}": f"imports '{shown}', a module not on the allowed list"
                for statement, name, shown in (
                    ("import", "importlib.machinery", "importlib.machinery"),
                    ("from importlib.util import", "find_spec", "importlib.util"),
                    ("from importlib import", "resources, import_module", "importlib"),
                    ("from importlib import", "metadata", "importlib"),
                    ("from builtins import", "open", "builtins"),
                    ("import", "zipimport", "zipimport"),
                    ("import", "pickle", "pickle"),
                    ("import", "marshal", "marshal"),
                    ("import", "pydoc", "pydoc"),
                    ("import", "code", "code"),
                    ("import", "codeop", "codeop"),
                    ("import", "bdb", "bdb"),
                    ("import", "cProfile", "cProfile"),
                    ("import", "ctypes", "ctypes"),
                    ("import", "doctest", "doctest"),
                    ("import", "pdb", "pdb"),
                    ("import", "profile", "profile"),
                    ("import", "timeit", "timeit"),
                    ("import", "trace", "trace"),
                    ("from unittest import", "mock", "unittest"),
                )
            }
        )

    def test_plant_a_name_that_reaches_the_import_machinery_fails(self) -> None:
        self.expect_each(
            {
                "x = __builtins__": "uses '__builtins__'",
                "import json\nx = json.__builtins__": "uses '__builtins__'",
                "import json\nx = vars(json)['__builtins__']": "uses '__builtins__'",
                "import json\nx = json.__loader__": "uses '__loader__'",
                "x = __spec__": "uses '__spec__'",
                "x = len.__globals__": "uses '__globals__'",
                "x = object.__subclasses__()": "uses '__subclasses__'",
                "import sys\nx = sys.modules['json']": "uses 'modules'",
                "import os\nx = getattr(os.sys, 'modules')": "uses 'modules'",
                "import sys\nx = sys.meta_path": "uses 'meta_path'",
                "import sys\nx = sys.path_hooks": "uses 'path_hooks'",
                "import sys\nx = sys.path_importer_cache": "uses 'path_importer_cache'",
            }
        )

    def test_plant_a_resources_use_outside_the_allow_list_fails(self) -> None:
        use = "from importlib import resources\n"
        other = "importlib.resources used other than by files() or as_file()"
        unpacked = "called with unpacked arguments"
        self.expect_each(
            {
                use + "resources.files('requests')": "imports 'requests', outside the standard",
                use + "resources.files(anchor='requests')": "imports 'requests', outside",
                use + "resources.files(package='requests')": "imports 'requests', outside",
                use
                + "resources.files('runpy')": "imports 'runpy', a module not on the allowed list",
                "from importlib import resources as r\nr.files('requests')": "imports 'requests'",
                use + "resources.files(name)": "dynamic import of a computed name",
                use + "resources.files(**{'package': 'requests'})": unpacked,
                use + "resources.files(*['requests'])": unpacked,
                use + "resources.as_file(*paths)": unpacked,
                use + "resources._common.resolve('requests')": other,
                use + "resources.read_text('requests', 'x')": other,
                use + "load = resources.files": other,
                use + "getattr(resources, 'files')('requests')": other,
                use + "resources = None": other,
            }
        )

    def test_plant_a_loader_module_named_by_a_dynamic_import_fails(self) -> None:
        self.expect_each(
            {
                "__import__('runpy').run_module('requests')": "imports 'runpy', a module not on",
                "x = __import__('pkgutil')": "imports 'pkgutil', a module not on the allowed list",
                "x = __import__('importlib.util')": "imports 'importlib.util', a module not",
                "x = __import__(**{'name': 'requests'})": "dynamic import of a computed name",
                "x = __import__(*['requests'])": "dynamic import of a computed name",
            }
        )

    def test_plant_a_misshapen_pyproject_is_unreadable_input(self) -> None:
        pyproject = self.package.parents[1] / "pyproject.toml"
        original = pyproject.read_text("utf-8")
        for new in (
            'dependencies = "requests"',
            "dependencies = []\noptional-dependencies = false",
        ):
            with self.subTest(new=new):
                text = original.replace("dependencies = []", new)
                self.assertNotEqual(text, original)
                pyproject.write_text(text, encoding="utf-8")
                status, out = self.check()
                self.assertEqual(status, 2, out)
                self.assertIn("cannot read pyproject.toml", out)

    def test_plant_exec_and_eval_in_the_package_are_refused_by_ruff(self) -> None:
        ruff = shutil.which("ruff")
        self.assertIsNotNone(ruff, "this case runs ruff and does not skip without it")
        assert ruff is not None
        module = (REPO / "src" / "axs" / "rules.py").read_text("utf-8")
        planted = "\n\ndef planted(code: str) -> object:\n    exec(code)\n    return eval(code)\n"
        for text, status, codes in ((module, 0, set()), (module + planted, 1, {"S102", "S307"})):
            with self.subTest(planted=bool(codes)), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                shutil.copy(REPO / "pyproject.toml", root / "pyproject.toml")
                shutil.copytree(REPO / "src" / "axs", root / "src" / "axs")
                (root / "src" / "axs" / "rules.py").write_text(text, encoding="utf-8")
                done = subprocess.run(
                    [ruff, "check", "--no-cache", "--output-format", "concise", "."],
                    capture_output=True,
                    text=True,
                    check=False,
                    cwd=root,
                    timeout=120,
                )
                out = done.stdout + done.stderr
                self.assertEqual(done.returncode, status, out)
                self.assertEqual(set(re.findall(r"\bS(?:102|307)\b", out)), codes, out)

    def test_plant_alternate_loaders_fail(self) -> None:
        not_listed = "a module not on the allowed list"
        self.expect_each(
            {
                "import _frozen_importlib\n_frozen_importlib._gcd_import('requests')": (
                    f"imports '_frozen_importlib', {not_listed}"
                ),
                "import _pickle\n_pickle.loads(b'crequests\\nget\\n.')": (
                    f"imports '_pickle', {not_listed}"
                ),
                "import logging.config\nlogging.config.BaseConfigurator({}).resolve('requests')": (
                    f"imports 'logging.config', {not_listed}"
                ),
                "from logging import config\nconfig.dictConfig({'version': 1})": (
                    f"imports 'logging', {not_listed}"
                ),
                "import xml.sax\nxml.sax.make_parser(['requests'])": (
                    f"imports 'xml.sax', {not_listed}"
                ),
                "import warnings\nwarnings._setoption('ignore::requests.W')": (
                    f"imports 'warnings', {not_listed}"
                ),
                "x = __import__('_pickle')": f"imports '_pickle', {not_listed}",
            }
        )

    def test_plant_every_standard_module_not_on_the_list_fails(self) -> None:
        allowed = {"argparse", "contextlib", "dataclasses", "errno", "fcntl", "functools"}
        allowed |= {"hashlib", "hmac", "json", "os", "pathlib", "re", "secrets", "shlex"}
        allowed |= {"shutil", "signal", "sqlite3", "stat", "sys", "tempfile"}
        allowed |= {"time", "typing", "uuid"}
        refused = sorted(sys.stdlib_module_names - allowed - {"__future__"})
        self.plant("\n".join(f"import {name}" for name in [*refused, "invented_module"]))
        status, out = self.check()
        self.assertEqual(status, 1, out)
        for name in refused:
            self.assertIn(f"imports '{name}', a module not on the allowed list", out)
        self.assertIn("imports 'invented_module', outside the standard library", out)
        self.assertIn("imports 'collections', a module not on the allowed list", out)
        self.assertIn("imports 'importlib', a module not on the allowed list", out)
        self.assertIn("imports 'subprocess', a module not on the allowed list", out)

    def test_baseline_subprocess_is_allowed_in_signal_alone(self) -> None:
        signal = self.package / "signal.py"
        signal.write_text(signal.read_text("utf-8") + "\nimport subprocess\n", "utf-8")
        status, out = self.check()
        self.assertEqual(status, 0, out)
        self.plant("import subprocess")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        found = [line for line in out.splitlines() if line.startswith("axs/")]
        self.assertEqual(len(found), 1, out)
        self.assertIn("axs/rules.py", found[0])
        self.assertIn("imports 'subprocess', a module not on the allowed list", found[0])

    def test_only_the_configured_signal_launch_is_allowed(self) -> None:
        path = self.package / "signal.py"
        source = path.read_text("utf-8")
        extra = (
            'subprocess.run(["/usr/bin/true"], check=True)',
            'subprocess.Popen(["/usr/bin/true"])',
            "from subprocess import run as other",
            "import subprocess as other",
            "other = subprocess.Popen",
            'other = getattr(subprocess, "run")',
            'other = __import__("subprocess")',
            "environment.clear()",
            "list = tuple",
        )
        for line in extra:
            with self.subTest(line=line):
                path.write_text(source + "\n" + line + "\n", encoding="utf-8")
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn("axs/signal.py:", out)
                self.assertIn("signal launch", out)

    def test_changed_signal_launch_fails(self) -> None:
        path = self.package / "signal.py"
        source = path.read_text("utf-8")
        for old, new in (
            ("list(argv),", "list(argv), shell=True,"),
            ("list(argv),", '["/usr/bin/true"],'),
            ("target, argv in commands.items()", "target, argv in {}.items()"),
            ("    environment =", "    commands = {}\n    environment ="),
            ("    environment =", "    commands.clear()\n    environment ="),
            ("import subprocess", "import subprocess as other"),
            ("env=environment", "env=os.environ"),
            ('"AXS_FAULT"', '"OTHER"'),
            ("if key not in _WITHHELD", "if key in _WITHHELD"),
            ("stdin=subprocess.DEVNULL", "stdin=None"),
            ("stdout=subprocess.DEVNULL", "stdout=None"),
            ("stderr=subprocess.DEVNULL", "stderr=None"),
            ("start_new_session=True", "start_new_session=False"),
            ("close_fds=True", "close_fds=False"),
            ("subprocess.Popen(", "other("),
        ):
            with self.subTest(change=new):
                self.assertEqual(source.count(old), 1)
                path.write_text(source.replace(old, new), encoding="utf-8")
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn("axs/signal.py:", out)
                self.assertIn("signal launch", out)

    def test_plant_subprocess_taken_from_signal_fails(self) -> None:
        outside = "uses 'subprocess' outside the module it is allowed in"
        self.expect_each(
            {
                "from axs.signal import subprocess\nsubprocess.run(['true'])": outside,
                "from .signal import subprocess\nsubprocess.run(['true'])": outside,
                "from axs import signal as s\ns.subprocess.run(['true'])": outside,
                "import axs.signal\naxs.signal.subprocess.run(['true'])": outside,
                "from axs import signal as s\ngetattr(s, 'subprocess').run(['true'])": outside,
            }
        )

    def test_plant_a_star_import_or_a_bare_subprocess_outside_signal_fails(self) -> None:
        star = "a star import, which brings in names that are not written"
        outside = "uses 'subprocess' outside the module it is allowed in"
        self.expect_each(
            {
                "from axs.signal import *\nsubprocess.run(['true'])": star,
                "from .signal import *\nsubprocess.run(['true'])": star,
                "from json import *": star,
                "from .signal import *\nx = subprocess": outside,
                "subprocess = None": outside,
                "def f(subprocess): return subprocess": outside,
            }
        )

    def test_plant_the_signal_module_used_other_than_by_its_listed_names_fails(self) -> None:
        other = "uses the signal module other than by run"
        offers = "from the signal module, which offers only run"
        self.expect_each(
            {
                "from axs import signal\nsignal.Runner": other,
                "from axs import signal\nsignal.subprocess": other,
                "from axs import signal\nx = signal": other,
                "from axs import signal\ngetattr(signal, 'run')": other,
                "from axs import signal\ndef f(h=signal): pass": other,
                "from axs import signal\nhandles = [signal]": other,
                "from . import signal as s\ns._stop(x)": other,
                "from axs.signal import Runner": f"imports 'Runner' {offers}",
                "from .signal import _stop": f"imports '_stop' {offers}",
                "import axs.signal\naxs.signal.run(x, 1)": "imports the package by 'import axs'",
                "import axs": "imports the package by 'import axs'",
                "from axs import commons\ncommons.signal.run(x, 1)": "reaches the signal module as",
                "x = f.__defaults__": "uses '__defaults__', which reaches the import machinery",
                "x = f.__kwdefaults__": "uses '__kwdefaults__', which reaches the import",
                "x = f.__closure__": "uses '__closure__', which reaches the import machinery",
                "x = f.__code__": "uses '__code__', which reaches the import machinery",
            }
        )

    def test_plant_a_package_module_bound_other_than_at_the_top_level_fails(self) -> None:
        nested = "imports a package module other than at the top level"
        self.expect_each(
            {
                "class C:\n    from axs import signal\nX = C.signal._stop": nested,
                "class C:\n    from axs import signal\n    def m(self):\n"
                "        return self.signal._stop": nested,
                "class C:\n    class D:\n        from axs import signal\n"
                "X = C.D.signal._stop": nested,
                "class C:\n    from axs import commons\nX = C.commons.signal._stop": nested,
                "class C:\n    from axs import signal as s\nX = C.s._stop": nested,
                "import signal\ndef f():\n    from axs import signal\n"
                "    return signal._stop": nested,
                "if x:\n    from axs import signal\nsignal._stop": nested,
                "try:\n    from . import commons\nexcept ImportError:\n    pass": nested,
                "x = [__import__ for _ in [1]]\ndef g():\n    from . import signal": nested,
            }
        )

    def test_plant_the_signal_module_under_another_binding_or_scope_fails(self) -> None:
        other = "uses the signal module other than by run"
        rebinds = "a package module's name, another way"
        reaches = "reaches the signal module as an attribute"
        package = "uses a package module other than by an attribute"
        self.expect_each(
            {
                "from axs import signal\nimport signal\nsignal.signal(signal.SIGTERM, 0)": rebinds,
                "import signal\nfrom axs import signal\nsignal._stop": rebinds,
                "from axs import signal\nsignal._stop\nimport signal": other,
                "from axs import signal\nif x:\n    import signal\nsignal.SIGTERM": rebinds,
                "from axs import signal\nimport signal\nfrom axs import signal\n"
                "signal._stop": other,
                "from axs import signal\ndef f():\n    global signal\n    import signal\n"
                "signal.SIGTERM": rebinds,
                "from axs import signal\ndef f():\n    return signal._stop\nimport signal": other,
                "from axs import signal\nimport signal\ndef f():\n    return signal._stop\n"
                "from axs import signal": rebinds,
                "from axs import signal\ntry:\n    import signal\nexcept ImportError:\n    pass\n"
                "signal._stop": rebinds,
                "from axs import signal; import signal; signal._stop": other,
                "from axs import signal\ndef f(h=signal._stop):\n    import signal\n": other,
                "from axs import signal\nclass C:\n    import signal\n    def m(self):\n"
                "        return signal._stop": rebinds,
                "from axs import signal\nx = [signal._stop for _ in [1]]": other,
                "from axs import signal\nx = [1 for signal in [1]]": rebinds,
                "from axs import signal\nclass C:\n    x = signal._stop\n    import signal": other,
                "from axs import signal\ndef f():\n    def g():\n"
                "        nonlocal signal\n": rebinds,
                "from axs import signal\ndef f():\n    class C:\n        signal = 1\n"
                "    return signal._stop": other,
                "from . import commons\ncommons.signal._stop": reaches,
                "from axs import commons\ncommons.store.signal": reaches,
                "from axs import commons as signal\nsignal.signal": reaches,
                "from axs import commons\nc = commons\nc.signal._stop": package,
                "from axs import commons\nvars(commons)['signal']._stop": package,
                "from axs import commons\ndef f(m=commons):\n    return m.signal": package,
                "from axs import signal\n@signal._stop\ndef f():\n    import signal\n": other,
                "from axs import signal\nf = lambda signal=signal: signal._stop": other,
                "from axs import signal\ndef f():\n    import signal\n"
                "    signal.signal(signal.SIGTERM, signal.SIG_DFL)": rebinds,
                "from axs import signal\ndef f(signal):\n    return signal.SIGTERM": rebinds,
            }
        )

    def test_baseline_signal_on_other_bases_and_the_standard_module_passes(
        self,
    ) -> None:
        cases = (
            "import signal as standard\ndef f():\n    import signal\n"
            "    signal.signal(signal.SIGTERM, signal.SIG_DFL)",
            "import signal as standard\ndef f(m):\n    return m.signal\nf(standard)",
            "class C:\n    signal = 1\nC.signal",
            "def f(row):\n    return row.signal",
        )
        for line in cases:
            with self.subTest(line=line):
                self.tearDown()
                self.setUp()
                self.plant(line)
                status, out = self.check()
                self.assertEqual(status, 0, out)

    def test_baseline_the_signal_module_by_its_listed_names_passes(self) -> None:
        self.plant(
            "from axs import signal\n"
            "from axs import signal as s\n"
            "from . import signal as t\n"
            "from axs.signal import run\n"
            "from .signal import run as start\n"
            "signal.run(['true'], 1.0)\n"
            "s.run(['true'], 1.0)\n"
            "t.run(['true'], 1.0)\n"
            "import signal as standard\n"
            "standard.signal(standard.SIGTERM, standard.SIG_DFL)"
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_each_name_that_runs_another_program_fails(self) -> None:
        spec = importlib.util.spec_from_file_location("closure", TOOLS / "closure.py")
        assert spec is not None and spec.loader is not None
        closure = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(closure)
        families = {f"{f}{s}" for f in ("exec", "spawn") for s in ("l", "le", "lp", "lpe")}
        families |= {f"{f}{s}" for f in ("exec", "spawn") for s in ("v", "ve", "vp", "vpe")}
        expected = families | {"system", "popen", "posix_spawn", "posix_spawnp", "startfile"}
        expected |= {"fexecve", "_execvpe", "_spawnvef"}
        self.assertEqual(len(expected), 24)
        self.assertEqual(closure.RUNS - expected, frozenset())
        runs = "which runs another program"
        self.expect_each({f"import os\nos.{n}(x)": f"uses '{n}', {runs}" for n in expected})

    def test_plant_a_name_that_runs_another_program_or_loads_an_extension_fails(self) -> None:
        runs = "which runs another program"
        cases = {
            f"import os\nos.{name}(x)": f"uses '{name}', {runs}"
            for name in ("system", "popen", "posix_spawn", "posix_spawnp", "startfile")
        }
        cases |= {f"import os\nos.exec{s}(x)": f"uses 'exec{s}', {runs}" for s in ("l", "vpe")}
        cases |= {f"import os\nos.spawn{s}(x)": f"uses 'spawn{s}', {runs}" for s in ("v", "lpe")}
        cases["from os import system"] = f"uses 'system', {runs}"
        for name in ("fexecve", "_execvpe", "_spawnvef"):
            cases[f"import os\nos.{name}(x)"] = f"uses '{name}', {runs}"
        cases["breakpoint()"] = "uses 'breakpoint', which starts a debugger or a hook"
        cases["import sys\nsys.breakpointhook()"] = "uses 'breakpointhook', which starts a debugger"
        cases["import os\ngetattr(os, 'execv')(x)"] = f"uses 'execv', {runs}"
        extension = "which loads a SQLite extension"
        cases["import sqlite3\nsqlite3.connect(x).enable_load_extension(True)"] = (
            f"uses 'enable_load_extension', {extension}"
        )
        cases["import sqlite3\nsqlite3.connect(x).load_extension('e')"] = (
            f"uses 'load_extension', {extension}"
        )
        self.expect_each(cases)

    def test_baseline_each_module_on_the_allowed_list_passes(self) -> None:
        self.plant(
            "import argparse, contextlib, dataclasses, errno, fcntl, functools, hashlib, hmac\n"
            "import json, os, os.path, pathlib, re, secrets, shlex, shutil, signal, sqlite3\n"
            "import stat, sys, tempfile, time, typing, uuid\n"
            "from collections.abc import Mapping\n"
            "from importlib import resources\n"
            "from json import decoder"
        )
        status, out = self.check()
        self.assertEqual(status, 0, out)

    def test_plant_aliased_dynamic_import_fails(self) -> None:
        self.plant("from importlib import import_module as load\nload('requests')")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("'requests'", out)

    def test_plant_aliased_import_dunder_resolves_no_relative_name(self) -> None:
        self.plant("from builtins import __import__ as load\nload('.rules')")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("computed name", out)

    def test_plant_keyword_dynamic_import_fails(self) -> None:
        self.plant("import importlib\nimportlib.import_module(name='requests')")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("'requests'", out)

    def test_plant_relative_dynamic_import_above_the_package_fails(self) -> None:
        self.plant("import importlib\nimportlib.import_module('..requests', 'axs')")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("computed name", out)

    def test_plant_import_function_used_other_than_by_a_call_fails(self) -> None:
        for line in (
            "import importlib\nload = importlib.import_module\nload('requests')",
            "import builtins\nload = builtins.__import__",
            "from importlib import import_module as load\nused = [load]",
        ):
            with self.subTest(line=line):
                self.tearDown()
                self.setUp()
                self.plant(line)
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn("an import function used other than by a direct call", out)

    def test_plant_an_import_function_name_bound_any_other_way_fails(self) -> None:
        cases: dict[str, tuple[str, str]] = {}
        for name, form, position in itertools.product(NAMES, binding_forms(), POSITIONS):
            module = f"g{len(cases)}"
            text = position(form.format(n=name))
            (self.package / f"{module}.py").write_text(HEADER + text + "\n", encoding="utf-8")
            cases[module] = (name, text)
        status, out = self.check()
        self.assertEqual(status, 1, out)
        for module, (name, text) in cases.items():
            with self.subTest(module=module, text=text):
                self.assertRegex(
                    out, rf"axs/{module}\.py:\d+: '{re.escape(name)}' names an import function"
                )

    def test_plant_shadowed_import_bindings_fail(self) -> None:
        for text in (
            "def outer():\n    load = lambda name: name\n    def inner():\n"
            "        from importlib import import_module as load\n"
            "        return load('requests')\n    return inner",
            "class Holder:\n    value = import_module('requests')\n    import_module = 1",
        ):
            with self.subTest(text=text):
                self.tearDown()
                self.setUp()
                self.plant("from importlib import import_module\n" + text)
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn("imports 'requests', outside the standard library", out)

    def test_plant_alias_read_where_no_local_binding_hides_it_fails(self) -> None:
        for line in (
            "def default(x=load):\n    return x",
            "class Holder:\n    load = 1\n    def method(self):\n        return load",
            "def rebinds():\n    global load\n    load = 2\n    return load",
            "names = [load for x in (1, 2)]",
            "def free():\n    return load",
        ):
            with self.subTest(line=line):
                self.tearDown()
                self.setUp()
                self.plant("from importlib import import_module as load\n" + line)
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn("an import function used other than by a direct call", out)

    def test_plant_import_function_named_in_a_string_fails(self) -> None:
        for line in (
            "import importlib\ngetattr(importlib, 'import_module')('requests')",
            "import builtins\ngetattr(builtins, '__import__')('requests')",
        ):
            with self.subTest(line=line):
                self.tearDown()
                self.setUp()
                self.plant(line)
                status, out = self.check()
                self.assertEqual(status, 1, out)
                self.assertIn("an import function named in a string", out)

    def test_plant_syntax_error_is_unreadable_input(self) -> None:
        self.plant("def broken(:")
        status, out = self.check()
        self.assertEqual(status, 2, out)
        self.assertIn("cannot read axs/rules.py", out)

    def test_plant_declared_dependency_fails(self) -> None:
        pyproject = self.package.parents[1] / "pyproject.toml"
        text = pyproject.read_text("utf-8").replace(
            "dependencies = []", 'dependencies = ["requests"]'
        )
        self.assertIn('dependencies = ["requests"]', text)
        pyproject.write_text(text, encoding="utf-8")
        status, out = self.check()
        self.assertEqual(status, 1, out)
        self.assertIn("dependencies is not empty", out)


if __name__ == "__main__":
    unittest.main()
