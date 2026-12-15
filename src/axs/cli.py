"""The AXS command line (Appendix A), argument parsing and output."""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import shlex
import sys
from collections.abc import Callable, Sequence
from contextlib import suppress
from typing import Any, NoReturn

from axs import __version__, commons, guidance, onboarding, rules
from axs import vocabulary as v
from axs.outcome import (
    COMMITTED_NO,
    COMMITTED_UNKNOWN,
    Body,
    Ending,
    Failure,
    FailureError,
    Progress,
    Publication,
    RefusalError,
    Success,
    Usage,
    exception_cause,
)

ENROLLMENT_VARIABLE = "AXS_ENROLLMENT"
STDIN_CHUNK = 1 << 16

Handler = Callable[[argparse.Namespace, Progress], Ending]


class UsageError(Exception):
    """The command line is wrong; the message says how."""


class HelpRequestedError(Exception):
    """Return the selected parser's help through the normal JSON writer."""


class _Parser(argparse.ArgumentParser):
    """An argument parser that reports errors as UsageError instead of exiting."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs, add_help=False, allow_abbrev=False)
        self.add_argument("--help", action="help", help="show this command's usage")

    def print_help(self, file: Any = None) -> NoReturn:
        raise HelpRequestedError(self.prog, self.format_usage())

    def error(self, message: str) -> NoReturn:
        """Raise the error instead of printing it and exiting."""
        raise UsageError(f"{self.prog}: {message}. Try {self.prog} --help.")


class _Once(argparse.Action):
    """Store an option's value, refusing the option when it is given twice."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[object] | None,
        option_string: str | None = None,
    ) -> None:
        """Store the value once."""
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"{option_string} is given more than once")
        setattr(namespace, self.dest, values)


def main(argv: Sequence[str] | None = None) -> int:
    """Run one command, print its reply, and return its exit status."""
    diagnostics: list[str] = []
    progress = Progress(diagnostics=diagnostics)
    ending = run(sys.argv[1:] if argv is None else list(argv), progress=progress)
    status = ending.exit_status()
    try:
        _write(1, _output(ending))
    except (OSError, KeyboardInterrupt):
        status = v.EXIT_OUTPUT
        diagnostic = "axs: standard output incomplete. Discard partial output."
        if progress.admitted_id:
            diagnostic += f" Admitted record: {progress.admitted_id}."
        diagnostics = [diagnostic]
    for line in diagnostics:
        with suppress(OSError, KeyboardInterrupt):
            _write(2, (line + "\n").encode("utf-8", "replace"))
    return status


def run(argv: list[str], *, progress: Progress | None = None) -> Ending:
    """Run one command line and return how it ended."""
    try:
        if not argv:
            argv = ["--help"]
        if argv == ["--version"]:
            argv = ["version"]
        if argv[:1] == ["help"]:
            topic = argv[1:]
            if len(topic) > 1 and topic not in (["artifact", "put"], ["artifact", "get"]):
                raise UsageError("axs help: expected a command or artifact action")
            if len(topic) == 1 and topic[0] in guidance.GUIDES:
                return Success(
                    {
                        "help": "Run each command below with your assigned participant path.",
                        "steps": [*guidance.GUIDES[topic[0]]],
                    }
                )
            if topic in (["--help"], ["-h"], ["help"]):
                topic = []
            if topic and topic[0].startswith("-"):
                raise UsageError("axs help: expected a command")
            argv = [*topic, "--help"]
        # A registered short flag lets argparse treat -hello as a cluster starting with -h.
        stop = argv.index("--") if "--" in argv else len(argv)
        options = ["--help" if arg == "-h" else arg for arg in argv[:stop]]
        args = _parser().parse_args([*options, *argv[stop:]])
    except HelpRequestedError as help_text:
        return Success(guidance.describe(*help_text.args))
    except UsageError as error:
        return Usage(str(error))
    return _dispatch(args, progress or Progress())


def _dispatch(args: argparse.Namespace, progress: Progress) -> Ending:
    try:
        commons.require_platform()
        handler: Handler = args.handler
        return handler(args, progress)
    except UsageError as error:
        return Usage(str(error))
    except RefusalError as error:
        return error.refusal
    except (Exception, KeyboardInterrupt) as error:
        if progress.publication is not None:
            return _publication_failure(error, progress.publication)
        failure = error.failure if isinstance(error, FailureError) else _unexpected(error, progress)
        return _finish_failure(failure, args, progress)


