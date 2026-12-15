#!/usr/bin/env python3
"""Sweep the "must stay true" sentences no test holds; exit 1 if a sweep fails or did not run."""

from __future__ import annotations

import argparse
import ast
import importlib
import itertools
import json
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PURE = ("rules", "record", "canonical")
IO_CALLS = {"open", "exec", "eval", "compile", "__import__", "input", "print", "breakpoint"}
REACHABLE = {"__init__", "rules", "record", "canonical", "outcome", "vocabulary"}
STDLIB_ALLOWED = {
    "__future__",
    "collections.abc",
    "dataclasses",
    "errno",
    "hashlib",
    "hmac",
    "json",
    "re",
    "typing",
}
VOCABULARY_ALLOWED = {"__future__", "importlib.resources", "json", "re", "typing"}
UNRUN = {"unsupported_platform"}
PATH_ARGUMENTS = {
    "--enrollment": "AXS-1 3.4: a participant names its enrollment file",
    "--commons": "AXS-1 6.2: the operator names the commons folder",
}
LAUNCHER = """
import os, sys
log, token, src, *args = sys.argv[1:]
fd = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
def hook(event, eargs):
    try:
        text = repr(eargs)
    except Exception:
        return
    if token in text:
        os.write(fd, (event + "\\n").encode())
sys.path.insert(0, src)
from axs.cli import main
sys.addaudithook(hook)
sys.exit(main(args))
"""


class SweepFailedError(Exception):
    """A sweep found what the sentence forbids."""


@dataclass
class Template:
    positionals: list[str]
    options: dict[str, str] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)
    participant: bool = True


def sweep_dependencies(src: Path) -> str:
    """The package declares no dependency and imports nothing outside the standard library."""
    project = tomllib.loads((src.parent / "pyproject.toml").read_text("utf-8"))["project"]
    if project.get("dependencies", []) != []:
        raise SweepFailedError(f"pyproject declares dependencies: {project.get('dependencies')}")
    if project.get("optional-dependencies"):
        raise SweepFailedError("pyproject declares optional dependencies")
    outside: list[str] = []
    files = sorted((src / "axs").glob("*.py"))
    if not (src / "axs" / "__init__.py").is_file() or not (src / "axs" / "cli.py").is_file():
        raise SweepFailedError(f"no axs package under {src}")
    for path in files:
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            elif isinstance(node, ast.Call):
                names = dynamic_import(node)
            for name in names:
                top = name.split(".")[0]
                if top != "axs" and top not in sys.stdlib_module_names:
                    outside.append(f"{path.name}:{getattr(node, 'lineno', 0)} imports {name}")
    if outside:
        raise SweepFailedError("imports outside the standard library: " + "; ".join(outside))
    return f"dependencies = [], {len(files)} modules import only the standard library and axs"


def dynamic_import(node: ast.Call) -> list[str]:
    """import_module("name") or __import__("name") with a literal name, as closure.py reads it."""
    func = node.func
    called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
    first = node.args[0] if node.args else None
    literal = isinstance(first, ast.Constant) and isinstance(first.value, str)
    if called in ("import_module", "__import__") and literal and isinstance(first, ast.Constant):
        return [str(first.value)]
    return []


def imported(node: ast.Import | ast.ImportFrom) -> list[tuple[str, str]]:
    """Each import as (module, the name it binds); a relative import resolves inside axs."""
    if isinstance(node, ast.Import):
        return [(alias.name, alias.name) for alias in node.names]
    module = node.module or ""
    if node.level:
        module = "axs" + (f".{module}" if module else "")
    return [(module, alias.name) for alias in node.names]


