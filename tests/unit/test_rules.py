"""The pure rules: every refusal, and the order of checks of section 6.1, table-driven."""

from __future__ import annotations

import dataclasses
import unittest
from collections.abc import Callable
from typing import Any

from axs import rules
from axs import vocabulary as v
from axs.outcome import Refusal
from axs.record import Ref
from axs.rules import (
    Admission,
    AdmissionFacts,
    Admit,
    Candidate,
    CauseFacts,
    Claim,
    Duplicate,
    EnrollmentFacts,
    ReceptionTarget,
)

ID = "0b1e2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
EXCHANGE = "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f"
OTHER_EXCHANGE = "9c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f"
ASK_ID = "2d3e4f5a-6b7c-4d8e-9f0a-1b2c3d4e5f6a"
OWN_ID = "3e4f5a6b-7c8d-4e9f-8a0b-2c3d4e5f6a7b"
FAR_ID = "4f5a6b7c-8d9e-4f0a-9b1c-3d4e5f6a7b8c"
DIGEST = "d" * 64

ASK = CauseFacts(ASK_ID, "bob-1", EXCHANGE, v.KIND_REQUEST, "bob", ("alice",))
OWN = CauseFacts(OWN_ID, "alice-1", EXCHANGE, "note", "alice", ("bob",))
FAR = CauseFacts(FAR_ID, "carol-1", OTHER_EXCHANGE, "note", "carol", ("bob",))


