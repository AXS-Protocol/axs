"""Artifact files (section 7): storing a file under its SHA-256 and fetching a stored one.

``put`` hashes while copying into ``artifacts/``, syncs, and links the copy into place under its
digest, read-only; ``get`` copies into the caller's ``incoming/`` and checks the digest.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import stat

from axs import vocabulary as v
from axs.enrollment import (
    ARTIFACTS,
    CHUNK_BYTES,
    INCOMING,
    PRIVATE_FILE,
    WORK,
    create_exclusive,
    file_failure,
    folder,
    open_outgoing,
    open_regular,
    own_folder,
    sync,
    temporary_name,
    write_all,
)
from axs.outcome import RefusalError
from axs.record import is_digest
from axs.rules import check_artifact_size

READ_ONLY = 0o400


def stored_size(commons: str, digest: str) -> int:
    """Return the size of the stored artifact file named ``digest``, or 0 if there is none."""
    if not is_digest(digest):
        return 0
    try:
        with folder(commons, ARTIFACTS) as artifacts_fd:
            status = os.stat(digest, dir_fd=artifacts_fd, follow_symlinks=False)
    except FileNotFoundError:
        return 0
    except OSError as error:
        raise file_failure(v.FILE_ERROR, "The artifacts folder cannot be read", error) from error
    return status.st_size if stat.S_ISREG(status.st_mode) else 0


def put(commons: str, name: str, file_name: str) -> tuple[str, int]:
    """Store a file of the caller's outgoing folder as an artifact; return digest and size.

    Refuses ``unknown_file`` and ``artifact_too_large``; the stored file is mode 0400.
    """
    with open_outgoing(commons, name, file_name) as (source, size):
        refusal = check_artifact_size(file_name, size)
        if refusal is not None:
            raise RefusalError(refusal.code, refusal.detail)
        try:
            with folder(commons, ARTIFACTS) as artifacts_fd:
                return _copy_in(source, artifacts_fd, file_name)
        except OSError as error:
            raise file_failure(
                v.FILE_ERROR, f"The file {file_name} cannot be stored", error
            ) from error


def _copy_in(source: int, artifacts_fd: int, file_name: str) -> tuple[str, int]:
    """Copy ``source`` into the artifacts folder under its digest."""
    temporary = temporary_name("artifact")
    target = create_exclusive(artifacts_fd, temporary, PRIVATE_FILE)
    try:
        digest, size = _copy(source, target, limit=v.ARTIFACT_BYTES)
        if size > v.ARTIFACT_BYTES:
            refusal = check_artifact_size(file_name, size)
            assert refusal is not None
            raise RefusalError(refusal.code, refusal.detail)
        os.fchmod(target, READ_ONLY)
        sync(target)
        os.close(target)
        target = -1
        _link_into_place(artifacts_fd, temporary, digest, size)
    finally:
        if target >= 0:
            os.close(target)
        with contextlib.suppress(OSError):
            os.unlink(temporary, dir_fd=artifacts_fd)
    sync(artifacts_fd)
    return digest, size


def _copy(source: int, target: int, *, limit: int) -> tuple[str, int]:
    """Copy until the end of ``source`` or one byte past ``limit``; return digest and size."""
    hasher = hashlib.sha256()
    size = 0
    while size <= limit:
        chunk = os.read(source, CHUNK_BYTES)
        if not chunk:
            break
        hasher.update(chunk)
        write_all(target, chunk)
        size += len(chunk)
    return hasher.hexdigest(), size


def _link_into_place(artifacts_fd: int, temporary: str, digest: str, size: int) -> None:
    """Give the copy its digest as name; an existing file must hold the same bytes."""
    try:
        os.link(temporary, digest, src_dir_fd=artifacts_fd, dst_dir_fd=artifacts_fd)
    except OSError as error:
        if error.errno != errno.EEXIST:
            raise
        if digest_of(artifacts_fd, digest) != (digest, size):
            raise file_failure(
                v.FILE_ERROR, f"The stored artifact {digest} is damaged", error
            ) from error


def digest_of(folder_fd: int, name: str) -> tuple[str, int] | None:
    """Return the digest and size of a regular file in a folder, or None if there is none."""
    fd = open_regular(folder_fd, name)
    if fd is None:
        return None
    try:
        hasher = hashlib.sha256()
        size = 0
        while chunk := os.read(fd, CHUNK_BYTES):
            hasher.update(chunk)
            size += len(chunk)
    finally:
        os.close(fd)
    return hasher.hexdigest(), size


def get(commons: str, name: str, digest: str, size: int, filename: str | None = None) -> str:
    """Copy a stored artifact into the caller's incoming folder, check it, and return its path."""
    try:
        with (
            folder(commons, ARTIFACTS) as artifacts_fd,
            folder(commons, WORK, name, INCOMING) as incoming_fd,
        ):
            saved = _copy_out(artifacts_fd, incoming_fd, digest, size, filename)
    except OSError as error:
        raise file_failure(
            v.FILE_ERROR, f"The artifact {digest} cannot be fetched", error
        ) from error
    return os.path.join(own_folder(commons, name, INCOMING), saved)


def _copy_out(
    artifacts_fd: int, incoming_fd: int, digest: str, size: int, filename: str | None
) -> str:
    """Reuse verified bytes or publish an exclusive copy at the first available name."""
    choices = [filename or digest]
    if filename and filename != digest:
        stem, extension = os.path.splitext(filename)
        choices.append(f"{stem}.{digest[:12]}{extension}")
    for name in choices:
        try:
            status = os.stat(name, dir_fd=incoming_fd, follow_symlinks=False)
        except FileNotFoundError:
            if _publish(artifacts_fd, incoming_fd, digest, size, name):
                return name
        else:
            if not stat.S_ISREG(status.st_mode) or status.st_size != size:
                continue
        if digest_of(incoming_fd, name) == (digest, size):
            return name
    raise FileExistsError(errno.EEXIST, "incoming files already hold different bytes")


def _publish(artifacts_fd: int, incoming_fd: int, digest: str, size: int, name: str) -> bool:
    """Return False if another file won the race for this name."""
    temporary = temporary_name(digest)
    target = create_exclusive(incoming_fd, temporary, PRIVATE_FILE)
    try:
        try:
            source = open_regular(artifacts_fd, digest)
            if source is None:
                raise OSError(errno.ENOENT, "the stored artifact file is missing")
            try:
                copied = _copy(source, target, limit=size)
            finally:
                os.close(source)
            if copied != (digest, size):
                raise OSError(errno.EIO, "the stored bytes no longer match their digest")
            sync(target)
        finally:
            os.close(target)
        try:
            os.link(temporary, name, src_dir_fd=incoming_fd, dst_dir_fd=incoming_fd)
        except FileExistsError:
            return False
        sync(incoming_fd)
        return True
    finally:
        with contextlib.suppress(OSError):
            os.unlink(temporary, dir_fd=incoming_fd)
