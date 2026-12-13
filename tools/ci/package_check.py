"""Build the sdist and the wheel from it, check the wheel, smoke-test the installed command."""

from __future__ import annotations

import ast
import configparser
import email.parser
import importlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = "axs"
REQUIRED_FILES = (
    f"{PACKAGE}/__init__.py",
    f"{PACKAGE}/__main__.py",
    f"{PACKAGE}/cli.py",
    f"{PACKAGE}/py.typed",
    f"{PACKAGE}/vocabulary.json",
)


def declared_version() -> str:
    """The version pyproject.toml declares."""
    return str(tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"])


def code_version() -> str:
    """The __version__ the package's __init__ assigns, read without importing it."""
    tree = ast.parse((ROOT / "src" / PACKAGE / "__init__.py").read_text("utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets)
        ):
            return str(node.value.value)
    return ""


def build(dist: Path) -> list[str]:
    """Build the sdist from the checkout, then the wheel from the unpacked sdist."""
    build_meta = importlib.import_module("setuptools.build_meta")

    dist = dist.resolve()
    dist.mkdir(parents=True, exist_ok=True)
    sdist = dist / build_meta.build_sdist(str(dist))
    with tempfile.TemporaryDirectory() as work:
        with tarfile.open(sdist) as bundle:
            bundle.extractall(work, filter="data")
        (unpacked,) = Path(work).iterdir()
        here = Path.cwd()
        os.chdir(unpacked)
        try:
            wheel = build_meta.build_wheel(str(dist))
        finally:
            os.chdir(here)
    print(json.dumps({"sdist": sdist.name, "wheel": wheel}))
    return []


class EntryPoints(configparser.ConfigParser):
    def optionxform(self, optionstr: str) -> str:
        return optionstr


def has_command(text: str) -> bool:
    entries = EntryPoints(interpolation=None, delimiters=("=",))
    try:
        entries.read_string(text)
    except configparser.Error:
        return False
    return (
        not entries.defaults()
        and entries.get("console_scripts", "axs", fallback="") == "axs.cli:main"
    )


def check(dist: Path) -> list[str]:
    """The wheel holds the package and its data, no tests, and no dependencies."""
    wheels = sorted(dist.glob("*.whl"))
    if len(wheels) != 1:
        return [f"{dist}: expected one wheel, found {len(wheels)}"]
    found = []
    version = declared_version()
    if code_version() != version:
        found.append(f"__version__ {code_version()!r} differs from pyproject {version!r}")
    with zipfile.ZipFile(wheels[0]) as wheel:
        names = set(wheel.namelist())
        found.extend(f"wheel lacks {name}" for name in REQUIRED_FILES if name not in names)
        found.extend(f"wheel ships {name}" for name in sorted(names) if name.startswith("tests/"))
        metadata_name = next((n for n in names if n.endswith(".dist-info/METADATA")), None)
        entry_name = next((n for n in names if n.endswith(".dist-info/entry_points.txt")), None)
        if metadata_name is None:
            return [*found, "wheel has no METADATA"]
        metadata = email.parser.Parser().parsestr(wheel.read(metadata_name).decode("utf-8"))
        if metadata.get("Version") != version:
            found.append(f"METADATA Version {metadata.get('Version')!r}, expected {version!r}")
        if metadata.get_all("Requires-Dist"):
            found.append("METADATA declares Requires-Dist; the package has no dependencies")
        entries = wheel.read(entry_name).decode("utf-8") if entry_name else ""
        if not has_command(entries):
            found.append("entry_points.txt lacks the console script 'axs = axs.cli:main'")
    return found


def smoke(command: Path) -> list[str]:
    """`axs version` from the installed command: one JSON object, ok, the declared version."""
    program = shutil.which(str(command))
    if program is None:
        return [f"{command}: no such command"]
    with tempfile.TemporaryDirectory() as away:
        done = subprocess.run(
            [str(Path(program).resolve()), "version"],
            capture_output=True,
            check=False,
            cwd=away,
            timeout=60,
        )
    text = done.stdout.decode("utf-8", "replace")
    print(text, end="")
    if done.returncode != 0:
        return [f"axs version exited {done.returncode}"]
    try:
        reply = json.loads(text)
    except ValueError:
        return ["axs version did not print one JSON object"]
    found = []
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        found.append('axs version did not reply {"ok": true, ...}')
    elif reply.get("version") != declared_version():
        found.append(f"axs version reports {reply.get('version')!r}, not {declared_version()!r}")
    return found


def main(argv: list[str] | None = None) -> int:
    """Run one subcommand and return the exit status."""
    args = sys.argv[1:] if argv is None else argv
    actions = {"build": build, "check": check, "smoke": smoke}
    if len(args) != 2 or args[0] not in actions:
        print("usage: package_check.py build|check DIST | smoke AXS", file=sys.stderr)
        return 2
    try:
        found = actions[args[0]](Path(args[1]))
    except (OSError, zipfile.BadZipFile, UnicodeDecodeError) as error:
        print(f"package {args[0]}: cannot read {args[1]}: {error}", file=sys.stderr)
        return 2
    for line in found:
        print(line)
    print(f"package {args[0]}: {len(found)} finding(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