def candidate(**changes: object) -> Candidate:
    """Return a candidate without causes that every rule admits, with some members changed."""
    base = Candidate(
        id=ID,
        author="alice",
        recipients=("bob",),
        kind="note",
        body="hello",
        causes=(),
        refs=(),
        exchange=ID,
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


def facts(**changes: object) -> AdmissionFacts:
    """Return facts under which the base candidate is admitted, with some changed."""
    base = AdmissionFacts(
        caller="alice",
        existing=None,
        enrolled_recipients=frozenset({"alice", "bob", "carol"}),
        causes={"bob-1": ASK, ASK_ID: ASK, OWN_ID: OWN, "alice-1": OWN, "carol-1": FAR},
        artifact_sizes={DIGEST: 10},
        unreceived={"bob": 0, "carol": 0, "alice": 0},
    )
    return dataclasses.replace(base, **changes)  # type: ignore[arg-type]


class Capacity(unittest.TestCase):
    def test_expand_and_recheck(self) -> None:
        counts = {"carol": v.UNRECEIVED_MAX - 1, "bob": v.UNRECEIVED_MAX, "ann": 0}
        self.assertEqual(rules.expand_all(counts), (("ann", "carol"), ("bob",)))
        full = facts(unreceived=counts)
        self.assertEqual(code_of(rules.decide_admission(candidate(), full)), "capacity_exhausted")
        self.assertIsInstance(rules.decide_admission(candidate(recipients=("carol",)), full), Admit)
        self.assertEqual(
            code_of(rules.decide_admission(candidate(kind="result"), full)), "nothing_to_answer"
        )


def code_of(decision: object) -> str:
    """Return a decision's refusal code, or the decision's class name."""
    if isinstance(decision, Refusal):
        return decision.code
    return type(decision).__name__


class Admissions(unittest.TestCase):
    """Each check of submit alone."""

    def test_admits_and_resolves(self) -> None:
        given = candidate(
            kind=v.KIND_RESULT, causes=("bob-1",), refs=(Ref(DIGEST, 10),), exchange=None
        )
        decision = rules.decide_admission(given, facts())
        assert isinstance(decision, Admit)
        self.assertEqual(decision.record.causes, (ASK_ID,))
        self.assertEqual(decision.record.exchange, EXCHANGE)
        self.assertEqual(decision.record.refs, (Ref(DIGEST, 10),))
        self.assertEqual(decision.data, decision.record.canonical_bytes())
        self.assertEqual(decision.fingerprint, decision.record.fingerprint())

    def test_a_record_without_causes_opens_its_own_exchange(self) -> None:
        decision = rules.decide_admission(candidate(), facts())
        assert isinstance(decision, Admit)
        self.assertEqual(decision.record.exchange, ID)

    def test_form_record_needs_no_stored_fact(self) -> None:
        formed = rules.form_record(candidate(refs=(Ref("e" * 64, 0),)), "alice")
        assert not isinstance(formed, Refusal)
        self.assertEqual(formed.exchange, ID)
        self.assertEqual(
            code_of(rules.form_record(candidate(body="\t"), "alice")), v.INVALID_RECORD
        )
        self.assertEqual(code_of(rules.form_record(candidate(), "bob")), v.INVALID_RECORD)

    def test_single_refusals(self) -> None:
        table: list[tuple[str, Candidate, AdmissionFacts]] = [
            (v.INVALID_RECORD, candidate(body=" "), facts()),
            (v.INVALID_RECORD, candidate(author="bob", recipients=("carol",)), facts()),
            (v.INVALID_RECORD, candidate(causes=("bob-1", ASK_ID), exchange=None), facts()),
            (v.INVALID_RECORD, candidate(exchange=None), facts()),
            (v.INVALID_RECORD, candidate(exchange=EXCHANGE), facts()),
            (v.INVALID_RECORD, candidate(causes=("bob-1",), exchange="x"), facts()),
            (v.INVALID_RECORD, candidate(refs=(Ref("x", 0),)), facts()),
            (v.INVALID_RECORD, candidate(refs=(Ref(DIGEST, -1),)), facts()),
            (v.INVALID_RECORD, candidate(refs=(Ref(DIGEST, 10), Ref(DIGEST, 10))), facts()),
            (
                v.INVALID_RECORD,
                candidate(causes=tuple(f"x-{n}" for n in range(17)), exchange=None),
                facts(),
            ),
            (v.UNKNOWN_RECIPIENT, candidate(recipients=("bob", "ghost")), facts()),
            (v.SELF_ADDRESSED, candidate(recipients=("alice", "bob")), facts()),
            (v.UNKNOWN_CAUSE, candidate(causes=("bob-9",), exchange=None), facts()),
            (v.UNKNOWN_CAUSE, candidate(causes=(OWN_ID, "bob-9"), exchange=None), facts()),
            (v.EXCHANGE_MISMATCH, candidate(causes=("bob-1",), exchange=OTHER_EXCHANGE), facts()),
            (v.EXCHANGE_MISMATCH, candidate(causes=("bob-1", "carol-1"), exchange=None), facts()),
            (v.NOTHING_TO_ANSWER, candidate(kind=v.KIND_RESULT), facts()),
            (
                v.NOTHING_TO_ANSWER,
                candidate(kind=v.KIND_RESULT, causes=(OWN_ID,), exchange=None),
                facts(),
            ),
            (
                v.NOTHING_TO_CORRECT,
                candidate(kind=v.KIND_CORRECTION, causes=("bob-1",), exchange=None),
                facts(),
            ),
            (v.NOTHING_TO_RELEASE, candidate(kind=v.KIND_RELEASE), facts()),
            (v.UNKNOWN_ARTIFACT, candidate(refs=(Ref("e" * 64, 0),)), facts()),
            (v.UNKNOWN_ARTIFACT, candidate(refs=(Ref(DIGEST, 11),)), facts()),
            (
                v.CAPACITY_EXHAUSTED,
                candidate(recipients=("bob", "carol")),
                facts(unreceived={"bob": 0, "carol": 256}),
            ),
        ]
        for expected, given, known in table:
            with self.subTest(expected=expected, given=given):
                decision = rules.decide_admission(given, known)
                self.assertEqual(code_of(decision), expected)
                assert isinstance(decision, Refusal)
                self.assertTrue(decision.detail.endswith("."), decision.detail)

    def test_kind_rules_that_pass(self) -> None:
        answered = candidate(kind=v.KIND_RESULT, causes=(OWN_ID, ASK_ID), exchange=None)
        self.assertIsInstance(rules.decide_admission(answered, facts()), Admit)
        corrected = candidate(kind=v.KIND_CORRECTION, causes=("alice-1",), exchange=None)
        self.assertIsInstance(rules.decide_admission(corrected, facts()), Admit)
        not_addressed = dataclasses.replace(ASK, recipients=("carol",))
        result = candidate(kind=v.KIND_RESULT, causes=(ASK_ID,), exchange=None)
        refused = rules.decide_admission(result, facts(causes={ASK_ID: not_addressed}))
        self.assertEqual(code_of(refused), v.NOTHING_TO_ANSWER)

    def test_capacity_boundary(self) -> None:
        self.assertIsInstance(
            rules.decide_admission(candidate(), facts(unreceived={"bob": 255})), Admit
        )
        refused = rules.decide_admission(candidate(), facts(unreceived={"bob": 256}))
        self.assertEqual(code_of(refused), v.CAPACITY_EXHAUSTED)

    def test_existing_id(self) -> None:
        admitted = rules.decide_admission(candidate(), facts())
        assert isinstance(admitted, Admit)
        same = Admission(ID, "alice-4", admitted.fingerprint, 9, 1000)
        duplicate = rules.decide_admission(candidate(), facts(existing=same))
        assert isinstance(duplicate, Duplicate)
        self.assertEqual(duplicate.admission, same)
        other = dataclasses.replace(same, fingerprint="0" * 64)
        self.assertEqual(
            code_of(rules.decide_admission(candidate(), facts(existing=other))), v.ID_CONFLICT
        )
        unresolved = candidate(causes=("bob-9",), exchange=None)
        self.assertEqual(
            code_of(rules.decide_admission(unresolved, facts(existing=same))), v.ID_CONFLICT
        )

    def test_duplicate_through_labels(self) -> None:
        given = candidate(
            kind=v.KIND_RESULT, causes=("bob-1",), refs=(Ref(DIGEST, 10),), exchange=None
        )
        admitted = rules.decide_admission(given, facts())
        assert isinstance(admitted, Admit)
        same = Admission(ID, "alice-4", admitted.fingerprint, 9, 1000)
        again = rules.decide_admission(Candidate.from_record(admitted.record), facts(existing=same))
        self.assertIsInstance(again, Duplicate)
        self.assertIsInstance(rules.decide_admission(given, facts(existing=same)), Duplicate)


def _fault_body(candidate_changes: dict[str, Any], fact_changes: dict[str, Any]) -> None:
    candidate_changes["body"] = ""


def _fault_existing(candidate_changes: dict[str, Any], fact_changes: dict[str, Any]) -> None:
    fact_changes["existing"] = Admission(ID, "alice-1", "0" * 64, 5, 1)


def _fault_stranger(candidate_changes: dict[str, Any], fact_changes: dict[str, Any]) -> None:
    candidate_changes["recipients"] = (*candidate_changes["recipients"], "ghost")


def _fault_self(candidate_changes: dict[str, Any], fact_changes: dict[str, Any]) -> None:
    candidate_changes["recipients"] = ("alice", *candidate_changes["recipients"])


def _fault_unknown_cause(candidate_changes: dict[str, Any], fact_changes: dict[str, Any]) -> None:
    candidate_changes["causes"] = (*candidate_changes["causes"], "ghost-1")


def _fault_far_cause(candidate_changes: dict[str, Any], fact_changes: dict[str, Any]) -> None:
    candidate_changes["causes"] = (*candidate_changes["causes"], "carol-1")


def _fault_result(candidate_changes: dict[str, Any], fact_changes: dict[str, Any]) -> None:
    candidate_changes["kind"] = v.KIND_RESULT


def _fault_artifact(candidate_changes: dict[str, Any], fact_changes: dict[str, Any]) -> None:
    candidate_changes["refs"] = (Ref("e" * 64, 0),)


def _fault_capacity(candidate_changes: dict[str, Any], fact_changes: dict[str, Any]) -> None:
    fact_changes["unreceived"] = {"bob": 256, "alice": 0, "ghost": 0}


# Each fault breaks exactly one check; listed in the order of section 6.1.
FAULTS: list[tuple[str, Callable[[dict[str, Any], dict[str, Any]], None]]] = [
    (v.INVALID_RECORD, _fault_body),
    (v.ID_CONFLICT, _fault_existing),
    (v.UNKNOWN_RECIPIENT, _fault_stranger),
    (v.SELF_ADDRESSED, _fault_self),
    (v.UNKNOWN_CAUSE, _fault_unknown_cause),
    (v.EXCHANGE_MISMATCH, _fault_far_cause),
    (v.NOTHING_TO_ANSWER, _fault_result),
    (v.UNKNOWN_ARTIFACT, _fault_artifact),
    (v.CAPACITY_EXHAUSTED, _fault_capacity),
]


class Order(unittest.TestCase):
    """With several faults, the earliest check of section 6.1 decides."""

    def decide(self, faults: list[Callable[[dict[str, Any], dict[str, Any]], None]]) -> object:
        # The base cites alice's own note, so it opens no exchange and answers nothing.
        candidate_changes: dict[str, Any] = {
            "causes": (OWN_ID,),
            "exchange": None,
            "recipients": ("bob",),
        }
        fact_changes: dict[str, Any] = {}
        for fault in reversed(faults):
            fault(candidate_changes, fact_changes)
        candidate_changes["recipients"] = tuple(sorted(candidate_changes["recipients"]))
        return rules.decide_admission(candidate(**candidate_changes), facts(**fact_changes))

    def test_without_faults_the_base_is_admitted(self) -> None:
        self.assertIsInstance(self.decide([]), Admit)

    def test_each_fault_alone(self) -> None:
        for expected, fault in FAULTS:
            with self.subTest(expected=expected):
                self.assertEqual(code_of(self.decide([fault])), expected)

    def test_refusal_order(self) -> None:
        for start, (expected, _) in enumerate(FAULTS):
            with self.subTest(expected=expected):
                faults = [fault for _, fault in FAULTS[start:]]
                self.assertEqual(code_of(self.decide(faults)), expected)


class Reception(unittest.TestCase):
    """receive: all or none, in argument order, one item per record."""

    def test_refusals_and_order(self) -> None:
        unknown = ReceptionTarget("x-9", None, None, None)
        stranger = ReceptionTarget("b-1", "id1", "b-1", None)
        unseen = ReceptionTarget("b-2", "id2", "b-2", v.STATE_ADMITTED)
        seen = ReceptionTarget("b-3", "id3", "b-3", v.STATE_PRESENTED)
        held = ReceptionTarget("b-4", "id4", "b-4", v.STATE_RECEIVED)
        self.assertEqual(
            code_of(rules.decide_reception("me", [seen, unknown, stranger])), v.UNKNOWN_RECORD
        )
        self.assertEqual(
            code_of(rules.decide_reception("me", [seen, stranger, unknown])), v.NOT_A_RECIPIENT
        )
        self.assertEqual(code_of(rules.decide_reception("me", [unseen, seen])), v.NOT_PRESENTED)
        decided = rules.decide_reception("me", [held, seen, held])
        assert isinstance(decided, tuple)
        self.assertEqual(
            [(item.id, item.duplicate) for item in decided], [("id4", True), ("id3", False)]
        )


class States(unittest.TestCase):
    """The least advanced state, answers, and await's condition."""

    def test_overall_state_and_answer(self) -> None:
        self.assertEqual(
            rules.overall_state([v.STATE_RECEIVED, v.STATE_PRESENTED]), v.STATE_PRESENTED
        )
        self.assertEqual(
            rules.overall_state([v.STATE_RECEIVED, v.STATE_ADMITTED]), v.STATE_ADMITTED
        )
        self.assertEqual(rules.answer_state([v.ANSWER_ANSWERED, v.ANSWER_OPEN]), v.ANSWER_OPEN)
        self.assertEqual(
            rules.answer_state([v.ANSWER_ANSWERED, v.ANSWER_ANSWERED]), v.ANSWER_ANSWERED
        )

    def test_until_reached(self) -> None:
        states = [v.STATE_RECEIVED, v.STATE_PRESENTED]
        self.assertTrue(
            rules.until_reached(v.STATE_PRESENTED, states, [v.ANSWER_OPEN, v.ANSWER_OPEN])
        )
        self.assertFalse(
            rules.until_reached(v.STATE_RECEIVED, states, [v.ANSWER_OPEN, v.ANSWER_OPEN])
        )
        self.assertTrue(
            rules.until_reached(v.ANSWER_ANSWERED, states, [v.ANSWER_ANSWERED, v.ANSWER_ANSWERED])
        )
        self.assertFalse(
            rules.until_reached(v.ANSWER_ANSWERED, states, [v.ANSWER_ANSWERED, v.ANSWER_OPEN])
        )


class Arguments(unittest.TestCase):
    """Argument values are refused ``invalid_argument`` with the option named."""

    def test_count_bounds_ignore_leading_zeroes(self) -> None:
        prefix = "0" * 5000
        self.assertEqual(rules.parse_count(prefix, "--since", 0, 10), 0)
        self.assertEqual(rules.parse_count(prefix + "1", "--limit", 1, 64), 1)
        for text in (prefix + "65", prefix + "+1", prefix + "\u0661", "1" * 5000):
            self.assertEqual(code_of(rules.parse_count(text, "--limit", 1, 64)), v.INVALID_ARGUMENT)

    def test_parse_count(self) -> None:
        self.assertEqual(rules.parse_count("1", "--limit", 1, 64), 1)
        self.assertEqual(rules.parse_count("64", "--limit", 1, 64), 64)
        for text in ("0", "65", "-1", "+3", " 3", "3.0", "", "x", "1" * 30):
            with self.subTest(text=text):
                refusal = rules.parse_count(text, "--limit", 1, 64)
                self.assertEqual(code_of(refusal), v.INVALID_ARGUMENT)
                assert isinstance(refusal, Refusal)
                self.assertIn("--limit", refusal.detail)

    def test_record_references(self) -> None:
        self.assertEqual(rules.record_id_of(ID), ID)
        self.assertIsNone(rules.record_id_of(ID.upper()))
        self.assertIsNone(rules.record_id_of("alice-1"))
        self.assertIsNone(rules.record_id_of(ID + "0"))

    def test_signal_command(self) -> None:
        self.assertEqual(rules.parse_signal_command('["a", "b c"]'), ("a", "b c"))
        self.assertEqual(rules.parse_signal_command('["x"' + ', "x"' * 15 + "]"), ("x",) * 16)
        for text in (
            "[]",
            str(["x"] * 17).replace("'", '"'),
            '["a", 1]',
            '"a"',
            "[",
            '["a\\u0000"]',
            '["\\ud800"]',
        ):
            with self.subTest(text=text):
                self.assertEqual(code_of(rules.parse_signal_command(text)), v.INVALID_ARGUMENT)


class Enrollment(unittest.TestCase):
    """not_enrolled unless commons id, name and key match."""

    def test_check_enrollment(self) -> None:
        key = "k" * 64
        stored = EnrollmentFacts("commons-1", rules.key_digest(key))
        self.assertIsNone(rules.check_enrollment(Claim("commons-1", "alice", key), stored))
        for claim, known in (
            (Claim("commons-2", "alice", key), stored),
            (Claim("commons-1", "alice", "x" * 64), stored),
            (Claim("commons-1", "alice", key), EnrollmentFacts("commons-1", None)),
            (None, stored),
        ):
            with self.subTest(claim=claim):
                self.assertEqual(code_of(rules.check_enrollment(claim, known)), v.NOT_ENROLLED)

    def test_enroll_and_participant(self) -> None:
        self.assertIsNone(rules.decide_enroll("bob", taken=False))
        self.assertEqual(code_of(rules.decide_enroll("bob", taken=True)), v.NAME_TAKEN)
        self.assertEqual(code_of(rules.decide_enroll("Bob", taken=False)), v.INVALID_ARGUMENT)
        self.assertEqual(
            code_of(rules.check_participant("bob", enrolled=False)), v.UNKNOWN_PARTICIPANT
        )


class Signals(unittest.TestCase):
    """Signals: enrolled, with a command, at most once a minute; outcomes by status."""

    def test_decide_signal(self) -> None:
        ready = rules.SignalFacts(enrolled=True, has_command=True, last_intended_at_ms=1_000)
        self.assertEqual(
            code_of(rules.decide_signal("x", dataclasses.replace(ready, enrolled=False), 0)),
            v.UNKNOWN_PARTICIPANT,
        )
        self.assertEqual(
            code_of(rules.decide_signal("x", dataclasses.replace(ready, has_command=False), 0)),
            v.SIGNAL_UNSUPPORTED,
        )
        self.assertEqual(code_of(rules.decide_signal("x", ready, 60_999)), v.SIGNAL_TOO_SOON)
        self.assertEqual(code_of(rules.decide_signal("x", ready, 500)), v.SIGNAL_TOO_SOON)
        self.assertIsNone(rules.decide_signal("x", ready, 61_000))
        self.assertIsNone(
            rules.decide_signal("x", dataclasses.replace(ready, last_intended_at_ms=None), 0)
        )

    def test_text_and_outcomes(self) -> None:
        self.assertEqual(rules.signal_text("0123456789abcdef"), "AXS: worklist 0123456789abcdef")
        self.assertEqual(rules.signal_outcome(0), v.OUTCOME_QUEUED)
        self.assertEqual(rules.signal_outcome(3), v.OUTCOME_FAILED)
        self.assertEqual(rules.signal_outcome(-9), v.OUTCOME_FAILED)
        self.assertEqual(rules.signal_outcome(None), v.OUTCOME_UNKNOWN)

    def test_artifact_size(self) -> None:
        self.assertIsNone(rules.check_artifact_size("f", v.ARTIFACT_BYTES))
        self.assertEqual(
            code_of(rules.check_artifact_size("f", v.ARTIFACT_BYTES + 1)), v.ARTIFACT_TOO_LARGE
        )


if __name__ == "__main__":
    unittest.main()
