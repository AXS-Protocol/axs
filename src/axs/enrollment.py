"""The files of a commons (sections 3.2 to 3.4): its folder, enrollments, wrappers and drafts.

Every file a participant names is one path component opened relative to a descriptor of the
participant's own folder without following links, and must be a regular file. Private files are
created exclusively with mode 0600 and synced before they are renamed into place.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import re
import secrets
import shlex
import shutil
import stat
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

from axs import vocabulary as v
from axs.canonical import CanonicalError, JsonObject, JsonValue, canonical, parse_enrollment
from axs.outcome import (
    COMMITTED_NO,
    FailureError,
    Progress,
    Publication,
    RefusalError,
    exception_cause,
)
from axs.record import is_uuid
from axs.rules import Claim

COMMONS_FILE = "commons.json"
ARTIFACTS = "artifacts"
ENROLLMENTS = "enrollments"
BIN = "bin"
WORK = "work"
DRAFTS = "drafts"
OUTGOING = "outgoing"
INCOMING = "incoming"
LAST_READ = "last-read"
DRAFT_SUFFIX = ".json"

PRIVATE_FILE = 0o600
PRIVATE_FOLDER = 0o700
WRAPPER_MODE = 0o700
ENROLLMENT_MAX_BYTES = 4096
DRAFT_MAX_BYTES = 6 * v.BODY_BYTES + 16 * 1024
CHUNK_BYTES = 1 << 16

_KEY = re.compile(r"[0-9a-f]{64}")
_FOLDER_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
_CREATE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
# What opening a name that is absent, a link or not a file may raise.
_NOT_A_FILE = frozenset({errno.ENOENT, errno.ELOOP, errno.EMLINK, errno.ENOTDIR, errno.ENXIO})

_WRAPPER = """#!/bin/sh
# Runs axs as participant {name} of commons {commons}, with the axs that enrolled it.
AXS_ENROLLMENT={enrollment}
export AXS_ENROLLMENT
exec {python} -I -S -c '
import sys
sys.path.insert(0, sys.argv.pop(1))
from axs.cli import main
raise SystemExit(main())
' {package_root} "$@"
"""


def platform_supported() -> bool:
    """Return whether the platform offers what safe file access needs."""
    needed = ("O_NOFOLLOW", "O_DIRECTORY", "O_CLOEXEC", "O_NONBLOCK")
    with_folder = {os.open, os.stat, os.rename, os.unlink, os.mkdir, os.link}
    return all(hasattr(os, flag) for flag in needed) and with_folder <= os.supports_dir_fd


def file_failure(code: str, detail: str, error: OSError) -> FailureError:
    """Return a failure that nothing was committed, naming the operating system's reason."""
    reason = error.strerror or exception_cause(error)
    return FailureError(code, COMMITTED_NO, f"{detail} ({reason}).")


# Durability.


def sync(fd: int) -> None:
    """Flush a file or folder to stable storage (a full flush where the platform has one)."""
    full = getattr(fcntl, "F_FULLFSYNC", None)
    if full is not None:
        with contextlib.suppress(OSError):
            fcntl.fcntl(fd, full)
            return
    os.fsync(fd)


def write_all(fd: int, data: bytes) -> None:
    """Write every byte of ``data``."""
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


@contextlib.contextmanager
def folder(root: str, *parts: str) -> Iterator[int]:
    """Yield a descriptor of ``root``/``parts``, opening each part without following links."""
    owned: list[int] = []
    try:
        try:
            owned.append(os.open(root, _FOLDER_FLAGS))
            for part in parts:
                owned.append(os.open(part, _FOLDER_FLAGS | os.O_NOFOLLOW, dir_fd=owned[0]))
                os.close(owned.pop(0))
            yield owned[0]
        finally:
            if owned:
                os.close(owned.pop())
    finally:
        for fd in owned:
            os.close(fd)


def temporary_name(name: str) -> str:
    """Return a fresh hidden name beside ``name`` for writing it atomically."""
    return f".{name}.{secrets.token_hex(6)}.tmp"


def create_exclusive(folder_fd: int, name: str, mode: int) -> int:
    """Create ``name`` in a folder exclusively, without following links."""
    return os.open(name, _CREATE_FLAGS, mode, dir_fd=folder_fd)


