"""Install pinned tools by exact version and SHA-256 from tools/ci/binaries.json."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.parse
from pathlib import Path, PurePosixPath
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
MAX_ARCHIVE = 256 * 1024 * 1024
MAX_EXPANDED = 2 * 1024 * 1024 * 1024
MAX_REDIRECTS = 5


def digest(path: Path) -> str:
    """The SHA-256 of a file, in hex."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(path: Path, expected: str) -> None:
    """Refuse an archive whose SHA-256 is not the pinned one."""
    if len(expected) != 64 or digest(path) != expected:
        raise ValueError("tool archive checksum mismatch")


def unpack(archive: Path, destination: Path) -> None:
    """Unpack a tar archive, refusing absolute paths, '..' and oversized contents."""
    if not hasattr(tarfile, "data_filter"):
        raise ValueError("safe extraction needs Python 3.11.4 or later (tarfile filters)")
    with tarfile.open(archive) as bundle:
        members = bundle.getmembers()
        if sum(member.size for member in members) > MAX_EXPANDED:
            raise ValueError("expanded tool exceeds limit")
        for member in members:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError("unsafe archive path")
        bundle.extractall(destination, members=members, filter="data")


def open_https(url: str) -> tuple[http.client.HTTPSConnection, http.client.HTTPResponse]:
    """GET a URL over HTTPS, following at most MAX_REDIRECTS redirects, each HTTPS too."""
    target = url
    for _ in range(MAX_REDIRECTS + 1):
        parts = urllib.parse.urlsplit(target)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("tool download must use HTTPS")
        connection = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=45)
        path = parts.path + ("?" + parts.query if parts.query else "")
        connection.request("GET", path, headers={"User-Agent": "axs-ci-bootstrap"})
        response = connection.getresponse()
        if response.status in {301, 302, 303, 307, 308}:
            location = response.getheader("Location")
            connection.close()
            if not location:
                raise ValueError("tool download redirected without a location")
            target = urllib.parse.urljoin(target, location)
            continue
        if response.status != 200:
            connection.close()
            raise ValueError(f"tool download answered HTTP {response.status}")
        return connection, response
    raise ValueError("tool download redirected too many times")


def fetch(url: str, archive: Path, expected: str) -> None:
    """Download one archive into place, verified before it is kept."""
    with tempfile.NamedTemporaryFile(dir=archive.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            connection, response = open_https(url)
            try:
                size = 0
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_ARCHIVE:
                        raise ValueError("tool archive exceeds limit")
                    output.write(chunk)
            finally:
                connection.close()
            output.flush()
            verify(temporary, expected)
            os.replace(temporary, archive)
        finally:
            temporary.unlink(missing_ok=True)


def provision(name: str, entry: dict[str, Any], cache: Path) -> Path:
    """Install one tool and return the path of its executable."""
    system = platform.system().lower()
    machine = {"aarch64": "arm64", "AMD64": "x86_64"}.get(platform.machine(), platform.machine())
    variants = entry["platforms"]
    artifact = variants.get(system + "-" + machine)
    if artifact is None:
        raise ValueError("no pinned artifact for this platform: " + name)
    if not artifact["url"].startswith("https://"):
        raise ValueError("tool download must use HTTPS")
    archives = cache / "archives"
    installs = cache / "installs"
    archives.mkdir(parents=True, exist_ok=True)
    installs.mkdir(parents=True, exist_ok=True)
    archive = archives / artifact["sha256"]
    if not archive.exists():
        fetch(artifact["url"], archive, artifact["sha256"])
    verify(archive, artifact["sha256"])
    destination = Path(tempfile.mkdtemp(prefix=name + "-", dir=installs))
    try:
        if artifact["archive"] != "tar":
            raise ValueError("unsupported tool archive type")
        unpack(archive, destination)
        result = Path(destination, artifact["root"], artifact["executable"]).resolve()
        result.relative_to(destination.resolve())
        if not result.is_file():
            raise ValueError("pinned tool entry point missing: " + name)
        result.chmod(0o755)
        return result
    except Exception:
        shutil.rmtree(destination)
        raise


def tool_cache() -> Path:
    """$RUNNER_TEMP/axs-tools on a runner, .cache/ci in a checkout."""
    runner_temp = os.environ.get("RUNNER_TEMP")
    if not runner_temp:
        return ROOT / ".cache" / "ci"
    base = Path(runner_temp)
    if not base.is_absolute():
        raise ValueError("RUNNER_TEMP must be an absolute path")
    return base / "axs-tools"


def main() -> int:
    """Install the named tools; print one JSON line."""
    parser = argparse.ArgumentParser(description="Install pinned tools by version and SHA-256.")
    parser.add_argument("tools", nargs="+")
    args = parser.parse_args()
    try:
        manifest = json.loads((ROOT / "tools" / "ci" / "binaries.json").read_text("utf-8"))
        if len(args.tools) != len(set(args.tools)) or any(n not in manifest for n in args.tools):
            raise ValueError("duplicate or unknown tool")
        cache = tool_cache()
        installed = {name: str(provision(name, manifest[name], cache)) for name in args.tools}
        (cache / "installed.json").write_text(json.dumps(installed, indent=2) + "\n", "utf-8")
        if path := os.environ.get("GITHUB_PATH"):
            with Path(path).open("a", encoding="utf-8") as output:
                for value in installed.values():
                    output.write(str(Path(value).parent) + "\n")
        if (path := os.environ.get("GITHUB_ENV")) and "zig" in installed:
            with Path(path).open("a", encoding="utf-8") as output:
                output.write("AXS_ZIG=" + installed["zig"] + "\n")
        print(json.dumps({"installed": sorted(installed), "checksum_verified": True}))
        return 0
    except (OSError, ValueError, KeyError, tarfile.TarError, http.client.HTTPException) as error:
        print("toolchain not installed: " + str(error), file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
