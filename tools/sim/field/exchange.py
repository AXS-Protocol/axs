"""Run the field exchange, or check the command observations from a worker round."""

import argparse
import json
import platform
import re
import shutil
import sys
import tempfile
from itertools import islice
from pathlib import Path, PurePosixPath

from tests.scenarios.harness import REPO, Commons, expect_ok, run
from tools.sim.paths import named, new_run


class IncompleteError(Exception):
    pass


HEADER = {"commit": str, "interpreter": str, "python": str, "source": str}
ROW = {"wrapper": str, "argv": [str], "exit": int, "reply": {"ok": bool}}
HEAD = {"position": int, "hash": str}
RECORD = {"author": str, "kind": str, "recipients": [str]}
REPLIES = {
    "whoami": {"participant": str, "commons": {"id": str}},
    "submit": {"record": {"label": str, "id": str}},
    "worklist": {"items": [{"label": str, "record": {**RECORD, "id": str}}]},
    "receive": {"received": [{"id": str, "label": str, "duplicate": bool}]},
    "pending": {"owed_to_me": [{"id": str, "waiting_on": [str]}]},
    "receipt": {"record": {"id": str}, "answer": str, "recipients": dict},
    "status": {"journal": HEAD},
    "read": {"label": str, "record": {**RECORD, "id": str, "causes": [str]}},
    "audit": {"audit": str, **HEAD},
}


def validate(value, shape, path):
    expected = shape if isinstance(shape, type) else type(shape)
    if type(value) is not expected:
        raise IncompleteError(f"{path} must be {expected.__name__}")
    if isinstance(shape, dict):
        for key, child in shape.items():
            if key not in value:
                raise IncompleteError(f"missing {path}.{key}")
            validate(value[key], child, f"{path}.{key}")
    elif isinstance(shape, list):
        for index, member in enumerate(value):
            validate(member, shape[0], f"{path}[{index}]")


def checkpoints(rows, names):
    count = len(names) + 17
    observed = list(islice(rows, count + 1))
    if len(observed) < count:
        raise IncompleteError(f"expected {count} checkpoints, got {len(observed)}")
    for index, row in enumerate(observed, 1):
        validate(row, ROW, f"checkpoint {index}")
        if not row["argv"]:
            raise IncompleteError(f"empty argv at checkpoint {index}")
    return iter(observed)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_identities(rows, names):
    bindings = {}
    commons_ids = set()
    for name in names:
        row = next(rows)
        require(row["argv"][0] == "whoami" and row["exit"] == 0, "expected initial whoami")
        require(len(row["argv"]) == 1, "wrong arguments for whoami")
        identity = row["reply"]
        validate(identity, REPLIES["whoami"], "whoami")
        address = row["wrapper"]
        require(identity["ok"] is True and identity["participant"] == name, "wrong participant")
        require(PurePosixPath(address).name == name, "wrong recorded wrapper name")
        bindings[name] = address
        commons_ids.add(identity["commons"]["id"])
    require(len(bindings) == len(names), "repeated participant")
    require(len(commons_ids) == 1, "mixed commons")
    return bindings


def options(args, allowed, command):
    error = f"wrong arguments for {command}"
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    for key in sorted(allowed):
        if key == "--body-stdin":
            parser.add_argument(key, dest=key, action="append_const", const=True)
        else:
            parser.add_argument(key, dest=key, action="append")
    try:
        parsed, extra = parser.parse_known_args(args)
    except argparse.ArgumentError as exc:
        raise ValueError(error) from exc
    supplied = {key: values for key, values in vars(parsed).items() if values}
    require(not extra and all(len(values) == 1 for values in supplied.values()), error)
    return {key: values[0] for key, values in supplied.items()}


def check_submit(args, record, recipients, cause):
    error = "wrong arguments for submit"
    bodies = {"--body", "--body-file", "--body-stdin"}
    opts = options(args, bodies | {"--to", "--kind", "--id", "--cause"}, "submit")
    require(len(bodies.intersection(opts)) == 1, error)
    if "--body" in opts:
        body = opts["--body"]
        require(body.strip(" \t\n\r\v\f") and "\x00" not in body, error)
    if "--body-file" in opts:
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", opts["--body-file"]), error)
    require(sorted(opts.get("--to", "").split(",")) == sorted(recipients), error)
    require(opts.get("--id", record["id"]) == record["id"], error)
    if cause is None:
        require(opts.get("--kind") == "request" and "--cause" not in opts, error)
    else:
        require(opts.get("--kind") == "result", error)
        require(opts.get("--cause") in (cause["label"], cause["id"]), error)