@contextlib.contextmanager
def staged(folder_fd: int, name: str, data: bytes, mode: int) -> Iterator[str]:
    """Yield a synced private file and clean up its temporary name on every exit."""
    temporary = temporary_name(name)
    fd = create_exclusive(folder_fd, temporary, PRIVATE_FILE)
    try:
        try:
            write_all(fd, data)
            os.fchmod(fd, mode)
            sync(fd)
        finally:
            os.close(fd)
        yield temporary
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary, dir_fd=folder_fd)
        raise


def write_durably(folder_fd: int, name: str, data: bytes, mode: int) -> None:
    """Write a synced temporary file, rename it into place and sync the folder."""
    with staged(folder_fd, name, data, mode) as temporary:
        os.rename(temporary, name, src_dir_fd=folder_fd, dst_dir_fd=folder_fd)
    sync(folder_fd)


def open_regular(folder_fd: int, name: str) -> int | None:
    """Open ``name`` for reading if it is a regular file in the folder, else return None."""
    try:
        fd = os.open(name, _READ_FLAGS, dir_fd=folder_fd)
    except OSError as error:
        if error.errno in _NOT_A_FILE:
            return None
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    return fd


def read_at_most(fd: int, limit: int) -> bytes:
    """Read up to ``limit`` bytes from ``fd``."""
    chunks: list[bytes] = []
    remaining = limit
    while remaining > 0:
        chunk = os.read(fd, min(remaining, CHUNK_BYTES))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


# The commons folder.


def commons_of_enrollment(path: str) -> str:
    """Return the commons that holds an enrollment file: the folder above ``enrollments``."""
    absolute = Path(os.path.abspath(path))
    if absolute.parent.name != ENROLLMENTS:
        raise FailureError(
            v.COMMONS_UNAVAILABLE,
            COMMITTED_NO,
            f"The enrollment {absolute} is not in the enrollments folder of a commons.",
        )
    return str(absolute.parent.parent)


def read_claim(path: str) -> Claim | None:
    """Refuse an unproven enrollment before opening the store (section 3.4)."""
    data = _read_enrollment(path)
    try:
        value = (
            parse_enrollment(data)
            if data is not None and len(data) <= ENROLLMENT_MAX_BYTES
            else None
        )
    except CanonicalError:
        value = None
    return _claim_of(value)


def _claim_of(value: JsonValue) -> Claim | None:
    """Return the claim of a parsed enrollment file of exactly the form of section 3.4."""
    if (
        not isinstance(value, dict)
        or isinstance(value.get("axs"), bool)
        or value.get("axs") != v.PROTOCOL
    ):
        raise RefusalError(v.NOT_ENROLLED, "The enrollment does not establish AXS 1.")
    if value.keys() != {"axs", "commons_id", "name", "key"}:
        return None
    commons_id, name, key = value["commons_id"], value["name"], value["key"]
    well_formed = (
        isinstance(commons_id, str)
        and is_uuid(commons_id)
        and isinstance(name, str)
        and v.is_name(name)
        and isinstance(key, str)
        and _KEY.fullmatch(key) is not None
    )
    return Claim(str(commons_id), str(name), str(key)) if well_formed else None