def _unexpected(error: BaseException, progress: Progress) -> Failure:
    """Map an unexpected exception to failure ``file_error`` or ``storage_error``."""
    code = v.FILE_ERROR if isinstance(error, OSError) else v.STORAGE_ERROR
    committed = COMMITTED_UNKNOWN if progress.commit_attempted else COMMITTED_NO
    detail = f"The command ended unexpectedly: {type(error).__name__}: {error}"
    return Failure(code, committed, detail)


def _publication_failure(error: BaseException, publication: Publication) -> Failure:
    """Keep the staged ID unambiguous even when the error names another file."""
    code = v.FILE_ERROR if isinstance(error, OSError) else v.STORAGE_ERROR
    return Failure(
        error.failure.code if isinstance(error, FailureError) else code,
        COMMITTED_UNKNOWN,
        (
            f"Publication failed ({exception_cause(error)}). "
            f"Before continuing, compare the staged ID {publication.commons_id} "
            "with commons.id in status or the id in commons.json. A match means this "
            "command took effect. A different ID means another commons is in that folder."
        ),
        next=f"axs status --commons {shlex.quote(publication.target)}",
        position=error.failure.position if isinstance(error, FailureError) else None,
    )


def _finish_failure(failure: Failure, args: argparse.Namespace, progress: Progress) -> Failure:
    """Give the recovery step for the last known state of this command."""
    if failure.next is not None:
        return failure
    if progress.draft_id is not None:
        return dataclasses.replace(failure, next=f"axs resubmit {progress.draft_id}")
    if progress.admitted_id is not None:
        return dataclasses.replace(failure, next=f"axs read {progress.admitted_id}")
    if failure.committed == COMMITTED_UNKNOWN:
        return dataclasses.replace(failure, next=_unknown_next(args))
    return failure


def _unknown_next(args: argparse.Namespace) -> str:
    command = args.command_name
    if command == "enroll":
        return (
            f"Run bin/{args.name} whoami in the same commons. "
            f"If it confirms {args.name}, enrollment succeeded. "
            "Retry the same enroll only if it reports not_enrolled."
        )
    if command == "signal":
        return (
            "Check the commons with axs status. "
            "It shows totals, not the outcome of this attempt. "
            "Read the receipt of the record the signal was about with axs receipt RECORD. "
            "Do not repeat this signal: what waits is in the worklist "
            "whether or not a signal arrives."
        )
    return f"axs status, then axs {command} again if it did not take effect"


def _output(ending: Ending) -> bytes:
    if isinstance(ending, Body):
        return ending.text.encode("utf-8")
    text = json.dumps(ending.document(), indent=2, ensure_ascii=False) + "\n"
    return text.encode("utf-8", "replace")


def _write(fd: int, data: bytes) -> None:
    """Bypass Python's buffers so a shutdown flush cannot replace exit 74 with 120."""
    pending = memoryview(data)
    while pending:
        count = os.write(fd, pending)
        if not count:
            raise OSError("write made no progress")
        pending = pending[count:]


# Contexts.


def _participant(args: argparse.Namespace, progress: Progress) -> commons.Context:
    """Return the context of a participant command, or end with a usage error."""
    if args.enrollment is not None:
        return commons.Context.for_enrollment(str(args.enrollment), progress)
    path = os.environ.get(ENROLLMENT_VARIABLE)
    if not path:
        if args.command_name in ("status", "audit"):
            raise UsageError(
                f"Run axs {args.command_name} --commons DIR or use your assigned command."
            )
        raise UsageError(
            f"axs {args.command_name}: use your assigned participant command. "
            "A participant command needs --enrollment FILE "
            f"or the environment variable {ENROLLMENT_VARIABLE}"
        )
    return commons.Context.for_enrollment(path, progress, source=ENROLLMENT_VARIABLE)


def _operator(args: argparse.Namespace, progress: Progress) -> commons.Context:
    """Return the context of an operator command."""
    return commons.Context.for_commons(str(args.commons), progress)


