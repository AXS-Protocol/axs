from __future__ import annotations

import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def named(name: str, parent: Path | None = None) -> Path:
    if not isinstance(name, str) or NAME.fullmatch(name) is None:
        raise ValueError("expected a name of 1..64 letters, digits, dots, underscores or hyphens")
    local = ROOT / ".local"
    root = local / "sim"
    try:
        if local.is_symlink() or root.is_symlink():
            raise ValueError("simulation root cannot be a symbolic link")
        root.mkdir(parents=True, exist_ok=True)
        base = root if parent is None else parent
        candidate = base / name
        if candidate.is_symlink() or not candidate.resolve().is_relative_to(root.resolve()):
            raise ValueError("simulation name leaves its root or is a symbolic link")
    except (OSError, RuntimeError) as error:
        raise ValueError(f"cannot resolve simulation name: {error}") from error
    return candidate


def new_run(kind: str) -> Path:
    run = named(f"{kind}-{time.time_ns()}")
    try:
        run.mkdir(exist_ok=False)
    except OSError as error:
        raise ValueError(f"cannot create simulation run: {error}") from error
    return run