def sweep_pure(src: Path) -> str:
    """Nothing the deciding modules reach reads or writes, but the vocabulary loaded once."""
    found: list[str] = []
    seen: list[str] = []
    queue = ["__init__", *PURE]
    while queue:
        module = queue.pop(0)
        if module in seen:
            continue
        seen.append(module)
        if module not in REACHABLE:
            found.append(f"a deciding module reaches axs.{module}")
            continue
        allowed = VOCABULARY_ALLOWED if module == "vocabulary" else STDLIB_ALLOWED
        tree = ast.parse((src / "axs" / f"{module}.py").read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in IO_CALLS | {"__builtins__"}:
                found.append(f"{module}.py:{node.lineno} names {node.id}")
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            for name, bound in imported(node):
                if name == "axs":
                    queue.append(bound)
                elif name.startswith("axs."):
                    queue.append(name.split(".")[1])
                elif name not in allowed and f"{name}.{bound}" not in allowed:
                    found.append(f"{module}.py:{node.lineno} imports {name} ({bound})")
    found += loader_calls(src, seen)
    if found:
        raise SweepFailedError("I/O in the deciding modules: " + "; ".join(found))
    return (
        f"axs/__init__ and {', '.join(PURE)} reach "
        f"{', '.join(m for m in seen if m not in (*PURE, '__init__'))}: standard library "
        "within the allowlist, no I/O built-in; in axs.vocabulary one function of the allowed "
        f"shape uses importlib, only in {READ}, and is called once at top level"
    )


def importlib_names(tree: ast.Module) -> set[str]:
    """The names vocabulary.py binds to importlib or a part of it, under any alias."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {
                a.asname or a.name.split(".")[0]
                for a in node.names
                if a.name.startswith("importlib")
            }
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("importlib"):
            names |= {a.asname or a.name for a in node.names}
    return names


def initialised_once(tree: ast.Module, reader: str) -> bool:
    """The reader is named once: a bare call that is a whole top-level assignment value."""
    named = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == reader]
    direct = [
        s.value
        for s in tree.body
        if isinstance(s, ast.Assign | ast.AnnAssign)
        and isinstance(s.value, ast.Call)
        and isinstance(s.value.func, ast.Name)
        and s.value.func.id == reader
        and not s.value.args
        and not s.value.keywords
    ]
    return len(named) == 1 and len(direct) == 1 and direct[0].func is named[0]


NOT_IN_READER = (
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.comprehension,
    ast.Lambda,
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.IfExp,
    ast.NamedExpr,
    ast.Try,
    ast.With,
    ast.AsyncWith,
    ast.Yield,
    ast.YieldFrom,
    ast.Await,
    ast.Global,
    ast.Nonlocal,
)
READ_CHAIN = {"files", "joinpath", "read_text"}
READ = 'files("axs").joinpath("vocabulary.json").read_text(encoding="utf-8")'


def chain_root(node: ast.expr) -> ast.expr:
    while isinstance(node, ast.Attribute | ast.Call | ast.Subscript):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node


def named(node: ast.expr, names: set[str]) -> bool:
    return isinstance(node, ast.Name) and node.id in names


def reader_shape(reader: ast.FunctionDef, bound: set[str]) -> list[str]:
    """The reader's allowed shape: plain statements, one read_text, calls from a fixed list."""
    found = []
    if reader.decorator_list or ast.unparse(reader.args):
        found.append("takes arguments or decorators")
    for i, statement in enumerate(reader.body):
        docstring = i == 0 and isinstance(statement, ast.Expr)
        docstring = docstring and isinstance(getattr(statement, "value", None), ast.Constant)
        guard = statement if isinstance(statement, ast.If) and not statement.orelse else None
        if not (
            docstring or guard or isinstance(statement, ast.Assign | ast.AnnAssign | ast.Return)
        ):
            found.append(f"l.{statement.lineno} is a {type(statement).__name__}")
        elif guard is not None and [type(b) for b in guard.body] != [ast.Raise]:
            found.append(f"l.{statement.lineno} is a condition that does more than raise")
    for node in ast.walk(reader):
        if node is not reader and isinstance(node, NOT_IN_READER):
            found.append(f"l.{getattr(node, 'lineno', reader.lineno)} has a {type(node).__name__}")
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        allowed = (
            (isinstance(f, ast.Name) and f.id in {"isinstance", "RuntimeError"})
            or (
                isinstance(f, ast.Attribute)
                and f.attr == "loads"
                and named(chain_root(f), {"json"})
            )
            or (isinstance(f, ast.Attribute) and f.attr == "get" and isinstance(f.value, ast.Name))
            or (
                isinstance(f, ast.Attribute)
                and f.attr in READ_CHAIN
                and named(chain_root(f), bound)
            )
        )
        if not allowed:
            found.append(f"l.{node.lineno} calls {ast.unparse(f)}")
    reads = [n for n in ast.walk(reader) if isinstance(n, ast.Attribute) and n.attr == "read_text"]
    if len(reads) != 1:
        found.append(f"{len(reads)} read_text calls, one is allowed")
    roots = [n for n in ast.walk(reader) if isinstance(n, ast.Name) and n.id in bound]
    expected = {ast.unparse(ast.parse(f"{root}.{READ}", mode="eval")) for root in bound}
    read = [n for n in ast.walk(reader) if isinstance(n, ast.Call) and ast.unparse(n) in expected]
    if len(roots) != 1 or len(read) != 1 or chain_root(read[0]) is not roots[0]:
        found.append(f"importlib is used other than in the one read {READ}")
    return [f"vocabulary.py reader {reader.name}: {f}" for f in found]


def loader_calls(src: Path, modules: list[str]) -> list[str]:
    """axs.vocabulary reads in one function, called once at top level, named nowhere else."""
    tree = ast.parse((src / "axs" / "vocabulary.py").read_text("utf-8"))
    bound = importlib_names(tree)
    users: dict[str, ast.AST] = {}
    outside = 0
    for statement in tree.body:
        uses = [n for n in ast.walk(statement) if isinstance(n, ast.Name) and n.id in bound]
        if isinstance(statement, ast.FunctionDef) and uses:
            users[statement.name] = statement
        elif not isinstance(statement, ast.Import | ast.ImportFrom):
            outside += len(uses)
    found = []
    if len(users) != 1 or outside:
        found.append(
            f"vocabulary.py uses importlib in {len(users)} function(s) and {outside} other "
            "place(s); one reading function is allowed"
        )
    loaders = set(users)
    for reader in users.values():
        found += reader_shape(reader, bound) if isinstance(reader, ast.FunctionDef) else []
    found += [
        f"vocabulary.py must call its reader {name} once, as a top-level initialiser"
        for name in sorted(loaders)
        if not initialised_once(tree, name)
    ]
    found += [
        f"vocabulary.py:{node.lineno} names the reader {node.value} in a string"
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and node.value in loaders
    ]
    for module in modules:
        if module == "vocabulary":
            continue
        for node in ast.walk(ast.parse((src / "axs" / f"{module}.py").read_text("utf-8"))):
            names = {getattr(node, "attr", None), getattr(node, "id", None)}
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                names.add(node.value)
            if isinstance(node, ast.ImportFrom):
                names |= {a.name for a in node.names}
            for name in names & loaders:
                found.append(f"{module}.py:{getattr(node, 'lineno', 0)} names the reader {name}")
    return found


def axs(src: Path, home: Path, *args: str) -> dict[str, object]:
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(src), "HOME": str(home)}
    done = subprocess.run(
        [sys.executable, "-P", "-m", "axs", *args],
        capture_output=True,
        env=env,
        timeout=60,
        check=False,
    )
    reply: dict[str, object] = json.loads(done.stdout)
    if done.returncode != 0:
        raise SweepFailedError(f"setup `axs {' '.join(args)}` ended {done.returncode}: {reply}")
    return reply