def check_arguments(command, supplied, record):
    if command == "worklist":
        limit = options(supplied, {"--limit"}, command).get("--limit", "8")
        valid = re.fullmatch(r"0{0,17}8", limit)
    elif command in {"receive", "receipt", "read"}:
        valid = supplied in ([record["label"]], [record["id"]])
    elif command == "audit":
        valid = supplied == ["--artifacts"]
    else:
        valid = not supplied
    require(valid, f"wrong arguments for {command}")


def reader(it, bindings):
    def take(actor, command, record=None, *, code=0, recipients=()):
        row = next(it)
        wanted = (bindings[actor], command, code)
        seen = (row["wrapper"], row["argv"][0], row["exit"])
        require(seen == wanted, f"expected {wanted}, saw {seen}")
        obj = row["reply"]
        require(obj["ok"] is (code == 0), f"wrong reply ending for {command}")
        shape = {"refusal": {"code": str}} if code else REPLIES[command]
        validate(obj, shape, command)
        args = row["argv"][1:]
        if command == "submit":
            check_submit(args, obj["record"], recipients, record)
        else:
            check_arguments(command, args, record)
        return obj

    return take


def check(rows, participants):
    """Replay observations without opening a commons or invoking a participant."""
    author, first, second = participants[:3]
    observer = participants[-1] if len(participants) == 4 else author
    it = checkpoints(rows, participants)
    bindings = check_identities(it, participants)

    take = reader(it, bindings)
    opening = take(author, "submit", recipients=(first, second))["record"]
    label = opening["label"]

    def answer(wrapper):
        items = take(wrapper, "worklist")["items"]
        item = next((item for item in items if item["label"] == label), None)
        require(item is not None, f"{label} missing from {wrapper}'s worklist")
        record = item["record"]
        require(record["id"] == opening["id"] and record["kind"] == "request", "wrong request")
        require(record["author"] == author, "wrong author")
        require(record["recipients"] == sorted((first, second)), "wrong recipients")
        received = take(wrapper, "receive", opening)["received"]
        require(
            received == [{"id": opening["id"], "label": label, "duplicate": False}],
            "expected first reception",
        )
        return take(wrapper, "submit", opening, recipients=(author,))["record"]

    result1 = answer(first)
    partial = take(observer, "receipt", opening)
    for peer in (first, second):
        validate(partial["recipients"], {peer: {"state": str, "answered_by": [str]}}, "partial")
    pending = take(author, "pending")["owed_to_me"]
    require(
        any(p["id"] == opening["id"] and p["waiting_on"] == [second] for p in pending),
        "second recipient must still owe the answer",
    )
    require(
        partial["record"]["id"] == opening["id"]
        and partial["answer"] == "open"
        and partial["recipients"][first]["state"] == "received"
        and partial["recipients"][second]["answered_by"] == []
        and partial["recipients"][first]["answered_by"] == [result1["label"]]
        and partial["recipients"][second]["state"] == "admitted",
        "wrong partial receipt",
    )
    before = take(observer, "status")["journal"]
    refusal = take(second, "receive", opening, code=2)["refusal"]
    require(refusal["code"] == "not_presented", "wrong refusal")
    after = take(observer, "status")["journal"]
    require(
        (before["position"], before["hash"]) == (after["position"], after["hash"]),
        "refusal changed journal",
    )
    result2 = answer(second)
    receipt = take(observer, "receipt", opening)
    validate(receipt, {"state": str, "observed_position": int}, "receipt")
    for peer in (first, second):
        validate(
            receipt["recipients"],
            {peer: {"state": str, "answered_by": [str]}},
            "receipt.recipients",
        )
        require(receipt["recipients"][peer]["state"] == "received", f"wrong final state for {peer}")
    require(
        receipt["record"]["id"] == opening["id"]
        and receipt["answer"] == "answered"
        and receipt["state"] == "received",
        "request did not close",
    )
    require(set(receipt["recipients"]) == {first, second}, "unexpected receipt recipient")
    for peer, result in ((first, result1), (second, result2)):
        require(
            receipt["recipients"][peer]["answered_by"] == [result["label"]],
            f"wrong result for {peer}",
        )
        result_read = take(observer, "read", result)
        require(result_read["label"] == result["label"], "wrong result label")
        record = result_read["record"]
        require(record["id"] == result["id"], "wrong result id")
        require(
            record["kind"] == "result"
            and record["author"] == peer
            and record["causes"] == [opening["id"]]
            and record["recipients"] == [author],
            f"{result['label']} does not answer {label}",
        )
    closing = take(observer, "status")["journal"]
    # Only the second recipient's first presentation, reception and result append events.
    require(
        closing["position"] == after["position"] + 3,
        "closing journal must advance by exactly three events",
    )
    audit = take(observer, "audit")
    require(
        audit["audit"] == "pass"
        and audit["position"] == closing["position"] == receipt["observed_position"]
        and audit["hash"] == closing["hash"],
        "audit must pass at the closing position",
    )
    require(next(it, None) is None, "unexpected extra checkpoint")


