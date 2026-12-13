"""Check that .github/required-checks.json and the workflow's check names agree."""

from __future__ import annotations

import itertools
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
MATRIX_REF = re.compile(r"\$\{\{\s*matrix\.([A-Za-z0-9_-]+)\s*\}\}")
PLAIN_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")
TRIGGER_KEYS = {"pull_request": frozenset[str](), "push": frozenset({"branches"})}


class UnreadableError(Exception):
    """A workflow that cannot be read as one."""


def mapping(value: object, label: str) -> dict[Any, Any]:
    """A value that must be a mapping."""
    if not isinstance(value, dict):
        raise UnreadableError(f"{label} is not a mapping")
    return value


def strings(value: object, label: str) -> list[str]:
    """A value that must be a list of strings."""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise UnreadableError(f"{label} is not a list of strings")
    return value


def jobs_of(workflow: object, label: str) -> dict[str, dict[str, Any]]:
    """The jobs of a workflow, each a mapping under a string id, with the values read checked."""
    jobs = mapping(mapping(workflow, f"{label}: the workflow").get("jobs", {}), f"{label}: jobs")
    for job_id, job in jobs.items():
        where = f"{label}: job '{job_id}'"
        if not isinstance(job_id, str):
            raise UnreadableError(f"{where} has an id that is not a string")
        mapping(job, where)
        if "name" in job and not isinstance(job["name"], str):
            raise UnreadableError(f"{where}: its name is not a string")
        if "strategy" in job:
            mapping(job["strategy"], f"{where}: its strategy")
        if "needs" in job:
            needs = job["needs"]
            strings([needs] if isinstance(needs, str) else needs, f"{where}: its needs")
    return jobs


def listed_names(listed: dict[str, Any], key: str) -> list[str]:
    """A list the required-checks file declares, empty when the key is absent."""
    return strings(listed.get(key, []), f"the required list's '{key}'")


def cells(job: dict[str, Any]) -> list[dict[str, Any]]:
    """The matrix cells of a job, with include entries merged as GitHub Actions merges them."""
    strategy = job.get("strategy", {})
    if "matrix" not in strategy:
        return [{}]
    matrix = strategy["matrix"]
    if not isinstance(matrix, dict):
        raise ValueError("a matrix computed at run time or not a mapping cannot be checked")
    if "exclude" in matrix:
        raise ValueError("matrix exclude is not supported here; list the cells with include")
    axes = {k: v for k, v in matrix.items() if k != "include"}
    for key, values in axes.items():
        if not isinstance(values, list):
            raise ValueError(f"matrix axis '{key}' is not a list")
    originals: list[dict[str, Any]] = (
        [dict(zip(axes, combo, strict=True)) for combo in itertools.product(*axes.values())]
        if axes
        else []
    )
    found = [dict(cell) for cell in originals]
    extra: list[dict[str, Any]] = []
    include = matrix.get("include", [])
    if not isinstance(include, list):
        raise ValueError("a matrix include computed at run time or not a list cannot be checked")
    for entry in include:
        if not isinstance(entry, dict):
            raise ValueError("a matrix include entry is not a mapping")
        matched = False
        for original, cell in zip(originals, found, strict=True):
            if all(original[key] == value for key, value in entry.items() if key in original):
                cell.update(entry)
                matched = True
        if not matched:
            extra.append(dict(entry))
    return [*found, *extra] or [{}]


def unnamed_matrix(job: dict[str, Any], template: str) -> bool:
    """Whether a job runs a matrix under a name with no expression, which GitHub extends."""
    return "matrix" in job.get("strategy", {}) and "${{" not in template


def reported_names(job_id: str, job: dict[str, Any]) -> list[str]:
    """The check names a job reports, one per matrix cell."""
    template = str(job.get("name", job_id))
    if unnamed_matrix(job, template):
        raise ValueError("its matrix is not in its name, so GitHub appends the matrix values")
    names = []
    for cell in cells(job):

        def value(match: re.Match[str], cell: dict[str, Any] = cell) -> str:
            key = match.group(1)
            if key not in cell:
                raise ValueError(f"name uses matrix.{key}, which a cell does not set")
            return str(cell[key])

        name = MATRIX_REF.sub(value, template)
        if "${{" in name:
            raise ValueError(f"job '{job_id}' has a name computed at run time")
        names.append(name)
    return names


def trigger_findings(workflow: dict[Any, Any]) -> list[str]:
    """The workflow runs on pull_request and on push to main, its triggers in the accepted shape."""
    on = workflow.get("on", workflow.get(True))
    if not isinstance(on, dict):
        return ["the workflow's 'on' must be a mapping that names pull_request and push"]
    found = []
    for event, accepted in TRIGGER_KEYS.items():
        if event not in on:
            found.append(f"the workflow does not run on {event}")
            continue
        settings = {} if on[event] is None else mapping(on[event], f"the workflow: on.{event}")
        found += [
            f"on.{event} has a '{key}' key, outside the accepted shape; "
            "a required check might not report"
            for key in settings
            if key not in accepted
        ]
    push = on.get("push") or {}
    branches = strings(push.get("branches", []), "the workflow: on.push.branches")
    found += [
        f"on.push.branches has '{branch}', which is not a plain branch name"
        for branch in branches
        if not PLAIN_BRANCH.fullmatch(branch)
    ]
    if "push" in on and "main" not in branches:
        found.append("the workflow does not run on push to main")
    return found