Commands = dict[str, tuple[argparse.ArgumentParser, list[argparse.Action]]]


def parser_arguments(src: Path) -> Commands:
    sys.path.insert(0, str(src))
    try:
        cli = importlib.import_module("axs.cli")
    finally:
        sys.path.remove(str(src))
    top = cli._parser()
    found: Commands = {}

    def walk(parser: argparse.ArgumentParser, prefix: str) -> None:
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                for name, sub in action.choices.items():
                    walk(sub, f"{prefix} {name}".strip())
        if prefix:
            subs = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
            if not subs:
                found[prefix] = (parser, [a for a in parser._actions if a.nargs != 0])

    walk(top, "")
    return found


def sweep_paths(src: Path) -> str:
    """No argument but an enrollment file or a commons folder is ever opened as a path."""
    with tempfile.TemporaryDirectory(prefix="axs-sweep-") as tmp:
        base = Path(tmp)
        home = base / "home"
        home.mkdir()
        commons = base / "commons"
        axs(src, home, "init", "--commons", str(commons), "--name", "sweep")
        for name in ("alpha", "beta"):
            axs(src, home, "enroll", name, "--commons", str(commons))
        alpha = str(commons / "enrollments" / "alpha.json")
        beta = str(commons / "enrollments" / "beta.json")
        submit = ["submit", "--to", "beta", "--kind", "request", "--body", "x"]
        axs(src, home, *submit, "--enrollment", alpha)
        axs(src, home, "worklist", "--enrollment", beta)
        (commons / "work" / "beta" / "outgoing" / "doc.txt").write_text("doc")
        put = axs(src, home, "artifact", "put", "doc.txt", "--enrollment", beta)
        stored = put.get("artifact")
        if not isinstance(stored, dict):
            raise SweepFailedError(f"artifact put replied without an artifact: {put}")
        digest = str(stored["sha256"])
        marker = "sweep-sentinel-7f3c"
        sentinel = base / marker / "probe.txt"
        sentinel.parent.mkdir()
        sentinel.write_text("sentinel")
        fresh = itertools.count()
        templates: dict[str, Callable[[], Template]] = {
            "version": lambda: Template([], participant=False),
            "demo": lambda: Template([], participant=False),
            "setup": lambda: Template(
                ["one", "two"],
                {"--commons": str(base / f"new-{next(fresh)}"), "--name": "x"},
                participant=False,
            ),
            "check": lambda: Template([]),
            "ask": lambda: Template(["alpha", "x"]),
            "answer": lambda: Template(["alpha-1", "x"]),
            "whoami": lambda: Template([]),
            "submit": lambda: Template([], {"--to": "alpha", "--kind": "note", "--body": "x"}),
            "resubmit": lambda: Template(["00000000-0000-4000-8000-000000000000"]),
            "discard": lambda: Template(["00000000-0000-4000-8000-000000000000"]),
            "drafts": lambda: Template([]),
            "worklist": lambda: Template([]),
            "receive": lambda: Template(["alpha-1"]),
            "receipt": lambda: Template(["alpha-1"]),
            "await": lambda: Template(["alpha-1"], {"--until": "presented", "--seconds": "0"}),
            "watch": lambda: Template([], {"--seconds": "0"}),
            "read": lambda: Template(["alpha-1"]),
            "pending": lambda: Template([]),
            "artifact put": lambda: Template(["doc.txt"]),
            "artifact get": lambda: Template([digest]),
            "signal": lambda: Template(["alpha"]),
            "init": lambda: Template(
                [],
                {"--commons": str(base / f"new-{next(fresh)}"), "--name": "x"},
                participant=False,
            ),
            "enroll": lambda: Template(
                [f"p{next(fresh)}"], {"--commons": str(commons)}, participant=False
            ),
            "set-signal": lambda: Template(
                ["alpha"], {"--commons": str(commons)}, ["--none"], participant=False
            ),
            "status": lambda: Template([]),
            "audit": lambda: Template([]),
        }
        read_from = {"--since": "0"}
        forms: dict[tuple[str, str], Callable[[], Template]] = {
            ("read", "--exchange"): lambda: Template([]),
            ("read", "--since"): lambda: Template([]),
            ("read", "--limit"): lambda: Template([], dict(read_from)),
            # Section 6.1: the filters go with --since, not with a RECORD.
            **{
                ("read", option): lambda: Template([], dict(read_from))
                for option in ("--author", "--kind", "--subject-contains", "--text")
            },
            ("status", "--commons"): lambda: Template([], participant=False),
            ("audit", "--commons"): lambda: Template([], participant=False),
        }
        commands = parser_arguments(src)
        missing = sorted(set(commands) - set(templates))
        if missing:
            raise SweepFailedError(f"commands with no probe template: {missing}")
        touched: list[str] = []
        allowed: list[str] = []
        probes = 0
        for command, (parser, actions) in sorted(commands.items()):
            for action in actions:
                label = action.option_strings[0] if action.option_strings else action.dest
                at = Probe(src, home, base, marker, sentinel, beta)
                form = forms.get((command, label), templates[command])
                hits = at.run(command, parser, action, form())
                probes += 1
                if hits and label in PATH_ARGUMENTS:
                    allowed.append(f"{command} {label}")
                elif hits:
                    touched.append(f"{command} {label} ({', '.join(sorted(set(hits)))})")
        named = probe_named_ref(commands, Probe(src, home, base, marker, sentinel, beta), digest)
        probes += named is not None
        touched += [named] if named else []
        if touched:
            raise SweepFailedError("arguments opened as paths: " + "; ".join(touched))
        return (
            f"{probes} arguments of {len(commands)} commands probed; by the audit events they "
            f"raised (a bare stat raises none), opened as paths only: {', '.join(allowed)} "
            f"({'; '.join(f'{k}: {v}' for k, v in PATH_ARGUMENTS.items())})"
        )


