"""Operator shortcuts over the normal commons operations."""

from __future__ import annotations

import os
import shlex
import stat
import tempfile
from contextlib import closing
from pathlib import Path

from axs import commons, enrollment, rules, store
from axs import vocabulary as v
from axs.canonical import CanonicalError, JsonObject, JsonValue, parse
from axs.outcome import COMMITTED_NO, FailureError, Progress, Refusal, RefusalError, Success
from axs.record import is_uuid


def _binding(root: Path, team: str, name: str, opened: store.Store) -> bool:
    path = root / enrollment.ENROLLMENTS / f"{name}.json"
    if not stat.S_ISREG(path.lstat().st_mode):
        return False
    try:
        claim = enrollment.read_claim(str(path))
    except RefusalError:
        # An unproven file is a setup conflict, not a participant login attempt.
        return False
    if (
        claim is None
        or claim.name != name
        or rules.check_enrollment(claim, opened.enrollment_facts(name))
    ):
        return False
    expected = enrollment.wrapper_bytes(name, team, str(path))
    with enrollment.folder(str(root), enrollment.BIN) as directory:
        fd = enrollment.open_regular(directory, name)
        if fd is None:
            return False
        try:
            return (
                bool(os.fstat(fd).st_mode & stat.S_IXUSR)
                and enrollment.read_at_most(fd, len(expected) + 1) == expected
            )
        finally:
            os.close(fd)


def _identity(folder: str) -> JsonValue:
    with enrollment.folder(folder) as directory:
        if os.fstat(directory).st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            return None
        ignored = enrollment.open_regular(directory, ".gitignore")
        if ignored is None:
            return None
        try:
            if enrollment.read_at_most(ignored, 3) != b"*\n":
                return None
        finally:
            os.close(ignored)
        fd = enrollment.open_regular(directory, enrollment.COMMONS_FILE)
        if fd is None:
            return None
        try:
            return parse(enrollment.read_at_most(fd, enrollment.ENROLLMENT_MAX_BYTES))
        finally:
            os.close(fd)


def _team_id(identity: JsonValue, team: str) -> str | None:
    if not isinstance(identity, dict):
        return None
    claimed = identity.get("id")
    created = identity.get("created_at_ms")
    if (
        isinstance(identity.get("axs"), bool)
        or identity.get("axs") != v.PROTOCOL
        or identity.get("name") != team
        or not isinstance(created, int)
        or isinstance(created, bool)
        or not isinstance(claimed, str)
        or not is_uuid(claimed)
    ):
        return None
    return claimed


def _existing(ctx: commons.Context, team: str, names: tuple[str, ...]) -> str | None:
    """Verify what the operator would hand out, without invoking a local program."""
    root = Path(ctx.folder)
    try:
        for folder in (root, root / enrollment.ENROLLMENTS, root / enrollment.BIN):
            if not stat.S_ISDIR(folder.lstat().st_mode):
                return None
        if not stat.S_ISREG((root / store.DATABASE).lstat().st_mode):
            return None
        claimed = _team_id(_identity(ctx.folder), team)
        if claimed is None:
            return None
        with (
            closing(store.Store.open(ctx.folder, ctx.progress, writable=False)) as opened,
            opened.reading(),
        ):
            commons_id, actual = opened.commons_identity()
            if (
                (commons_id, actual) == (claimed, team)
                and {row.name for row in opened.participants()} == set(names)
                and all(_binding(root, team, name, opened) for name in names)
            ):
                return commons_id
    except (OSError, CanonicalError):
        return None
    return None


def _invitation(folder: str, team: str, commons_id: str, name: str) -> JsonObject:
    wrapper = os.path.join(folder, enrollment.BIN, name)
    return {
        "name": name,
        "command": wrapper,
        "handoff": (
            f"You are {name} in AXS commons {team} ({commons_id}). "
            f"Use only {shlex.quote(wrapper)} for AXS. "
            "Run its whoami command. Stop if the participant or commons ID differs. "
            "Then run help agent and follow it to check for work."
        ),
    }