def _either(args: argparse.Namespace, progress: Progress) -> commons.Context:
    """Return the context of ``status``: a commons, or an enrollment."""
    if args.commons is not None and args.enrollment is not None:
        raise UsageError(f"axs {args.command_name}: give --commons or --enrollment, not both")
    if args.commons is not None:
        return _operator(args, progress)
    return _participant(args, progress)


# Handlers.


def _version(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs version``."""
    return Success({"axs": v.PROTOCOL, "version": __version__})


def _demo(args: argparse.Namespace, progress: Progress) -> Ending:
    return onboarding.demo()


def _setup(args: argparse.Namespace, progress: Progress) -> Ending:
    ctx = commons.Context.for_commons(".axs" if args.commons is None else args.commons, progress)
    return onboarding.setup(
        ctx, "team" if args.name is None else args.name, (args.first, *args.others)
    )


def _message(args: argparse.Namespace, progress: Progress) -> Ending:
    if args.command_name == "ask" and (
        not args.target or "," in args.target or args.target == "@all"
    ):
        raise UsageError("axs ask needs one name. Use submit --to for a group.")
    ctx = _participant(args, progress)
    data = _read_stdin() if args.body_stdin else None
    if args.command_name == "answer":
        return commons.answer(ctx, args.target, args.body, data, args.id)
    request = commons.SubmitRequest(
        args.target, v.KIND_QUESTION, body=args.body, body_bytes=data, record_id=args.id
    )
    return commons.submit(ctx, request)


def _check(args: argparse.Namespace, progress: Progress) -> Ending:
    return commons.check(_participant(args, progress), args.limit)


def _whoami(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs whoami``."""
    return commons.whoami(_participant(args, progress))


def _submit(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs submit``."""
    if not args.to:
        raise UsageError("axs submit: --to names no recipient")
    if args.to != "@all" and "@all" in args.to.split(","):
        raise UsageError("axs submit: @all must stand alone")
    ctx = _participant(args, progress)
    request = commons.SubmitRequest(
        to=str(args.to),
        kind=str(args.kind),
        body=args.body,
        subject=args.subject,
        body_file=args.body_file,
        body_bytes=_read_stdin() if args.body_stdin else None,
        causes=tuple(args.cause or ()),
        refs=tuple(args.ref or ()),
        record_id=args.id,
    )
    return commons.submit(ctx, request)


def _read_stdin() -> bytes:
    """Read standard input to its end, keeping one byte more than a body may hold."""
    kept = bytearray()
    stream = sys.stdin.buffer if sys.stdin is not None else None
    if stream is None:
        return b""
    while chunk := stream.read(STDIN_CHUNK):
        kept.extend(chunk[: v.BODY_BYTES + 1 - len(kept)])
    return bytes(kept)


def _resubmit(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs resubmit ID``."""
    return commons.resubmit(_participant(args, progress), str(args.draft))


def _discard(args: argparse.Namespace, progress: Progress) -> Ending:
    return commons.discard(_participant(args, progress), str(args.draft))


def _drafts(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs drafts``."""
    return commons.drafts(_participant(args, progress))


def _worklist(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs worklist``."""
    return commons.worklist(_participant(args, progress), args.limit)


def _receive(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs receive RECORD...``."""
    return commons.receive(_participant(args, progress), tuple(args.records))


def _receipt(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs receipt RECORD``."""
    return commons.receipt(_participant(args, progress), str(args.record))


def _await(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs await RECORD --until STATE``."""
    ctx = _participant(args, progress)
    return commons.await_state(ctx, str(args.record), str(args.until), args.seconds)


def _watch(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs watch``."""
    return commons.watch(_participant(args, progress), args.seconds)


def _read(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs read`` in its three forms."""
    _check_read_form(args)
    request = commons.ReadRequest(
        record=args.record,
        exchange=args.exchange,
        since=args.since,
        all=bool(args.all),
        filters=rules.ReadFilters(args.author, args.kind, args.subject_contains, args.text),
        limit=args.limit,
    )
    ending = commons.read(_participant(args, progress), request)
    if args.body and isinstance(ending, Success):
        record = ending.reply["record"]
        if not isinstance(record, dict) or not isinstance(body := record.get("body"), str):
            raise FailureError(v.STORAGE_ERROR, COMMITTED_NO, "Stored record body is not text.")
        return Body(body)
    return ending


def _check_read_form(args: argparse.Namespace) -> None:
    """Exactly one of RECORD, --exchange and --since leads; --all goes only with --since."""
    prefix = "axs read:"
    if args.body and args.record is None:
        raise UsageError(f"{prefix} --body requires a single record")
    filters = (args.author, args.kind, args.subject_contains, args.text)
    if (args.record is not None or args.exchange is not None) and any(
        x is not None for x in filters
    ):
        raise UsageError(f"{prefix} filters require --since without RECORD or --exchange")
    if args.record is not None:
        if (
            args.exchange is not None
            or args.since is not None
            or args.all
            or args.limit is not None
        ):
            raise UsageError(f"{prefix} RECORD takes no --exchange, --since, --all or --limit")
        return
    if args.exchange is not None:
        if args.all:
            raise UsageError(f"{prefix} --all goes with --since, not with --exchange")
        return
    if args.since is None:
        raise UsageError(
            f"{prefix} give RECORD, --exchange RECORD or --since POSITION. "
            "For a search start with read --since 0. Add --all for shared history."
        )


def _pending(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs pending``."""
    return commons.pending(_participant(args, progress))


def _artifact_put(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs artifact put NAME``."""
    return commons.artifact_put(_participant(args, progress), str(args.name))


def _artifact_get(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs artifact get SHA256 [--from RECORD]``."""
    return commons.artifact_get(_participant(args, progress), str(args.sha256), args.source)


def _signal(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs signal NAME``."""
    ctx = _participant(args, progress)
    return commons.send_signal(ctx, str(args.name), float(v.SIGNAL_TIMEOUT_SECONDS))


def _init(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs init --commons DIR --name NAME``."""
    return commons.init(str(args.commons), str(args.name), progress=progress)


def _enroll(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs enroll --commons DIR NAME``."""
    ctx = _operator(args, progress)
    runtime = v.RUNTIME_UNSPECIFIED if args.runtime is None else str(args.runtime)
    return commons.enroll(ctx, str(args.name), runtime, args.signal_command)


def _set_signal(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs set-signal --commons DIR NAME``."""
    return commons.set_signal(_operator(args, progress), str(args.name), args.signal_command)


def _status(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs status``."""
    return commons.status(_either(args, progress))


def _audit(args: argparse.Namespace, progress: Progress) -> Ending:
    """``axs audit``."""
    return commons.audit_commons(_either(args, progress), check_artifacts=bool(args.artifacts))


# The parser.


def _parser() -> _Parser:
    """Build the parser of every command."""
    parser = _Parser(prog="axs", description="Run axs help COMMAND for command usage.")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name: str, handler: Handler, *, participant: bool = True) -> _Parser:
        sub: _Parser = commands.add_parser(name)
        sub.set_defaults(handler=handler, command_name=name)
        if participant:
            sub.add_argument("--enrollment", action=_Once, metavar="FILE")
        return sub

    command("version", _version, participant=False)
    command("demo", _demo, participant=False)
    setup = command("setup", _setup, participant=False)
    _add_commons(setup, required=False)
    setup.add_argument("--name", action=_Once, metavar="NAME")
    setup.add_argument("first", metavar="NAME")
    setup.add_argument("others", nargs="+", metavar="NAME")
    for verb, target in (("ask", "NAME"), ("answer", "RECORD")):
        message = command(verb, _message)
        message.add_argument("target", metavar=target)
        body = message.add_mutually_exclusive_group(required=True)
        body.add_argument("body", nargs="?", metavar="TEXT")
        body.add_argument("--body-stdin", action="store_true")
        message.add_argument("--id", action=_Once, metavar="UUID")
    command("check", _check).add_argument("--limit", action=_Once, metavar="N")
    command("whoami", _whoami)
    _add_submit(command("submit", _submit))
    command("resubmit", _resubmit).add_argument("draft", metavar="ID")
    command("discard", _discard).add_argument("draft", metavar="ID")
    command("drafts", _drafts)
    command("worklist", _worklist).add_argument("--limit", action=_Once, metavar="N")
    command("receive", _receive).add_argument("records", nargs="+", metavar="RECORD")
    command("receipt", _receipt).add_argument("record", metavar="RECORD")
    _add_await(command("await", _await))
    command("watch", _watch).add_argument("--seconds", action=_Once, metavar="N")
    _add_read(command("read", _read))
    command("pending", _pending)
    _add_artifact(commands)
    command("signal", _signal).add_argument("name", metavar="NAME")
    _add_init(command("init", _init, participant=False))
    _add_enroll(command("enroll", _enroll, participant=False))
    _add_set_signal(command("set-signal", _set_signal, participant=False))
    _add_commons(command("status", _status), required=False)
    audit = command("audit", _audit)
    _add_commons(audit, required=False)
    audit.add_argument("--artifacts", action="store_true", help="re-hash stored artifact files")
    return parser


def _add_commons(parser: _Parser, *, required: bool) -> None:
    """Add ``--commons DIR``."""
    parser.add_argument("--commons", action=_Once, metavar="DIR", required=required)


def _add_submit(parser: _Parser) -> None:
    """Add the options of ``submit``."""
    parser.add_argument("--to", action=_Once, required=True, metavar="NAME[,NAME...]|@all")
    parser.add_argument("--kind", action=_Once, required=True, metavar="KIND")
    body = parser.add_mutually_exclusive_group(required=True)
    body.add_argument("--body", action=_Once, metavar="TEXT")
    body.add_argument("--body-file", action=_Once, metavar="NAME")
    body.add_argument("--body-stdin", action="store_true")
    parser.add_argument("--subject", action=_Once, metavar="TEXT")
    parser.add_argument("--cause", action="append", metavar="RECORD")
    parser.add_argument("--ref", action="append", metavar="SHA256[:NAME]")
    parser.add_argument("--id", action=_Once, metavar="UUID")


def _add_await(parser: _Parser) -> None:
    """Add the arguments of ``await``."""
    parser.add_argument("record", metavar="RECORD")
    parser.add_argument("--until", action=_Once, required=True, metavar="STATE")
    parser.add_argument("--seconds", action=_Once, metavar="N")


def _add_read(parser: _Parser) -> None:
    """Add the arguments of ``read``."""
    parser.add_argument("record", nargs="?", metavar="RECORD")
    parser.add_argument("--exchange", action=_Once, metavar="RECORD")
    parser.add_argument("--since", action=_Once, metavar="POSITION")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--body", action="store_true", help="write the exact body of one record")
    parser.add_argument("--author", action=_Once, metavar="NAME")
    parser.add_argument("--kind", action=_Once, metavar="KIND")
    parser.add_argument("--subject-contains", action=_Once, metavar="TEXT")
    parser.add_argument("--text", action=_Once, metavar="TEXT")
    parser.add_argument("--limit", action=_Once, metavar="N")


def _add_artifact(commands: argparse._SubParsersAction[_Parser]) -> None:
    """Add ``artifact put NAME`` and ``artifact get SHA256 [--from RECORD]``."""
    artifact: _Parser = commands.add_parser("artifact")
    actions = artifact.add_subparsers(dest="action", required=True)
    for name, handler, argument in (
        ("put", _artifact_put, "name"),
        ("get", _artifact_get, "sha256"),
    ):
        sub: _Parser = actions.add_parser(name)
        sub.set_defaults(handler=handler, command_name=f"artifact {name}")
        sub.add_argument(argument, metavar=argument.upper())
        if name == "get":
            sub.add_argument("--from", dest="source", action=_Once, metavar="RECORD")
        sub.add_argument("--enrollment", action=_Once, metavar="FILE")


def _add_init(parser: _Parser) -> None:
    """Add the options of ``init``."""
    _add_commons(parser, required=True)
    parser.add_argument("--name", action=_Once, required=True, metavar="NAME")


def _add_enroll(parser: _Parser) -> None:
    """Add the arguments of ``enroll``."""
    _add_commons(parser, required=True)
    parser.add_argument("name", metavar="NAME")
    parser.add_argument("--runtime", action=_Once, metavar="TEXT")
    parser.add_argument("--signal-command", action=_Once, metavar="JSON_ARRAY")


def _add_set_signal(parser: _Parser) -> None:
    """Add the arguments of ``set-signal``."""
    _add_commons(parser, required=True)
    parser.add_argument("name", metavar="NAME")
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--signal-command", action=_Once, metavar="JSON_ARRAY")
    choice.add_argument("--none", action="store_true")
