"""Check that src/axs imports only listed standard-library modules and itself, and no dependency."""

from __future__ import annotations

import ast
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "axs"
STANDARD = frozenset(
    {"__future__", "argparse", "collections.abc", "contextlib", "dataclasses", "errno", "fcntl"}
    | {"functools", "hashlib", "hmac", "json", "os", "pathlib", "re", "secrets", "shlex"}
    | {"shutil", "signal", "sqlite3", "stat", "sys", "tempfile", "time", "typing", "uuid"}
)
SIGNAL = f"{PACKAGE}/signal.py"
ALSO = {SIGNAL: frozenset({"subprocess"})}
SIGNAL_NAMES = frozenset({"run"})
DYNAMIC = {"__import__", "import_module"}
REFLECTION = frozenset(
    {"__builtins__", "__globals__", "__loader__", "__spec__", "__subclasses__"}
    | {"meta_path", "modules", "path_hooks", "path_importer_cache"}
    | {"__closure__", "__code__", "__defaults__", "__kwdefaults__"}
)
RUNS = frozenset(
    {"system", "popen", "posix_spawn", "posix_spawnp", "startfile", "fexecve"}
    | {"_execvpe", "_spawnvef"}
    | {f"exec{s}" for s in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
    | {f"spawn{s}" for s in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")}
)
EXTENSIONS = frozenset({"enable_load_extension", "load_extension"})
DEBUGGERS = frozenset({"breakpoint", "breakpointhook"})
CONFINED = frozenset().union(*ALSO.values())
RESOURCES = frozenset({"as_file", "files"})


def top(name: str) -> str:
    """The first component of a dotted module name."""
    return name.split(".", 1)[0]


def text(node: ast.expr | None) -> str | None:
    """The value of a string constant, else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def argument(call: ast.Call, position: int, keyword: str) -> ast.expr | None:
    """The argument a call passes at a position or by keyword."""
    if len(call.args) > position:
        return call.args[position]
    return next((k.value for k in call.keywords if k.arg == keyword), None)


def resolve(name: str, package: str | None) -> str | None:
    """The absolute name a relative import_module name resolves to, or None."""
    level = len(name) - len(name.lstrip("."))
    if level == 0:
        return name
    parts = (package or "").split(".")
    if not package or level > len(parts):
        return None
    return ".".join([*parts[: len(parts) - level + 1], name[level:]]).rstrip(".")


def dynamic_names(tree: ast.AST) -> dict[str, str]:
    """The bare names under which this module can call an import function, to that function."""
    names = {name: name for name in DYNAMIC}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in {"importlib", "builtins"}:
            names.update({a.asname: a.name for a in node.names if a.name in DYNAMIC and a.asname})
    return names


NAMED = tuple(
    getattr(ast, kind)
    for kind in (
        "FunctionDef",
        "AsyncFunctionDef",
        "ClassDef",
        "ExceptHandler",
        "MatchAs",
        "MatchStar",
        "TypeVar",
        "ParamSpec",
        "TypeVarTuple",
    )
    if hasattr(ast, kind)
)


def other_bindings(tree: ast.AST) -> list[tuple[str, int]]:
    """Every name the module binds, with its line, except bindings to an import function."""
    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            found.append((node.id, line))
        elif isinstance(node, ast.arg):
            found.append((node.arg, line))
        elif isinstance(node, NAMED) and isinstance(node.name, str):
            found.append((node.name, line))
        elif isinstance(node, ast.MatchMapping) and node.rest:
            found.append((node.rest, line))
        elif isinstance(node, ast.Import | ast.ImportFrom):
            source = node.module if isinstance(node, ast.ImportFrom) else None
            found += [
                ((a.asname or a.name).split(".")[0], line)
                for a in node.names
                if not (source in {"importlib", "builtins"} and a.name in DYNAMIC)
            ]
    return found


def resources_names(tree: ast.AST) -> set[str]:
    """The names this module binds to importlib.resources."""
    return {
        a.asname or a.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "importlib" and node.level == 0
        for a in node.names
        if a.name == "resources"
    }


def allowed(name: str, also: frozenset[str]) -> bool:
    """Whether a module is axs, or on the list of standard-library modules, or inside one."""
    listed = STANDARD | also
    return top(name) == PACKAGE or any(name == m or name.startswith(f"{m}.") for m in listed)


def statement_imports(node: ast.AST) -> list[str]:
    """The modules an import statement imports; from importlib import resources is none."""
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if not isinstance(node, ast.ImportFrom) or node.level:
        return []
    if node.module == "importlib" and all(a.name == "resources" for a in node.names):
        return []
    return [str(node.module)]


def used_name(node: ast.AST) -> str | None:
    """The name a node uses or imports, as a name, an attribute or a string, or None."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.alias):
        return node.name
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def refused_use(node: ast.AST) -> str | None:
    """Why a name a node uses is refused, or None."""
    name = used_name(node)
    if name in REFLECTION:
        return f"uses '{name}', which reaches the import machinery"
    if name in RUNS:
        return f"uses '{name}', which runs another program"
    if name in EXTENSIONS:
        return f"uses '{name}', which loads a SQLite extension"
    if name in DEBUGGERS:
        return f"uses '{name}', which starts a debugger or a hook"
    return None


def confined_use(node: ast.AST, also: frozenset[str]) -> str | None:
    """A module allowed in one module alone, taken elsewhere as an imported name or attribute."""
    names: list[str | None] = []
    if isinstance(node, ast.ImportFrom):
        names = [a.name for a in node.names]
    elif isinstance(node, ast.Name | ast.Attribute | ast.Constant):
        names = [used_name(node)]
    return next((n for n in names if n in CONFINED and n not in also), None)


def unpacked(call: ast.Call) -> bool:
    """Whether a call unpacks its arguments, so that they cannot be read."""
    return any(isinstance(a, ast.Starred) for a in call.args) or any(
        k.arg is None for k in call.keywords
    )


def named_module_findings(where: str, name: str, also: frozenset[str]) -> list[str]:
    """Findings for a module an import names: outside the library, or not on the list."""
    if allowed(name, also):
        return []
    if top(name) not in sys.stdlib_module_names:
        return [f"{where}: imports '{name}', outside the standard library"]
    return [f"{where}: imports '{name}', a module not on the allowed list"]


def package_imports(node: ast.AST, modules: frozenset[str]) -> dict[str, str]:
    """The names a `from axs import X` or `from . import X` binds to a package module X."""
    if not isinstance(node, ast.ImportFrom) or (node.module, node.level) not in {
        (PACKAGE, 0),
        (None, 1),
    }:
        return {}
    return {a.asname or a.name: a.name for a in node.names if a.name in modules}


def bound_names(node: ast.AST) -> set[str]:
    """The names one node binds, in any scope."""
    if isinstance(node, ast.Import | ast.ImportFrom):
        return {(a.asname or a.name).split(".")[0] for a in node.names}
    if isinstance(node, ast.Global | ast.Nonlocal):
        return set(node.names)
    names = [
        node.id if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load) else None,
        node.arg if isinstance(node, ast.arg) else None,
        node.name if isinstance(node, NAMED) else None,
        node.rest if isinstance(node, ast.MatchMapping) else None,
    ]
    return {name for name in names if isinstance(name, str)}


def attribute_root(node: ast.expr) -> ast.expr:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node


def signal_findings(tree: ast.Module, modules: frozenset[str]) -> list[tuple[int, str]]:
    """Outside signal.py, a package module is bound once, at top level; signal is used by run."""
    held: dict[str, set[str]] = {}
    for statement in tree.body:
        for name, module in package_imports(statement, modules).items():
            held.setdefault(name, set()).add(module)
    top_level = {id(statement) for statement in tree.body}
    owners = {id(n.value): n for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    listed = ", ".join(sorted(SIGNAL_NAMES))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        imported = package_imports(node, modules)
        if imported and id(node) not in top_level:
            found.append((line, "imports a package module other than at the top level"))
        for name in sorted((bound_names(node) - imported.keys()) & held.keys()):
            found.append((line, f"binds '{name}', a package module's name, another way"))
        if isinstance(node, ast.Name) and node.id in held and isinstance(node.ctx, ast.Load):
            owner = owners.get(id(node))
            if "signal" in held[node.id] and (owner is None or owner.attr not in SIGNAL_NAMES):
                found.append((line, f"uses the signal module other than by {listed}"))
            if held[node.id] - {"signal"} and owner is None:
                found.append((line, "uses a package module other than by an attribute"))
        elif isinstance(node, ast.Import) and any(top(a.name) == PACKAGE for a in node.names):
            found.append((line, f"imports the package by 'import {PACKAGE}'"))
        elif isinstance(node, ast.ImportFrom) and (node.module, node.level) in {
            (f"{PACKAGE}.signal", 0),
            ("signal", 1),
        }:
            found += [
                (line, f"imports '{a.name}' from the signal module, which offers only {listed}")
                for a in node.names
                if a.name not in SIGNAL_NAMES
            ]
        elif isinstance(node, ast.Attribute) and node.attr == "signal":
            root = attribute_root(node.value)
            if isinstance(root, ast.Name) and root.id in held:
                found.append((line, "reaches the signal module as an attribute"))
    return found


def resources_findings(
    tree: ast.AST, relative: str, calls: dict[int, ast.Call], also: frozenset[str]
) -> list[str]:
    """Only resources.files and resources.as_file, called with plain arguments, are accepted."""
    names = resources_names(tree)
    owners = {id(n.value): n for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    found: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Name) and node.id in names):
            continue
        where = f"{relative}:{node.lineno}"
        owner = owners.get(id(node))
        call = None if owner is None else calls.get(id(owner))
        if owner is None or owner.attr not in RESOURCES or call is None:
            found.append(f"{where}: importlib.resources used other than by files() or as_file()")
        elif unpacked(call):
            found.append(
                f"{where}: importlib.resources.{owner.attr} called with unpacked arguments"
            )
        elif owner.attr == "files":
            given = argument(call, 0, "anchor") or argument(call, 0, "package")
            if given is None or (isinstance(given, ast.Constant) and given.value is None):
                continue
            name = text(given)
            if name is None:
                found.append(f"{where}: dynamic import of a computed name")
            else:
                found.extend(named_module_findings(where, name, also))
    return found


def import_function(func: ast.AST, dynamic: dict[str, str]) -> str | None:
    """The import function a node names, or None."""
    if isinstance(func, ast.Name):
        return dynamic.get(func.id)
    if isinstance(func, ast.Attribute) and func.attr in DYNAMIC:
        return func.attr
    return None


def dynamic_import(node: ast.Call, called: str) -> list[str] | None:
    """The module a dynamic import call names, or None when it is computed."""
    name = text(argument(node, 0, "name"))
    if name is None:
        return None
    if not name.startswith("."):
        return [name]
    if called == "__import__":
        return None
    resolved = resolve(name, text(argument(node, 1, "package")))
    return None if resolved is None else [resolved]


def names_the_package(node: ast.Call, called: str) -> bool:
    """Whether a dynamic import call names the package, a relative name, or a level other than 0."""
    name = text(argument(node, 0, "name"))
    if name is not None and (name.startswith(".") or top(name) == PACKAGE):
        return True
    level = argument(node, 4, "level") if called == "__import__" else None
    return level is not None and not (isinstance(level, ast.Constant) and level.value == 0)


def call_findings(
    node: ast.Call, called: str, where: str, outside: bool, also: frozenset[str]
) -> list[str]:
    """The findings of one call of an import function."""
    found = []
    if outside and names_the_package(node, called):
        found.append(f"{where}: a dynamic import of the package or a relative name")
    named = None if unpacked(node) else dynamic_import(node, called)
    if named is None:
        return [*found, f"{where}: dynamic import of a computed name"]
    for name in named:
        found.extend(named_module_findings(where, name, also))
    return found


_LAUNCH = ast.parse(
    """processes[target] = subprocess.Popen(
        list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, env=environment, start_new_session=True, close_fds=True,
    )"""
).body[0]
_ENVIRONMENT = ast.parse(
    "environment = {key: value for key, value in os.environ.items() if key not in _WITHHELD}"
).body[0]
_WITHHELD = ast.parse('_WITHHELD = ("AXS_ENROLLMENT", "AXS_SESSION", "AXS_FAULT")').body[0]


def launch_site(tree: ast.Module) -> list[ast.AST]:
    """Find the configured launch and the two statements that supply its environment."""
    runners = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "run"]
    if len(runners) != 1:
        return []
    runner = runners[0]
    if not runner.args.args or runner.args.args[0].arg != "commands":
        return []
    sites: list[ast.AST] = []
    for loop in ast.walk(runner):
        if not isinstance(loop, ast.For) or ast.unparse(loop.target) != "(target, argv)":
            continue
        if ast.unparse(loop.iter) != "commands.items()":
            continue
        for node in ast.walk(loop):
            if isinstance(node, ast.Assign) and ast.dump(node) == ast.dump(_LAUNCH):
                sites.extend([loop.target, loop.iter, node])
    if len(sites) != 3:
        return []
    sites.append(runner.args.args[0])
    for statement in runner.body:
        if isinstance(statement, ast.For) and ast.unparse(statement.iter) == "commands":
            sites.append(statement.iter)
    for body, expected in ((tree.body, _WITHHELD), (runner.body, _ENVIRONMENT)):
        matches = [
            n for n in body if isinstance(n, ast.Assign) and ast.dump(n) == ast.dump(expected)
        ]
        if len(matches) != 1:
            return []
        sites.extend(matches)
    return sites