def setup(ctx: commons.Context, team: str, names: tuple[str, ...]) -> Success | Refusal:
    """Publish the whole team once or reprint the same verified invitations."""
    seen: set[str] = set()
    for name in names:
        if problem := rules.decide_enroll(name, name in seen):
            return problem
        seen.add(name)
    try:
        result = commons.init(ctx.folder, team, progress=ctx.progress, participants=names)
    except FailureError as error:
        if ctx.progress.publication is not None:
            raise
        # An uncertain SQLite commit inside staging cannot affect the requested folder.
        raise FailureError(error.failure.code, COMMITTED_NO, error.failure.detail) from error
    if isinstance(result, Refusal):
        if result.code != v.COMMONS_EXISTS:
            return result
        existing = _existing(ctx, team, names)
        if existing is None:
            return Refusal(
                v.COMMONS_EXISTS,
                f"Cannot verify the team and its commands in {ctx.folder}. "
                "Check the names and folder. If the installation moved, use the original "
                "installation or choose a fresh --commons DIR.",
            )
        commons_id = existing
    else:
        identity = result.reply["commons"]
        assert isinstance(identity, dict) and isinstance(identity["id"], str)
        commons_id = identity["id"]
    return Success(
        {
            "commons": {"id": commons_id, "name": team},
            "folder": ctx.folder,
            "created": isinstance(result, Success),
            "participants": [_invitation(ctx.folder, team, commons_id, name) for name in names],
            "next": (
                "Give each session only its own handoff. Everyone here can read all records. "
                "No sessions were started. This folder contains enrollment keys and the journal. "
                "Exclude it from container build contexts, archives and sync."
            ),
        }
    )


def _ok(result: Success | Refusal) -> JsonObject:
    if isinstance(result, Refusal):
        raise RefusalError(result.code, result.detail)
    return result.reply


def _local(folder: str, name: str) -> commons.Context:
    path = os.path.join(folder, enrollment.ENROLLMENTS, f"{name}.json")
    return commons.Context(folder, Progress(), commons.Caller(enrollment.read_claim(path), None))


def _read_one(folder: str, name: str) -> tuple[str, JsonValue]:
    items = _ok(commons.check(_local(folder, name), None))["items"]
    if isinstance(items, list) and len(items) == 1 and isinstance(items[0], dict):
        label, record = items[0].get("label"), items[0].get("record")
        if isinstance(label, str) and isinstance(record, dict) and "body" in record:
            _ok(commons.receive(_local(folder, name), (label,)))
            return label, record["body"]
    raise FailureError(v.STORAGE_ERROR, COMMITTED_NO, "Expected one complete demo item.")


def demo() -> Success:
    """Run a disposable exchange. No recovery step should refer to a temporary draft."""
    try:
        with tempfile.TemporaryDirectory(prefix="axs-demo-") as folder:
            _ok(setup(commons.Context(folder, Progress()), "demo", ("lead", "builder")))
            request = commons.SubmitRequest(
                "builder", v.KIND_QUESTION, "Which port does staging use?"
            )
            _ok(commons.submit(_local(folder, "lead"), request))
            label, question = _read_one(folder, "builder")
            _ok(commons.answer(_local(folder, "builder"), label, "8443", None, None))
            _, answer = _read_one(folder, "lead")
            audit = _ok(
                commons.audit_commons(commons.Context(folder, Progress()), check_artifacts=False)
            )
    except FailureError as error:
        raise FailureError(
            error.failure.code, COMMITTED_NO, "Temporary demo failed. Run axs demo again."
        ) from error
    return Success(
        {
            "demo": "Two temporary participants on this machine. No agent sessions started.",
            v.KIND_QUESTION: question,
            "answer": answer,
            "received_by": "lead",
            "audit": audit["audit"],
            "records": audit["records"],
            "events": audit["events"],
            "next": "axs setup lead builder",
        }
    )