def _read_enrollment(path: str) -> bytes | None:
    """Return the bytes of a regular enrollment file, or None if it cannot be read."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return read_at_most(fd, ENROLLMENT_MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)


def check_new_commons(target: str) -> None:
    """Refuse ``commons_exists`` unless ``target`` is absent or an empty folder."""
    try:
        status = os.lstat(target)
    except FileNotFoundError:
        parent = os.path.dirname(target)
        if not os.path.isdir(parent):
            raise FailureError(
                v.FILE_ERROR, COMMITTED_NO, f"The folder {parent} does not exist."
            ) from None
        return
    except OSError as error:
        raise file_failure(
            v.FILE_ERROR, f"The folder {target} cannot be examined", error
        ) from error
    if not stat.S_ISDIR(status.st_mode) or os.listdir(target):
        raise RefusalError(
            v.COMMONS_EXISTS, f"The folder {target} already holds a commons or is not empty."
        )


def stage_commons(target: str, identity: JsonObject) -> str:
    """Build the layout of a new commons beside ``target`` and return the staging folder."""
    parent = os.path.dirname(target)
    staging = tempfile.mkdtemp(prefix=".axs-", dir=parent)
    try:
        with folder(staging) as fd:
            for name in (ARTIFACTS, ENROLLMENTS, BIN, WORK):
                os.mkdir(name, PRIVATE_FOLDER, dir_fd=fd)
            write_durably(fd, COMMONS_FILE, canonical(identity) + b"\n", PRIVATE_FILE)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return staging


def publish_commons(staging: str, publication: Publication, progress: Progress) -> None:
    """Move a staged commons into place in one rename and sync the folders involved."""
    with folder(staging) as fd:
        for entry in os.scandir(fd):
            if entry.is_file(follow_symlinks=False):
                os.chmod(entry.name, PRIVATE_FILE, dir_fd=fd)
        sync(fd)
    target = publication.target
    progress.publication = publication
    try:
        os.rename(staging, target)
    except OSError as error:
        progress.publication = None
        shutil.rmtree(staging, ignore_errors=True)
        if error.errno in (errno.EEXIST, errno.ENOTEMPTY, errno.ENOTDIR, errno.EISDIR):
            raise RefusalError(
                v.COMMONS_EXISTS, f"The folder {target} already holds a commons or is not empty."
            ) from error
        raise
    with folder(os.path.dirname(target)) as fd:
        sync(fd)


def discard_staging(staging: str) -> None:
    """Remove a staged commons that will not be published."""
    shutil.rmtree(staging, ignore_errors=True)


# Enrollment files, wrappers and a participant's folders.


def make_work_folders(commons: str, name: str) -> None:
    """Create ``work/<name>`` with its drafts, outgoing and incoming folders (mode 0700)."""
    with folder(commons, WORK) as work_fd:
        _make_folder(work_fd, name)
        with folder(commons, WORK, name) as own_fd:
            for part in (DRAFTS, OUTGOING, INCOMING):
                _make_folder(own_fd, part)
            sync(own_fd)
        sync(work_fd)


def _make_folder(parent_fd: int, name: str) -> None:
    """Create a private folder unless it already exists."""
    try:
        os.mkdir(name, PRIVATE_FOLDER, dir_fd=parent_fd)
    except FileExistsError:
        if not stat.S_ISDIR(os.stat(name, dir_fd=parent_fd, follow_symlinks=False).st_mode):
            raise


def write_enrollment(commons: str, name: str, document: JsonObject) -> str:
    """Write ``enrollments/<name>.json`` (mode 0600) and return its absolute path."""
    with folder(commons, ENROLLMENTS) as fd:
        write_durably(fd, f"{name}.json", canonical(document) + b"\n", PRIVATE_FILE)
    return os.path.join(commons, ENROLLMENTS, f"{name}.json")


def write_wrapper(commons: str, name: str, commons_name: str, enrollment: str) -> str:
    """Write ``bin/<name>``, a shell script running axs with this enrollment; return its path."""
    data = wrapper_bytes(name, commons_name, enrollment)
    with folder(commons, BIN) as fd:
        write_durably(fd, name, data, WRAPPER_MODE)
    return os.path.join(commons, BIN, name)


def wrapper_bytes(name: str, commons_name: str, enrollment: str) -> bytes:
    """The exact binding that setup can compare without executing an existing file."""
    package_root = str(Path(__file__).resolve().parent.parent)
    text = _WRAPPER.format(
        name=name,
        commons=commons_name,
        enrollment=shlex.quote(enrollment),
        python=shlex.quote(sys.executable),
        package_root=shlex.quote(package_root),
    )
    return text.encode("utf-8")


def own_folder(commons: str, name: str, part: str) -> str:
    """Return the absolute path of one of a participant's folders."""
    return os.path.join(commons, WORK, name, part)


def _draft_name(record_id: str) -> str:
    """Return the file name of a draft."""
    return f"{record_id}{DRAFT_SUFFIX}"


