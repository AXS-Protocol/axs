"""Replay one exchange with isolated defects and incomplete observations."""

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.sim.field.exchange import check, main, scripted
from tools.sim.paths import new_run


class FieldExchange(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = new_run("field-test")
        cls.addClassCleanup(root.rmdir)
        cls.trace = root / "field.jsonl"
        cls.addClassCleanup(cls.trace.unlink, missing_ok=True)
        stream = io.StringIO()
        with tempfile.TemporaryDirectory(dir=root) as directory:
            wrappers = scripted(Path(directory).resolve(), stream, four=True)
        cls.names = [w.name for w in wrappers]
        cls.baseline = [
            {
                "commit": "test",
                "interpreter": sys.executable,
                "python": sys.version,
                "source": "stand-ins",
            }
        ]
        cls.baseline.extend(json.loads(line) for line in stream.getvalue().splitlines())
        check(cls.baseline[1:], cls.names)

    def outcome(self, rows, code, reason, names=None):
        content = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
        self.check_bytes(content, code, reason, names)

    def check_bytes(self, content, code, reason, names=None):
        self.trace.write_bytes(content)
        argv = ["exchange", "--check", self.trace.parent.name, *(names or self.names)]
        stderr = io.StringIO()
        with (
            patch.object(sys, "argv", argv),
            contextlib.redirect_stderr(stderr),
            self.assertRaises(SystemExit) as stop,
        ):
            main()
        self.assertEqual(stop.exception.code, code)
        kind = "FAIL" if code == 1 else "incomplete"
        self.assertEqual(len(stderr.getvalue().splitlines()), 1)
        self.assertTrue(
            stderr.getvalue().startswith(f"field exchange: {kind}: {reason}"), stderr.getvalue()
        )

    def test_checkpoint_meaning(self):
        audit = "audit must pass at the closing position"
        first = "first-1 does not answer author-1"
        second = "second-1 does not answer author-1"
        journal = self.baseline[13]["reply"]["journal"]
        for index, path, replacement, reason in (
            (13, "journal.position", journal["position"] + 1, "refusal changed journal"),
            (13, "journal.hash", "changed", "refusal changed journal"),
            (12, "refusal.code", "not_a_recipient", "wrong refusal"),
            (9, "recipients.second.state", "received", "wrong partial receipt"),
            (9, "answer", "answered", "wrong partial receipt"),
            (17, "answer", "open", "request did not close"),
            (18, "record.causes", [], first),
            (19, "record.kind", "note", second),
            (21, "position", self.baseline[21]["reply"]["position"] - 1, audit),
            (21, "audit", "fail", audit),
            (1, "participant", "second", "wrong participant"),
            (2, "commons.id", "other", "mixed commons"),
            (5, "ok", False, "wrong reply ending for submit"),
            (6, "items", [], "author-1 missing from first's worklist"),
            (6, "items.0.record.id", "other", "wrong request"),
            (6, "items.0.record.kind", "note", "wrong request"),
            (6, "items.0.record.author", "other", "wrong author"),
            (6, "items.0.record.recipients", ["first"], "wrong recipients"),
            (7, "received.0.duplicate", True, "expected first reception"),
            (10, "owed_to_me.0.waiting_on", [], "second recipient must still owe the answer"),
            (10, "owed_to_me.0.id", "other", "second recipient must still owe the answer"),
            (9, "record.id", "other", "wrong partial receipt"),
            (9, "recipients.first.state", "admitted", "wrong partial receipt"),
            (9, "recipients.first.answered_by", [], "wrong partial receipt"),
            (9, "recipients.second.answered_by", ["second-1"], "wrong partial receipt"),
            (17, "record.id", "other", "request did not close"),
            (17, "state", "admitted", "request did not close"),
            (17, "recipients.first.answered_by", [], "wrong result for first"),
            (17, "recipients.second.answered_by", [], "wrong result for second"),
            (18, "record.id", "other", "wrong result id"),
            (18, "label", "other", "wrong result label"),
            (18, "record.author", "second", first),
            (18, "record.recipients", [], first),
            (17, "observed_position", 0, audit),
            (21, "hash", "other", audit),
        ):
            with self.subTest(index=index, path=path):
                rows = copy.deepcopy(self.baseline)
                obj = rows[index]["reply"]
                *parents, key = path.split(".")
                for parent in parents:
                    obj = obj[int(parent) if parent.isdigit() else parent]
                self.assertNotEqual(obj[key], replacement)
                obj[key] = replacement
                self.outcome(rows, 1, reason)

    def test_final_recipient_states(self):
        for peer in ("first", "second"):
            with self.subTest(peer=peer):
                rows = copy.deepcopy(self.baseline)
                rows[17]["reply"]["recipients"][peer]["state"] = "admitted"
                self.outcome(rows, 1, f"wrong final state for {peer}")

    def test_missing_final_recipient_state_is_incomplete(self):
        rows = copy.deepcopy(self.baseline)
        del rows[17]["reply"]["recipients"]["second"]["state"]
        self.outcome(rows, 2, "missing receipt.recipients.second.state")

    def test_closing_journal_advances_by_exactly_three_events(self):
        for offset in (-1, -2, -4, 0, 1):
            with self.subTest(offset=offset):
                rows = copy.deepcopy(self.baseline)
                closing = rows[20]["reply"]["journal"]["position"]
                for index in (11, 13):
                    rows[index]["reply"]["journal"]["position"] = closing + offset
                self.outcome(rows, 1, "closing journal must advance by exactly three events")

    def test_order_and_membership(self):
        self.outcome([*self.baseline, self.baseline[-1]], 1, "unexpected extra checkpoint")
        rows = copy.deepcopy(self.baseline)
        rows[11], rows[12] = rows[12], rows[11]
        self.outcome(rows, 1, "expected (")
        rows = copy.deepcopy(self.baseline)
        rows[17]["reply"]["recipients"]["other"] = {}
        self.outcome(rows, 1, "unexpected receipt recipient")
        rows = copy.deepcopy(self.baseline)
        rows[4] = rows[1]
        self.outcome(rows, 1, "repeated participant", [*self.names[:3], "author"])

    def test_wrapper_and_command(self):
        for index, key, value, reason in (
            (1, "argv", ["status"], "expected initial whoami"),
            (1, "exit", 2, "expected initial whoami"),
            (1, "wrapper", "/other", "wrong recorded wrapper name"),
            (11, "wrapper", "/other/observer", "expected ("),
            (12, "exit", 0, "expected ("),
            (11, "argv", ["status", "--commons", "other"], "wrong arguments for status"),
            (10, "argv", ["pending", "--enrollment", "other"], "wrong arguments for pending"),
            (5, "argv", ["submit", "--enrollment=other"], "wrong arguments for submit"),
            (5, "argv", ["submit", "--commons", "other"], "wrong arguments for submit"),
        ):
            with self.subTest(index=index, key=key, value=value):
                rows = copy.deepcopy(self.baseline)
                rows[index][key] = value
                self.outcome(rows, 1, reason)

    def arguments(self, index, args, *, valid):
        with self.subTest(index=index, args=args, valid=valid):
            rows = copy.deepcopy(self.baseline)
            command = rows[index]["argv"][0]
            rows[index]["argv"] = [command, *args]
            if valid:
                check(rows[1:], self.names)
            else:
                self.outcome(rows, 1, f"wrong arguments for {command}")

    def test_record_arguments(self):
        for index, origin in ((7, 5), (9, 5), (12, 5), (15, 5), (17, 5), (18, 8), (19, 16)):
            record = self.baseline[origin]["reply"]["record"]
            other = self.baseline[8 if origin == 5 else 5]["reply"]["record"]
            for key in ("id", "label"):
                self.arguments(index, [record[key]], valid=True)
                self.arguments(index, [other[key]], valid=False)
            self.arguments(index, [], valid=False)
            self.arguments(index, [record["id"], record["label"]], valid=False)
        for args in (
            ["--exchange", "first-1"],
            ["--exchange=first-1"],
            ["--since", "0"],
            ["--since=0"],
            ["--all"],
            ["first-1", "--limit=8"],
            ["first-1", "--limit", "8"],
        ):
            self.arguments(18, args, valid=False)

    def test_worklist_and_audit_options(self):
        for index in (6, 14):
            for args in ([], ["--limit", "8"], ["--limit=8"], ["--limit=08"]):
                self.arguments(index, args, valid=True)
            for args in (
                ["--limit"],
                ["--limit="],
                ["--limit", "1"],
                ["--limit=64"],
                ["--limit=8", "--limit", "8"],
                ["--limit=+8"],
                ["--limit=8=8"],
            ):
                self.arguments(index, args, valid=False)
        for args in ([], ["--artifacts=true"], ["--artifacts", "--artifacts"]):
            self.arguments(21, args, valid=False)

    def test_wrapper_selectors_and_unknown_options(self):
        for index in (1, 5, 6, 7, 8, 9, 10, 11, 18, 21):
            original = self.baseline[index]["argv"][1:]
            for option in ("--commons", "--enrollment", "--unknown"):
                for extra in ([option, "other"], [option + "=other"]):
                    self.arguments(index, original + extra, valid=False)

    def test_equivalent_submissions(self):
        request = self.baseline[5]["reply"]["record"]
        for index, to, kind in (
            (5, "second,first", "request"),
            (8, "author", "result"),
            (16, "author", "result"),
        ):
            record = self.baseline[index]["reply"]["record"]
            for joined in (True, False):

                def pair(option, value, joined=joined):
                    return [option + "=" + value] if joined else [option, value]

                args = pair("--kind", kind) + pair("--id", record["id"]) + pair("--to", to)
                for target in ("id", "label"):
                    cause = [] if index == 5 else pair("--cause", request[target])
                    for body in (
                        pair("--body", "a=b"),
                        pair("--body-file", "answer.txt"),
                        ["--body-stdin"],
                    ):
                        self.arguments(index, args + cause + body, valid=True)

    def test_submit_body_option_tokens(self):
        request = ["--kind=request", "--to=first,second"]
        for value in ("-hello", "-hello=x", "--hello", "--"):
            self.arguments(5, [*request, "--body", value], valid=False)
            self.arguments(5, [*request, "--body=" + value], valid=True)
        for value in ("-1", "-1.5", "-", "-hello there"):
            self.arguments(5, [*request, "--body", value], valid=True)
            self.arguments(5, [*request, "--body=" + value], valid=True)

    def test_result_lists_match_submission_exactly(self):
        for index, peer in ((18, "first"), (19, "second")):
            for key, extra in (
                ("causes", self.baseline[1]["reply"]["commons"]["id"]),
                ("recipients", "observer"),
            ):
                with self.subTest(index=index, key=key):
                    rows = copy.deepcopy(self.baseline)
                    rows[index]["reply"]["record"][key].append(extra)
                    self.outcome(rows, 1, f"{peer}-1 does not answer author-1")

    def test_changed_submissions(self):
        request = ["--kind=request", "--to=first,second"]
        body = ["--body=hello"]
        for args in (
            [],
            ["--body="],
            ["--body-file=../outside"],
            ["--body-stdin=x"],
            ["--body=one", "--body-stdin"],
            ["--body", "--body-stdin"],
            ["--body=one", "--body-file=x"],
        ):
            self.arguments(5, request + args, valid=False)
        for extra in (
            ["--cause", "other"],
            ["--cause=other"],
            ["--ref", "a" * 64],
            ["--ref=" + "a" * 64],
            ["--id=other"],
            ["--id", "other"],
            ["--to=first,second"],
            ["--kind", "request"],
            ["extra"],
        ):
            self.arguments(5, request + body + extra, valid=False)
        for args in (
            ["--kind=note", "--to=first,second"],
            ["--kind=request", "--to=first"],
            ["--kind=request", "--to=first,first,second"],
            ["--to=first,second"],
            ["--kind=request"],
        ):
            self.arguments(5, args + body, valid=False)
        for args in (
            [],
            ["--cause=other"],
            ["--cause", "other"],
            ["--cause=author-1", "--cause=author-1"],
        ):
            self.arguments(8, ["--to=author", "--kind=result", *body, *args], valid=False)
        for args in (["--kind=note", "--to=author"], ["--kind=result", "--to=second"]):
            self.arguments(8, [*args, "--cause=author-1", *body], valid=False)

    def test_incomplete_input(self):
        for data, reason in (
            (b"", "header"),
            (b"[]", "header"),
            (b"{}", "missing header.commit"),
            (b"{", "invalid JSON"),
            (b"NaN", "invalid JSON"),
            (b"\xff", "invalid UTF-8 on line 1"),
            (b'{"commit":"a","commit":"b"}', "invalid JSON"),
            (b"[" * 2000, "invalid JSON"),
        ):
            with self.subTest(reason=reason):
                self.check_bytes(data, 2, reason)
        self.outcome(self.baseline[:-1], 2, "expected 21 checkpoints, got 20")
        self.outcome([*self.baseline[:5], *self.baseline[6:]], 2, "expected 21 checkpoints")
        for key in ("reply", "argv", "exit", "wrapper"):
            with self.subTest(missing=key):
                rows = copy.deepcopy(self.baseline)
                del rows[11][key]
                self.outcome(rows, 2, f"missing checkpoint 11.{key}")
        rows = copy.deepcopy(self.baseline)
        del rows[11]["reply"]["journal"]["hash"]
        self.outcome(rows, 2, "missing status.journal.hash")

    def test_wrong_types(self):
        for index, key, value, reason in (
            (0, "commit", [], "header.commit"),
            (0, "source", "", "missing run identity"),
            (1, "wrapper", 1, "checkpoint 1.wrapper"),
            (5, "argv", [], "empty argv"),
            (5, "argv", [None], "checkpoint 5.argv[0]"),
            (5, "exit", False, "checkpoint 5.exit"),
            (11, "reply", None, "checkpoint 11.reply"),
            (11, "reply", {"ok": 1}, "checkpoint 11.reply.ok"),
            (6, "reply", {"ok": True, "items": [None]}, "worklist.items[0]"),
            (11, "reply", {"ok": True, "journal": {"position": True}}, "status.journal.position"),
        ):
            with self.subTest(index=index, key=key, value=value):
                rows = copy.deepcopy(self.baseline)
                rows[index][key] = value
                self.outcome(rows, 2, reason)
        rows = copy.deepcopy(self.baseline)
        rows[11] = []
        self.outcome(rows, 2, "checkpoint 11 must be dict")

    def test_check_refuses_invalid_names_and_linked_trace(self):
        root = new_run("field-test")
        self.addCleanup(root.rmdir)
        with (
            tempfile.TemporaryDirectory(dir=root) as directory,
            patch("tools.sim.paths.ROOT", Path(directory)),
        ):
            run = new_run("field")
            (run / "field.jsonl").symlink_to(Path(directory) / "outside")
            for name in ("", "..", "/outside", "a/b", run.name):
                with (
                    self.subTest(name=name),
                    patch.object(
                        sys,
                        "argv",
                        ["exchange", "--check", name, "author", "first", "second", "observer"],
                    ),
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as stop,
                ):
                    main()
                self.assertEqual(stop.exception.code, 2)