def launch_findings(tree: ast.Module) -> list[str]:
    """Confine subprocess to one launch, the Popen type annotations and the cleanup exception."""
    sites = launch_site(tree)
    if not sites:
        return [f"{SIGNAL}:1: expected one configured signal launch with filtered environment"]
    approved = {node for site in sites for node in ast.walk(site)}
    for node in ast.walk(tree):
        if isinstance(node, ast.arg | ast.AnnAssign) and node.annotation is not None:
            for item in ast.walk(node.annotation):
                if (
                    isinstance(item, ast.Subscript)
                    and ast.unparse(item) == "subprocess.Popen[bytes]"
                ):
                    approved.update(ast.walk(item))
        if isinstance(node, ast.Attribute) and ast.unparse(node) == "subprocess.TimeoutExpired":
            approved.add(node.value)
    found = []
    for node in ast.walk(tree):
        if node in approved:
            continue
        if isinstance(node, ast.Import) and all(
            a.name == "subprocess" and a.asname is None for a in node.names
        ):
            continue
        if isinstance(node, ast.alias) and node.name == "subprocess" and node.asname is None:
            continue
        if (
            used_name(node) in {"subprocess", "commands", "argv", "environment", "_WITHHELD"}
            or "subprocess" in statement_imports(node)
            or bound_names(node)
            & {"subprocess", "commands", "argv", "environment", "_WITHHELD", "list"}
        ):
            line = getattr(node, "lineno", 0)
            found.append(f"{SIGNAL}:{line}: use outside the configured signal launch")
    return found