def write_draft(commons: str, name: str, record_id: str, data: bytes, progress: Progress) -> bool:
    """Link a complete draft exclusively. False means another publication won."""
    target = _draft_name(record_id)
    try:
        with folder(commons, WORK, name, DRAFTS) as fd:
            with staged(fd, target, data, PRIVATE_FILE) as temporary:
                try:
                    os.link(temporary, target, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                except FileExistsError:
                    os.unlink(temporary, dir_fd=fd)
                    return False
                progress.draft_id = record_id
                progress.draft_bytes = data
                os.unlink(temporary, dir_fd=fd)
            sync(fd)
            return True
    except OSError as error:
        raise file_failure(v.DRAFT_ERROR, f"The draft {record_id} cannot be kept", error) from error


def read_draft(
    commons: str, name: str, record_id: str, progress: Progress | None = None
) -> bytes | None:
    """Return a kept draft's bytes (at most one byte past the limit), or None if none is kept."""
    try:
        with folder(commons, WORK, name, DRAFTS) as folder_fd:
            fd = open_regular(folder_fd, _draft_name(record_id))
            if fd is None:
                return None
            try:
                data = read_at_most(fd, DRAFT_MAX_BYTES + 1)
                if progress is not None:
                    progress.draft_bytes = data
                return data
            finally:
                os.close(fd)
    except OSError as error:
        problem = file_failure(v.DRAFT_ERROR, f"The draft {record_id} cannot be read", error)
        raise FailureError(
            v.DRAFT_ERROR, COMMITTED_NO, problem.failure.detail, next=f"axs discard {record_id}"
        ) from error


def remove_draft(
    commons: str,
    name: str,
    record_id: str,
    *,
    durable: bool = False,
    expected: bytes | None = None,
) -> bool:
    """Remove just the named draft and report whether it existed."""
    try:
        with folder(commons, WORK, name, DRAFTS) as fd:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                if expected is not None and read_draft(commons, name, record_id) != expected:
                    return False
                os.unlink(_draft_name(record_id), dir_fd=fd)
            except FileNotFoundError:
                return False
            if durable:
                sync(fd)
            return True
    except OSError as error:
        raise file_failure(
            v.DRAFT_ERROR, f"The draft {record_id} cannot be removed", error
        ) from error


def draft_ids(commons: str, name: str) -> list[str]:
    """Return the ids of the kept drafts, in ascending order."""
    try:
        with folder(commons, WORK, name, DRAFTS) as fd:
            names = os.listdir(fd)
    except OSError as error:
        raise file_failure(v.DRAFT_ERROR, "The drafts folder cannot be read", error) from error
    found = (entry.removesuffix(DRAFT_SUFFIX) for entry in names if entry.endswith(DRAFT_SUFFIX))
    return sorted(record_id for record_id in found if is_uuid(record_id))


def read_outgoing(commons: str, name: str, file_name: str, limit: int) -> bytes:
    """Return up to ``limit`` bytes of a regular file in the caller's outgoing folder."""
    with open_outgoing(commons, name, file_name) as (fd, _):
        return read_at_most(fd, limit)


@contextlib.contextmanager
def open_outgoing(commons: str, name: str, file_name: str) -> Iterator[tuple[int, int]]:
    """Yield a descriptor and the size of a regular file in the caller's outgoing folder.

    Refuses ``unknown_file`` when no regular file of that name is there.
    """
    try:
        with folder(commons, WORK, name, OUTGOING) as folder_fd:
            fd = open_regular(folder_fd, file_name)
    except OSError as error:
        raise file_failure(v.FILE_ERROR, f"The file {file_name} cannot be opened", error) from error
    if fd is None:
        raise RefusalError(
            v.UNKNOWN_FILE, f"No regular file named {file_name} is in {name}'s outgoing folder."
        )
    try:
        yield fd, os.fstat(fd).st_size
    finally:
        os.close(fd)


# The last-read marker.


def touch_last_read(commons: str, name: str) -> None:
    """Set the time of ``work/<name>/last-read`` to now, creating it if needed."""
    with folder(commons, WORK, name) as folder_fd:
        flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        fd = os.open(LAST_READ, flags, PRIVATE_FILE, dir_fd=folder_fd)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(errno.EINVAL, "The last-read marker is not a regular file.")
            os.utime(fd)
        finally:
            os.close(fd)


def last_read_ms(commons: str, name: str) -> int | None:
    """Return the time of ``work/<name>/last-read`` in milliseconds, or None if absent."""
    try:
        with folder(commons, WORK, name) as folder_fd:
            status = os.stat(LAST_READ, dir_fd=folder_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(status.st_mode):
        return None
    return status.st_mtime_ns // 1_000_000