def scripted(root, stream, four):
    commons = Commons(root)
    expect_ok(commons.op("init", "--name", "field"))
    names = ["author", "first", "second"]
    if four:
        names.append("observer")
    wrappers = [commons.wrapper(name) for name in names]
    for wrapper in wrappers:
        command = expect_ok(commons.op("enroll", wrapper.name))["command"]
        require(command == str(wrapper), "unexpected enrollment command")
    for name in names:
        (root / name).mkdir()

    def call(wrapper, *args):
        reply = run([wrapper, *args], cwd=root / wrapper.name, env={"PYTHONPATH": None}, timeout=12)
        row = {"wrapper": str(wrapper), "argv": args, "exit": reply.status, "reply": reply.obj}
        print(json.dumps(row), file=stream, flush=True)
        return reply.obj

    author, first, second = wrappers[:3]
    observer = wrappers[-1] if four else author
    for wrapper in wrappers:
        call(wrapper, "whoami")
    label = call(
        author,
        "submit",
        "--to",
        "first,second",
        "--kind",
        "request",
        "--body",
        "Send your participant name.",
    )["record"]["label"]

    def answer(wrapper):
        call(wrapper, "worklist")
        call(wrapper, "receive", label)
        return call(
            wrapper,
            "submit",
            "--to",
            "author",
            "--kind",
            "result",
            "--cause",
            label,
            "--body",
            wrapper.name,
        )["record"]["label"]

    result1 = answer(first)
    call(observer, "receipt", label)
    call(author, "pending")
    call(observer, "status")
    call(second, "receive", label)
    call(observer, "status")
    result2 = answer(second)
    call(observer, "receipt", label)
    for result in (result1, result2):
        call(observer, "read", result)
    call(observer, "status")
    call(observer, "audit", "--artifacts")
    return wrappers


def generate(trace, four):
    git = shutil.which("git")
    require(git, "git is needed to identify the checkout")
    version = run([git, "rev-parse", "HEAD"], cwd=REPO, raw=True)
    require(version.status == 0, "could not identify the checkout")
    header = {
        "commit": version.text.strip(),
        "interpreter": sys.executable,
        "python": platform.python_version(),
        "source": "stand-ins",
    }
    with (
        trace.open("x", encoding="utf-8") as stream,
        tempfile.TemporaryDirectory(dir=trace.parent) as tmp,
    ):
        print(json.dumps(header), file=stream, flush=True)
        wrappers = scripted(Path(tmp), stream, four)
    return [w.name for w in wrappers]


def reject_constant(token):
    raise ValueError(token)


def unique_members(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON member")
    return obj


def read_rows(stream):
    for number, line in enumerate(stream, 1):
        try:
            yield json.loads(
                line.decode("utf-8"),
                parse_constant=reject_constant,
                object_pairs_hook=unique_members,
            )
        except UnicodeDecodeError as exc:
            raise IncompleteError(f"invalid UTF-8 on line {number}") from exc
        except (ValueError, RecursionError) as exc:
            raise IncompleteError(f"invalid JSON on line {number}") from exc


def replay(trace, participants):
    with trace.open("rb") as stream:
        rows = read_rows(stream)
        metadata = next(rows, None)
        validate(metadata, HEADER, "header")
        if not all(metadata[key].strip() for key in HEADER):
            raise IncompleteError("missing run identity")
        check(rows, participants)
    print(f"Field exchange passed ({metadata['source']}, {metadata['commit']}).")


def report(outcome, error, code):
    reason = " ".join(str(error).splitlines())
    print(f"field exchange: {outcome}: {reason}", file=sys.stderr)
    raise SystemExit(code)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", nargs=5, metavar=("RUN", "AUTHOR", "FIRST", "SECOND", "OBSERVER"))
    mode.add_argument("--four-stand-ins", action="store_true")
    mode.add_argument("--prepare", action="store_true", help="reserve a worker trace directory")
    args = parser.parse_args()
    try:
        if args.check:
            run_name, *participants = args.check
            folder = named(run_name)
            for participant in participants:
                named(participant, folder)
            trace = named("field.jsonl", folder)
        else:
            folder = new_run("field")
            print(folder.name, flush=True)
            if args.prepare:
                return
            trace = named("field.jsonl", folder)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        if not args.check:
            participants = generate(trace, args.four_stand_ins)
        elif not trace.is_file():
            raise IncompleteError("run has no regular field.jsonl trace")
        replay(trace, participants)
    except (IncompleteError, OSError, UnicodeError, KeyError) as exc:
        report("incomplete", exc, 2)
    except (ValueError, AssertionError) as exc:
        report("FAIL", exc, 1)


if __name__ == "__main__":
    main()