def module_findings(path: Path, relative: str, modules: frozenset[str]) -> list[str]:
    """The findings of one module."""
    tree = ast.parse(path.read_bytes(), filename=relative)
    dynamic = dynamic_names(tree)
    also = ALSO.get(relative, frozenset())
    calls = {id(node.func): node for node in ast.walk(tree) if isinstance(node, ast.Call)}
    found = [
        f"{relative}:{line}: '{name}' names an import function here and is bound otherwise too"
        for name, line in other_bindings(tree)
        if name in dynamic
    ]
    found += resources_findings(tree, relative, calls, also)
    found += [
        f"{relative}:{node.lineno}: a star import, which brings in names that are not written"
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names)
    ]
    if relative == SIGNAL:
        found += launch_findings(tree)
    else:
        found += [f"{relative}:{line}: {reason}" for line, reason in signal_findings(tree, modules)]
    for node in ast.walk(tree):
        where = f"{relative}:{getattr(node, 'lineno', 0)}"
        if id(node) not in calls and import_function(node, dynamic) is not None:
            found.append(f"{where}: an import function used other than by a direct call")
        elif isinstance(node, ast.Constant) and node.value in DYNAMIC:
            found.append(f"{where}: an import function named in a string")
        if (reason := refused_use(node)) is not None:
            found.append(f"{where}: {reason}")
        if (confined := confined_use(node, also)) is not None:
            found.append(f"{where}: uses '{confined}' outside the module it is allowed in")
        for name in statement_imports(node):
            found.extend(named_module_findings(where, name, also))
        if isinstance(node, ast.Call) and (called := import_function(node.func, dynamic)):
            found.extend(call_findings(node, called, where, relative != SIGNAL, also))
    return found


