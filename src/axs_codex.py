"""Launch local Codex with one operator-assigned AXS wrapper.

Installed as the `axs-codex` console command, outside the `axs` package: it starts the Codex
client, and the package itself starts processes only through its signal module.
"""

import asyncio
import json
import os
import re
import shutil
import sys
from pathlib import Path

USAGE = """Usage: axs-codex install [CHECKOUT]
       axs-codex TEAM/bin/NAME [CODEX_ARGS...]

Install from AXS-Protocol/axs or a reviewed checkout. Review both hooks in /hooks.
Only use a trusted participant command. Codex runs with workspace-write access to
the project and TEAM. AXS_COMMAND is set for that process only.
After Codex succeeds, exit 1 for answers still owed or 2 if AXS cannot verify.
Example: axs-codex .axs/bin/builder exec "Check AXS and answer the staging question."
"""


def unique_fields(pairs):
    item = dict(pairs)
    if len(item) != len(pairs):
        raise ValueError("duplicate field in AXS reply")
    return item


async def read_reply(wrapper, operation):
    process = await asyncio.create_subprocess_exec(
        wrapper, operation, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=45)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise ValueError(f"{operation} timed out") from None
    if process.returncode:
        raise ValueError(f"{operation} exited {process.returncode}")
    reply = json.loads(output, object_pairs_hook=unique_fields)
    if not isinstance(reply, dict) or reply.get("ok") is not True:
        raise ValueError(f"invalid {operation} reply")
    return reply


async def verify(wrapper, identity):
    actor = await read_reply(wrapper, "whoami")
    if actor["participant"] != wrapper.name or actor["commons"] != identity:
        raise ValueError("participant or commons differs from the assigned command")
    if "skipped" in actor:
        raise ValueError("missed broadcasts. Recover history with read --since 0 --all first")


async def check_answers(wrapper):
    reply = await read_reply(wrapper, "pending")
    owed = reply["owed_by_me"]
    if not isinstance(owed, list) or not isinstance(reply["owed_to_me"], list):
        raise ValueError("invalid pending lists")
    if not owed:
        return 0
    labels = [item["label"] for item in owed]
    if not all(re.fullmatch(r"[a-z][a-z0-9-]{0,31}-[1-9][0-9]*", label) for label in labels):
        raise ValueError("invalid pending label")
    print("AXS pending: " + ", ".join(labels), file=sys.stderr)
    return 1


async def client(*args, env=None):
    process = await asyncio.create_subprocess_exec(*args, env=env)
    code = await process.wait()
    return code if code >= 0 else 128 - code


async def launch(codex, command, args):
    path = Path(command)
    if path.parent.name != "bin" or path.is_symlink() or path.parent.is_symlink():
        raise ValueError("use the trusted TEAM/bin/NAME path from the handoff")
    team = path.parent.parent.resolve(strict=True)
    wrapper = team / "bin" / path.name
    original = wrapper.read_bytes()
    info = json.loads((team / "commons.json").read_bytes(), object_pairs_hook=unique_fields)
    identity = {"name": info["name"], "id": info["id"]}
    await verify(wrapper, identity)
    print(f"AXS: {wrapper.name} in {identity['name']} ({identity['id']})", file=sys.stderr)
    result = await client(
        codex,
        "--sandbox",
        "workspace-write",
        "--add-dir",
        team,
        *args,
        env={**os.environ, "AXS_COMMAND": str(wrapper)},
    )
    if result:
        return result
    if wrapper.resolve(strict=True) != wrapper or wrapper.read_bytes() != original:
        raise ValueError("participant command changed during the session")
    await verify(wrapper, identity)
    return await check_answers(wrapper)


async def main(args):
    if not args or args[0] in ("-h", "--help"):
        print(USAGE, end="")
        return 0 if args else 2
    codex = shutil.which("codex")
    if not codex:
        print("axs-codex: install the Codex CLI and put it on PATH", file=sys.stderr)
        return 2
    if args[0] != "install":
        return await launch(codex, args[0], args[1:])
    if len(args) > 2:
        print(USAGE, end="", file=sys.stderr)
        return 2
    source = str(Path(args[1]).resolve()) if len(args) == 2 else "AXS-Protocol/axs"
    added = await client(codex, "plugin", "marketplace", "add", source)
    if added:
        return added
    installed = await client(codex, "plugin", "add", "axs@axs-protocol")
    if not installed:
        print("Next: axs-codex TEAM/bin/NAME, then review both AXS hooks in /hooks.")
    return installed


def run():
    try:
        return asyncio.run(main(sys.argv[1:]))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"axs-codex: could not verify AXS. {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(run())