def macos_findings(workflow: object, expected: list[str]) -> list[str]:
    """The separate macOS workflow cannot report a check on a pull request."""
    data = mapping(workflow, "macos.yml")
    found = []
    triggers = data.get("on", data.get(True))
    if triggers != {"push": {"branches": ["main"]}, "workflow_dispatch": None}:
        found.append("macos.yml must run only on push to main and manual dispatch")
    jobs = jobs_of(data, "macos.yml")
    if set(jobs) != {"macos"}:
        return [*found, "macos.yml must contain just the macos job"]
    job = jobs["macos"]
    if data.get("permissions") != {} or job.get("permissions") != {"contents": "read"}:
        found.append("macos.yml must grant only contents: read to the test job")
    if job.get("runs-on") != "macos-15" or "if" in job or "needs" in job:
        found.append("macos.yml must run unconditionally on macos-15")
    try:
        names = reported_names("macos", job)
    except ValueError as error:
        return [*found, f"macos.yml: {error}"]
    if sorted(names) != sorted(expected):
        found.append(f"macos.yml reports {names}, expected {expected}")
    return found


def other_workflow_findings(path: Path, listed: dict[str, Any]) -> list[str]:
    """Only ci.yml and macos.yml may use their respective listed names."""
    names = {
        name for key in ("required", "main_push", "reserved") for name in listed_names(listed, key)
    }
    found: list[str] = []
    others = sorted({*path.parent.glob("*.yml"), *path.parent.glob("*.yaml")} - {path})
    macos = path.with_name("macos.yml")
    if macos not in others:
        found.append("missing macos.yml")
    for other in others:
        try:
            workflow = yaml.safe_load(other.read_text("utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
            raise UnreadableError(f"{other.name}: {error}") from error
        if other == macos:
            found.extend(macos_findings(workflow, listed_names(listed, "main_push")))
            continue
        for job_id, job in jobs_of(workflow, other.name).items():
            template = str(job.get("name", job_id))
            if unnamed_matrix(job, template):
                found.extend(
                    f"{other.name}: job '{job_id}' reports '{template} (…)', which may be '{name}'"
                    for name in sorted(names)
                    if name == template or name.startswith(template + " (")
                )
                continue
            try:
                reported = reported_names(job_id, job)
            except ValueError as error:
                found.append(f"{other.name}: job '{job_id}': {error}")
                continue
            found.extend(
                f"{other.name}: job '{job_id}' reports '{name}', a protected check name"
                for name in reported
                if name in names or name.split(" (", 1)[0] in names
            )
    return found


def findings(workflow: dict[Any, Any], listed: dict[str, Any]) -> list[str]:
    """Every disagreement between the workflow and the required list."""
    required = listed_names(listed, "required")
    main_push = listed_names(listed, "main_push")
    reserved = set(listed_names(listed, "reserved"))
    found = trigger_findings(workflow)
    if len(required) != len(set(required)):
        found.append("the required list names a check twice")
    if len(main_push) != len(set(main_push)):
        found.append("the main push list names a check twice")
    if set(required).intersection(main_push):
        found.append("a main push check cannot be required")
    seen: dict[str, str] = {}
    jobs = jobs_of(workflow, "the workflow")
    for job_id, job in jobs.items():
        try:
            names = reported_names(job_id, job)
        except ValueError as error:
            found.append(f"job '{job_id}': {error}")
            continue
        for name in names:
            if name in seen:
                found.append(f"check '{name}' is reported by jobs '{seen[name]}' and '{job_id}'")
            seen[name] = job_id
            base = name.split(" (", 1)[0]
            if name not in required and base in reserved:
                found.append(f"job '{job_id}' reports '{name}', reserved but not yet required")
            elif name not in required:
                found.append(f"job '{job_id}' reports '{name}', which is not in the required list")
            elif "if" in job:
                found.append(f"job '{job_id}' reports a required check but has a job-level if:")
    found.extend(
        f"required check '{name}' is reported by no job" for name in required if name not in seen
    )
    found.extend(needs_findings(jobs, set(required)))
    return found


def needs_findings(jobs: dict[str, Any], required: set[str]) -> list[str]:
    """A job that reports a required check needs only jobs that report required checks."""
    found = []
    for job_id, job in jobs.items():
        try:
            if not set(reported_names(job_id, job)) <= required:
                continue
        except ValueError:
            continue
        needs = job.get("needs", [])
        for needed in [needs] if isinstance(needs, str) else needs:
            if needed not in jobs:
                found.append(f"job '{job_id}' needs '{needed}', which is not a job")
                continue
            try:
                names = set(reported_names(needed, jobs[needed]))
            except ValueError:
                continue
            if not names <= required:
                found.append(f"job '{job_id}' needs '{needed}', which reports a check not required")
    return found


def main(argv: list[str] | None = None) -> int:
    """Compare the two files and return the exit status."""
    args = sys.argv[1:] if argv is None else argv
    workflow_path = Path(args[0]) if args else ROOT / ".github" / "workflows" / "ci.yml"
    required_path = Path(args[1]) if len(args) > 1 else ROOT / ".github" / "required-checks.json"
    try:
        workflow = yaml.safe_load(workflow_path.read_text("utf-8"))
        listed = json.loads(required_path.read_text("utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"required set: cannot read the files: {error}", file=sys.stderr)
        return 2
    if not isinstance(workflow, dict) or not isinstance(listed, dict):
        print("required set: the workflow and the list must each be a mapping", file=sys.stderr)
        return 2
    try:
        found = findings(workflow, listed) + other_workflow_findings(workflow_path, listed)
    except UnreadableError as error:
        print(f"required set: cannot read {error}", file=sys.stderr)
        return 2
    for line in found:
        print(line)
    print(
        f"required set: {len(listed_names(listed, 'required'))} required, {len(found)} finding(s)"
    )
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