def pyproject_findings(pyproject: Path) -> list[str]:
    """pyproject.toml must declare no dependencies."""
    if not pyproject.is_file():
        return []
    project = tomllib.loads(pyproject.read_text("utf-8")).get("project", {})
    if not isinstance(project, dict):
        raise ValueError("[project] is not a table")
    dependencies = project.get("dependencies", [])
    optional = project.get("optional-dependencies", {})
    if not isinstance(dependencies, list) or not isinstance(optional, dict):
        raise ValueError("[project] dependencies is not a list or optional-dependencies a table")
    found = []
    if dependencies:
        found.append("pyproject.toml: [project] dependencies is not empty")
    if optional:
        found.append("pyproject.toml: [project] optional-dependencies is declared")
    return found


def main(argv: list[str] | None = None) -> int:
    """Check the package folder and return the exit status."""
    args = sys.argv[1:] if argv is None else argv
    package = Path(args[0]) if args else ROOT / "src" / PACKAGE
    base = package.parent
    modules = sorted(package.rglob("*.py"))
    names = frozenset(p.stem for p in package.glob("*.py")) | frozenset(
        p.name for p in package.iterdir() if (p / "__init__.py").is_file()
    )
    if not modules:
        print(f"closure: no modules under {package}", file=sys.stderr)
        return 2
    try:
        found = pyproject_findings(base.parent / "pyproject.toml")
    except (OSError, ValueError) as error:
        print(f"closure: cannot read pyproject.toml: {error}", file=sys.stderr)
        return 2
    for path in modules:
        relative = path.relative_to(base).as_posix()
        try:
            found.extend(module_findings(path, relative, names))
        except (OSError, SyntaxError, ValueError) as error:
            print(f"closure: cannot read {relative}: {error}", file=sys.stderr)
            return 2
    for line in found:
        print(line)
    print(f"closure: {len(modules)} module(s), {len(found)} finding(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