def probe_named_ref(commands: Commands, at: Probe, digest: str) -> str | None:
    """The name half of `--ref SHA256:NAME` (AXS-1 4.1, 6.1): never looked up as a path.
    Returns None when no probe ran, "" when the name was not touched, else what touched it."""
    parser, actions = commands["submit"]
    ref = next((a for a in actions if "--ref" in a.option_strings), None)
    if ref is None:
        return None
    template = Template([], {"--to": "alpha", "--kind": "note", "--body": "x"})
    hits = at.run("submit", parser, ref, template, holding=f"{digest}:{at.sentinel}")
    return f"submit --ref SHA256:NAME ({', '.join(sorted(set(hits)))})" if hits else ""


@dataclass
class Probe:
    src: Path
    home: Path
    base: Path
    token: str
    sentinel: Path
    enrollment: str

    def run(
        self,
        command: str,
        parser: argparse.ArgumentParser,
        action: argparse.Action,
        template: Template,
        holding: str | None = None,
    ) -> list[str]:
        """Run COMMAND with ACTION given the sentinel's path (or HOLDING, a value that holds it);
        return the audit events naming it."""
        if template.participant:
            template.options.setdefault("--enrollment", self.enrollment)
        positionals = list(template.positionals)
        if action.option_strings:
            for group in parser._mutually_exclusive_groups:
                if action in group._group_actions:
                    for other in group._group_actions:
                        for option in other.option_strings:
                            template.options.pop(option, None)
                            if option in template.flags:
                                template.flags.remove(option)
            template.options[action.option_strings[0]] = holding or str(self.sentinel)
        else:
            names = [a.dest for a in parser._actions if not a.option_strings and a.nargs != 0]
            index = names.index(action.dest)
            while len(positionals) <= index:
                positionals.append("x")
            positionals[index] = str(self.sentinel)
        argv = [*command.split(), *positionals]
        for option, value in template.options.items():
            argv += [option, value]
        argv += template.flags
        log = self.base / "hits.log"
        log.unlink(missing_ok=True)
        done = subprocess.run(
            [sys.executable, "-I", "-c", LAUNCHER, str(log), self.token, str(self.src), *argv],
            capture_output=True,
            env={"PATH": "/usr/bin:/bin", "HOME": str(self.home)},
            timeout=60,
            check=False,
        )
        try:
            reply = json.loads(done.stdout)
        except json.JSONDecodeError:
            reply = None
        failure = reply.get("failure") if isinstance(reply, dict) else None
        code = failure.get("code") if isinstance(failure, dict) else None
        usage = reply.get("usage") if isinstance(reply, dict) else None
        refused_form = done.returncode == 64 and str(self.sentinel) not in str(usage)
        if (
            done.returncode not in (0, 1, 2, 3, 4, 64)
            or not isinstance(reply, dict)
            or (done.returncode in (2, 3, 4, 64)) != (reply.get("ok") is False)
            or code in UNRUN
            or refused_form
        ):
            raise SweepFailedError(
                f"probe `axs {' '.join(argv)}` did not run: exit {done.returncode}, "
                f"{done.stdout[:200]!r} {done.stderr[-200:]!r}"
            )
        return log.read_text().split() if log.exists() else []


