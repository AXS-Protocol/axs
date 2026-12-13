from __future__ import annotations

import hashlib
import json
import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.sim.controls import verify_source, verify_summary
from tools.sim.paths import ROOT
from tools.sim.replay import load, validate
from tools.sim.runner import (
    History,
    exit_matches,
    expects_stable_head,
    failures_for,
    package_hashes,
    strict_object,
    worklist_ids,
)
from tools.sim.schedule import Generator, Operation, generate


def row(**changes):
    step = {
        "observation": "completed",
        "exit_status": 0,
        "reply": {"ok": True},
        "command": ["read", "peer-0-1"],
        "batch": None,
        "journal_before": {"position": 1, "hash": "a"},
        "journal_after": {"position": 1, "hash": "a"},
    }
    if changes.get("exit_status") == 2:
        step["reply"] = {"ok": False, "refusal": {"code": "not_presented", "detail": "test"}}
    return step | changes


class HistoryChecks(unittest.TestCase):
    def test_presentation_evidence_is_specific_to_recipient_and_record(self):
        first = {"record": {"id": "first"}}
        second = {"record": {"id": "second"}}
        earlier = row(command=["worklist"], participant="a", reply={"ok": True, "items": [first]})
        seen = worklist_ids(earlier)
        self.assertEqual(seen, {("a", "first")})
        self.assertFalse(worklist_ids({**earlier, "participant": "b"}) <= seen)
        mixed = {**earlier, "reply": {"ok": True, "items": [first, second]}}
        self.assertFalse(worklist_ids(mixed) <= seen)
        for defect in (
            {"observation": "timeout"},
            {"exit_status": 2},
            {"reply": {"ok": False, "items": [first]}},
            {"reply": {"ok": True, "items": [first, None]}},
        ):
            self.assertFalse(worklist_ids({**earlier, **defect}))
        grouped = {**earlier, "batch": 1, "journal_after": None}
        self.assertEqual(failures_for(grouped, repeated_worklist=True), [])

    def test_refusal_mutation_is_a_named_failure(self):
        found = failures_for(row(exit_status=2, journal_after={"position": 2, "hash": "b"}))
        self.assertEqual(found, ["G8_refusal_changed_journal"])

    def test_read_mutation_and_missing_head_are_rejected(self):
        self.assertEqual(
            failures_for(row(journal_after={"position": 2, "hash": "b"})),
            ["G9_read_changed_journal"],
        )
        self.assertEqual(failures_for(row(journal_after=None)), ["journal_observation_missing"])

    def test_group_boundary_is_not_per_command_proof(self):
        self.assertEqual(
            failures_for(row(batch=1, exit_status=2, journal_after={"position": 2, "hash": "b"})),
            [],
        )

    def test_explicit_no_change_replies_require_a_stable_serial_head(self):
        duplicate = {"duplicate": True}
        for args, reply in (
            (["worklist"], {"items": []}),
            (["receive"], {"received": [duplicate, duplicate]}),
            (["artifact", "put"], duplicate),
            (["submit"], duplicate),
            (["resubmit"], duplicate),
        ):
            with self.subTest(command=args):
                step = row(command=args, reply={"ok": True, **reply})
                changed = {**step, "journal_after": {"position": 2, "hash": "b"}}
                self.assertEqual(failures_for(step), [])
                self.assertEqual(failures_for(changed), ["G9_read_changed_journal"])
                self.assertEqual(failures_for({**changed, "batch": 1}), [])
                self.assertEqual(
                    failures_for({**step, "journal_before": None}), ["journal_observation_missing"]
                )

    def test_mixed_or_uncertain_replies_are_not_proof_of_a_noop(self):
        for args, reply in (
            (["receive"], {"received": [{"duplicate": True}, {"duplicate": False}]}),
            (["receive"], {"received": []}),
            (["receive"], {"received": [None]}),
            (["artifact", "put"], {"duplicate": 1}),
            (["submit"], {"duplicate": False}),
            (["worklist"], {"items": [{"label": "a-1"}]}),
        ):
            with self.subTest(command=args, reply=reply):
                step = row(command=args, reply={"ok": True, **reply}, journal_after=None)
                self.assertEqual(failures_for(step), [])

    def test_unexpected_exit_and_missing_object_fail(self):
        self.assertEqual(failures_for(row(exit_status=137, reply=None)), ["G13_framing_or_exit"])
        self.assertEqual(failures_for(row(observation="timeout")), ["observation_incomplete"])
        self.assertEqual(failures_for(row(observation="injected_crash", exit_status=137)), [])

    def test_exit_and_reply_must_agree(self):
        for command, status, reply in (
            ("submit", 0, {"ok": True}),
            ("watch", 1, {"ok": True, "new": 0}),
            ("await", 1, {"ok": True, "satisfied": False}),
            ("submit", 2, row(exit_status=2)["reply"]),
            (
                "resubmit",
                3,
                {
                    "ok": False,
                    "failure": {"code": "draft_error", "committed": "no", "detail": "unreadable"},
                },
            ),
            (
                "drafts",
                3,
                {
                    "ok": False,
                    "failure": {"code": "draft_error", "committed": "no", "detail": "unreadable"},
                },
            ),
            (
                "signal",
                4,
                {
                    "ok": False,
                    "failure": {
                        "code": "storage_busy",
                        "committed": "unknown",
                        "detail": "locked",
                        "next": "axs status",
                    },
                },
            ),
            ("submit", 64, {"ok": False, "usage": "missing body"}),
        ):
            for actual in (0, 1, 2, 3, 4, 64):
                with self.subTest(command=command, status=status, actual=actual):
                    step = row(command=[command], exit_status=actual, reply=reply)
                    self.assertEqual(
                        failures_for(step), [] if status == actual else ["G13_framing_or_exit"]
                    )

    def test_wait_endings_require_typed_results(self):
        for command, key, success, pending, invalid in (
            ("watch", "new", 2, 0, [True, False, -1, 0.5, "0", None]),
            ("await", "satisfied", True, False, [0, 1, "false", None]),
        ):
            for status in (0, 1):
                with self.subTest(command=command, status=status):
                    self.assertFalse(exit_matches(command, status, {"ok": True}))
                    for value in invalid:
                        self.assertFalse(exit_matches(command, status, {"ok": True, key: value}))
                    for expected, value in enumerate((success, pending)):
                        reply = {"ok": True, key: value}
                        self.assertIs(exit_matches(command, status, reply), status == expected)

    def test_section_10_commit_outcome_and_recovery(self):
        spec = json.loads((ROOT / "spec" / "vocabulary.json").read_text(encoding="utf-8"))
        for code in spec["failures"]:
            command = "audit" if code == "audit_failed" else "submit"
            failure = {"code": code, "detail": "text", "committed": "no"}
            reply = {"ok": False, "failure": failure}
            self.assertTrue(exit_matches(command, 3, reply))
            self.assertFalse(exit_matches(command, 4, reply))
            failure.update(committed="unknown", next="check")
            for name in ("submit", "signal", "audit"):
                with self.subTest(command=name, code=code):
                    self.assertFalse(exit_matches(name, 3, reply))
                    self.assertIs(
                        exit_matches(name, 4, reply),
                        code in {"file_error", "storage_error", "storage_busy"},
                    )
            del failure["next"]
            self.assertFalse(exit_matches(command, 4, reply))
        for code in spec["refusals"]:
            reply = {"ok": False, "refusal": {"code": code, "detail": "text"}}
            self.assertTrue(exit_matches("submit", 2, reply))

    def test_section_10_next_at_exit_three_requires_a_possible_kept_draft(self):
        for command, code, allowed in (
            ("status", "storage_busy", False),
            ("signal", "storage_busy", False),
            ("drafts", "draft_error", False),
            ("submit", "draft_error", False),
            ("resubmit", "draft_error", False),
            ("submit", "storage_busy", True),
            ("resubmit", "storage_error", True),
        ):
            with self.subTest(command=command, code=code):
                failure = {"detail": "text", "code": code, "committed": "no"}
                reply = {"ok": False, "failure": failure}
                self.assertTrue(exit_matches(command, 3, reply))
                failure["next"] = "axs resubmit ID"
                self.assertIs(exit_matches(command, 3, reply), allowed)
                failure["next"] = None
                self.assertFalse(exit_matches(command, 3, reply))

    def test_kept_and_unreadable_drafts_have_different_recovery_commands(self):
        rid = "95e07c15-0855-4b11-8a22-5c4daebfe195"
        failure = {"code": "draft_error", "committed": "no", "detail": "draft"}
        for command, hint in [
            ("submit", f"axs resubmit {rid}"),
            ("resubmit", f"axs discard {rid}"),
            ("drafts", f"axs discard {rid}"),
            ("discard", "axs drafts"),
        ]:
            with self.subTest(command=command):
                reply = {"ok": False, "failure": failure | {"next": hint}}
                self.assertTrue(exit_matches(command, 3, reply))
                self.assertFalse(exit_matches("status", 3, reply))
                self.assertFalse(
                    exit_matches(command, 3, {"ok": False, "failure": failure | {"next": "retry"}})
                )
        self.assertTrue(
            expects_stable_head(
                {"command": ["discard", rid], "exit_status": 0, "reply": {"ok": True}}
            )
        )

    def test_section_10_malformed_members_are_refused(self):
        failure = {
            "code": "storage_error",
            "detail": "text",
            "committed": "unknown",
            "next": "check",
        }
        for member, status, valid in (
            ("refusal", 2, {"code": "invalid_record", "detail": "text"}),
            ("failure", 4, failure),
        ):
            for key in valid:
                for invalid in (None, 0, [], {}, False):
                    with self.subTest(member=member, key=key, invalid=invalid):
                        reply = {"ok": False, member: valid | {key: invalid}}
                        self.assertFalse(exit_matches("submit", status, reply))
                reply = {"ok": False, member: {k: v for k, v in valid.items() if k != key}}
                self.assertFalse(exit_matches("submit", status, reply))
        for command in ("resubmit", "drafts"):
            detail = {"code": "draft_error", "committed": "no", "detail": "unreadable"}
            self.assertTrue(exit_matches(command, 3, {"ok": False, "failure": detail}))
            self.assertFalse(
                exit_matches(command, 3, {"ok": False, "failure": detail | {"next": "retry"}})
            )
        self.assertFalse(exit_matches("submit", 64, {"ok": False, "usage": {}}))

    def test_json_has_one_object_no_duplicate_members_or_constants(self):
        for text in (
            "{} {}\n",
            '{"a":1,"a":2}\n',
            "[]\n",
            '{"a":NaN}\n',
            "{}",
            "{}\n\n",
            "{} \n",
            " {}\n",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                strict_object(text)
        self.assertEqual(strict_object('{"ok":true}\n'), {"ok": True})

    def test_replay_refuses_external_paths_and_signal_programs(self):
        names = ["peer-0", "peer-1", "peer-2"]
        invalid = [
            Operation(None, ["init", "--commons", "/outside"]),
            Operation("peer-0", ["status", "--enrollment=/outside"]),
            Operation("../outside", ["worklist"]),
            Operation(None, ["set-signal", "--signal-command", '["sh"]']),
            Operation("peer-0", ["submit", "--body", "missing id"]),
            Operation("peer-0", ["worklist"], "unrecognized"),
        ]
        for op in invalid:
            with self.subTest(op=op), self.assertRaises(ValueError):
                validate(op, names)
        for op in generate(1, 3, 80):
            validate(op, names)

    def test_replay_rejects_malformed_or_unbounded_groups_before_launch(self):
        header = {
            "format": "axs-history-1",
            "seed": 1,
            "participants": ["peer-0", "peer-1", "peer-2"],
        }
        step = {"type": "step", **Operation("peer-0", ["worklist"]).document()}
        variants = [
            [None],
            [{**step, "index": 0, "fault": "bad"}],
            [{**step, "index": 0, "batch": "bad"}],
            [{**step, "index": 0, "batch": 1}],
            [{**step, "index": i, "batch": batch} for i, batch in enumerate((1, None))],
            [{**step, "index": i, "batch": 1} for i in range(17)],
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "history.jsonl"
            for rows in variants:
                path.write_text(
                    "\n".join(json.dumps(row) for row in [header, *rows]), encoding="utf-8"
                )
                with self.subTest(rows=rows), self.assertRaises(ValueError):
                    load(path)
            split = [{**step, "index": i, "batch": b} for i, b in enumerate((1, 1, None, 1, 1))]
            path.write_text("\n".join(json.dumps(r) for r in [header, *split]), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "contiguous"):
                load(path)

    def test_control_checks_inventory_without_following_manifest_paths(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            content = b"value = 1\n"
            (root / "src" / "one.py").write_bytes(content)
            manifest = {"src/one.py": hashlib.sha256(content).hexdigest()}
            verify_source(manifest, root)
            for changed in ({}, {**manifest, "src/../outside.py": "unknown"}):
                with self.subTest(manifest=changed), self.assertRaises(ValueError):
                    verify_source(changed, root)
            (root / "src" / "one.py").write_bytes(b"value = 2\n")
            with self.assertRaises(ValueError):
                verify_source(manifest, root)

    def test_runtime_resources_are_part_of_package_identity(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            resource = root / "src" / "vocabulary.json"
            resource.write_text('{"body_bytes":8192}', encoding="utf-8")
            before = package_hashes(root)
            self.assertIn("src/vocabulary.json", before)
            resource.write_text('{"body_bytes":8193}', encoding="utf-8")
            self.assertNotEqual(before, package_hashes(root))
            with self.assertRaises(ValueError):
                verify_source(before, root)

    def test_control_requires_a_complete_uncensored_summary(self):
        header = {
            "type": "header",
            "format": "axs-history-1",
            "seed": 1,
            "limits": {"max_commands": 1},
        }
        step = {"type": "step"}
        footer = {
            "type": "footer",
            "result": "pass",
            "censored": False,
            "failures": [],
            "completed_commands": 1,
            "audit": {"exit_status": 0, "observation": "completed", "reply": {"audit": "pass"}},
        }
        verify_summary([header, step, footer])
        for rows in (
            [header, step],
            [header, step, {**footer, "type": "other"}],
            [header, step, {**footer, "censored": True}],
            [{**header, "limits": "invalid"}, step, footer],
            [header, step, {**footer, "audit": "pass"}],
            [header, step, {**footer, "audit": {**footer["audit"], "reply": "pass"}}],
            [header, step, {**footer, "completed_commands": 2}],
            [header, {**footer, "completed_commands": 0}],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                verify_summary(rows)

    def test_signal_evidence_tracks_targets_and_preserves_mismatches(self):
        history = History(Path(), Path(), 0)
        for target in ("peer-1", "peer-2"):
            registration = row(
                command=["set-signal", target, "--commons", "${COMMONS}"],
                reply={"participant": target, "signals": True},
            )
            self.assertIsNone(history.signal_evidence(registration, []))
        history.signal_evidence(row(command=["set-signal"], exit_status=2), [])
        history.signal_evidence(
            row(
                command=["enroll", "peer-0", "--signal-command", "${SIGNAL_COMMAND}"],
                reply={"participant": "peer-0"},
            ),
            [],
        )
        self.assertIn("peer-0", history.signal_targets)
        lines = ["AXS: worklist first", "AXS: worklist second"]
        for target, nonce in (("peer-1", "first"), ("peer-2", "second")):
            sent = row(command=["signal", target], reply={"signal": {"to": target, "nonce": nonce}})
            self.assertEqual(history.signal_evidence(sent, lines), lines)
            refused = row(command=["signal", target], reply=None, exit_status=2)
            self.assertEqual(history.signal_evidence(refused, []), [])
        self.assertIsNone(history.signal_evidence(row(command=["signal"]), []))
        history.signal_evidence(
            row(command=["set-signal"], reply={"participant": "peer-1", "signals": False}), []
        )
        self.assertNotIn("peer-1", history.signal_targets)

    def test_opening_receipt_follows_receive_without_displacing_setup(self):
        for width in range(3, 17):
            with self.subTest(width=width):
                setup = Generator(1, width)
                setup.setup()
                count = len(setup.operations)
                self.assertEqual(generate(1, width, count), setup.operations)
                ops = generate(1, width, count + 1)
                self.assertEqual(ops[:count], setup.operations)
                first = next(op for op in ops if op.command[0] == "submit")
                rid = first.command[first.command.index("--id") + 1]
                self.assertIn(Operation("peer-1", ["receive", rid]), ops[:count])
                self.assertEqual(ops[count:], [Operation(first.participant, ["receipt", rid])])

    def test_schedule_replays_and_contains_real_concurrency_and_faults(self):
        one = generate(7, 3, 100)
        self.assertEqual([asdict(op) for op in one], [asdict(op) for op in generate(7, 3, 100)])
        self.assertNotEqual(one, generate(8, 3, 100))
        self.assertEqual(len(one), 100)
        self.assertEqual(
            {op.fault for op in one if op.fault}, {"die_before_commit", "die_after_commit"}
        )
        self.assertEqual(sum(op.batch == 1 for op in one), 2)
        for op in one:
            if op.command[0] == "submit":
                self.assertIn("--id", op.command)
        self.assertEqual(len(generate(7, 16, 100)), 100)


if __name__ == "__main__":
    unittest.main()