SWEEPS: dict[str, tuple[str, Callable[[Path], str]]] = {
    "S1": ("the package has no dependencies", sweep_dependencies),
    "S2": ("the deciding modules read and write nothing", sweep_pure),
    "S3": ("no command takes a path from a participant", sweep_paths),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Each sweep defends one sentence of CONTRIBUTING's 'What must stay true' that no "
        "test held. S3 runs every argument of every command with an absolute "
        "path to a sentinel file and records, through an audit hook, whether it was touched.",
    )
    parser.add_argument("--src", type=Path, default=ROOT / "src", help="folder holding axs")
    parser.add_argument("--only", default="", help="comma-separated sweep names")
    options = parser.parse_args(argv)
    only = {n for n in options.only.split(",") if n}
    if only - set(SWEEPS):
        print(f"no such sweeps: {sorted(only - set(SWEEPS))}", file=sys.stderr)
        return 2
    src = options.src.resolve()
    failed = 0
    for name, (title, sweep) in SWEEPS.items():
        if only and name not in only:
            continue
        try:
            print(f"PASS {name} {title}: {sweep(src)}", flush=True)
        except SweepFailedError as failure:
            failed += 1
            print(f"FAIL {name} {title}: {failure}", flush=True)
        except Exception as error:
            failed += 1
            print(f"FAIL {name} {title}: did not run: {type(error).__name__}: {error}", flush=True)
    print(f"{'FAIL' if failed else 'PASS'}: {failed} sweep(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
