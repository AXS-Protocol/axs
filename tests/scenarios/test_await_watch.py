"""await and watch (section 6.1): at once, while waiting, at the deadline, limits."""

from __future__ import annotations

import time

from .harness import WAIT_MAX, Later, ScenarioCase

WAIT = 120
EARLY_RETURN_LIMIT = 60
ZERO_WAIT_LIMIT = 25
NUDGE = 1.5


class Await(ScenarioCase):
    def await_(self, c, record, until, seconds, name="a"):
        return c.sym(name, "await", record, "--until", until, "--seconds", seconds)

    def test_satisfied_at_once(self):
        """Section 6.1 await: a record already in the state for every recipient returns at once."""
        c = self.commons("a", "b", "c")
        request = self.admit(c, "a", ["b", "c"], "request")
        for name in ("b", "c"):
            self.take(c, name, request["id"])
            self.admit(c, name, "a", "result", causes=[request["id"]])
        for until in ("presented", "received", "answered"):
            with self.subTest(until=until):
                reply = self.unchanged(
                    c, lambda until=until: self.await_(c, request["id"], until, WAIT)
                )
                obj = self.check_await(self.ok(reply), True)
                self.assertLess(reply.seconds, EARLY_RETURN_LIMIT)
                self.assertEqual(obj["receipt"]["record"]["id"], request["id"])

    def test_deadline_is_exit_status_1_with_the_receipt(self):
        """Sections 6.1, 10: at the deadline: ok, satisfied false, the receipt, exit status 1."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        reply = self.unchanged(c, lambda: self.await_(c, record["id"], "presented", 1))
        obj = self.check_await(self.not_yet(reply), False)
        self.assertGreaterEqual(reply.seconds, 0.9)
        self.assertEqual(obj["receipt"]["state"], "admitted")
        self.assertEqual(
            c.receipt("a", record["id"])["state"], "admitted", "a deadline changes nothing"
        )

    def test_every_recipient_must_reach_the_state(self):
        """Section 6.1 await: "for every recipient"; one of two is not enough."""
        c = self.commons("a", "b", "c")
        record = self.admit(c, "a", ["b", "c"])
        self.take(c, "b", record["id"])
        obj = self.check_await(self.not_yet(self.await_(c, record["id"], "received", 1)), False)
        self.assertEqual(
            {n: e["state"] for n, e in obj["receipt"]["recipients"].items()},
            {"b": "received", "c": "admitted"},
        )
        self.not_yet(self.await_(c, record["id"], "presented", 1))

    def test_answered_needs_every_recipients_result(self):
        """Section 6.1 await --until answered: every recipient has answered."""
        c = self.commons("a", "b", "c")
        question = self.admit(c, "a", ["b", "c"], "question")
        self.admit(c, "b", "a", "result", causes=[question["id"]])
        self.not_yet(self.await_(c, question["id"], "answered", 1))

    def test_satisfied_while_waiting_by_another_process(self):
        """Section 6.1 await: another process's worklist read, reception or result ends the wait."""
        c = self.commons("a", "b")
        request = self.admit(c, "a", "b", "request")
        steps = (
            ("presented", lambda: c.worklist("b")),
            ("received", lambda: c.receive("b", request["id"])),
            ("answered", lambda: self.admit(c, "b", "a", "result", causes=[request["id"]])),
        )
        for until, action in steps:
            with self.subTest(until=until):
                waiting = Later(0, lambda until=until: self.await_(c, request["id"], until, WAIT))
                time.sleep(NUDGE)
                action()
                reply = waiting.result()
                obj = self.check_await(self.ok(reply), True)
                self.assertLess(
                    reply.seconds, EARLY_RETURN_LIMIT, "the wait ended when the state was reached"
                )
                if until != "answered":
                    self.assertEqual(obj["receipt"]["recipients"]["b"]["state"], until)

    def test_seconds_at_the_limit_is_accepted(self):
        """Section 12: await waits at most 600 seconds; 600 is allowed."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        self.present(c, "b")
        self.check_await(self.ok(self.await_(c, record["id"], "presented", WAIT_MAX)), True)

    def test_seconds_beyond_the_limit_is_refused_invalid_argument(self):
        """Section 12: more than 600 seconds is not accepted."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        self.refuse(
            c,
            "invalid_argument",
            "a",
            "await",
            record["id"],
            "--until",
            "presented",
            "--seconds",
            WAIT_MAX + 1,
        )

    def test_zero_seconds_looks_once(self):
        """Section 6.1 await: --seconds 0 looks once and answers at once, either way."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        reply = self.unchanged(c, lambda: self.await_(c, record["id"], "presented", 0))
        self.check_await(self.not_yet(reply), False)
        self.assertLess(reply.seconds, ZERO_WAIT_LIMIT)
        self.present(c, "b")
        self.check_await(self.ok(self.await_(c, record["id"], "presented", 0)), True)

    def test_until_answered_on_a_record_that_asks_nothing_is_refused_invalid_argument(self):
        """Section 6.1 await: --until answered needs a request or a question."""
        c = self.commons("a", "b")
        for kind in ("note", "finding"):
            record = self.admit(c, "a", "b", kind)
            with self.subTest(kind=kind):
                self.refuse(
                    c,
                    "invalid_argument",
                    "a",
                    "await",
                    record["id"],
                    "--until",
                    "answered",
                    "--seconds",
                    1,
                )

    def test_unknown_record_is_refused_unknown_record(self):
        """Section 6.1: await of a record that does not exist is refused at once."""
        c = self.commons("a", "b")
        reply = self.refuse(
            c, "unknown_record", "a", "await", "a-1", "--until", "received", "--seconds", WAIT
        )
        self.assertLess(reply.seconds, EARLY_RETURN_LIMIT)


class Watch(ScenarioCase):
    def watch(self, c, name, seconds):
        return c.sym(name, "watch", "--seconds", seconds)

    def test_returns_at_once_when_an_unpresented_record_waits(self):
        """Appendix A: watch returns at once when the worklist holds a record not yet presented."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        self.admit(c, "a", "b")
        reply = self.unchanged(c, lambda: self.watch(c, "b", WAIT))
        obj = self.check_watch(self.ok(reply))
        self.assertEqual((obj["new"], obj["worklist"]), (2, 2))
        self.assertLess(reply.seconds, EARLY_RETURN_LIMIT)

    def test_watch_presents_nothing(self):
        """Section 6.1: watch writes nothing, so it does not present."""
        c = self.commons("a", "b")
        record = self.admit(c, "a", "b")
        self.ok(self.watch(c, "b", 1))
        self.assertEqual(c.receipt("a", record["id"])["state"], "admitted")
        self.refuse(c, "not_presented", "b", "receive", record["id"])

    def test_deadline_is_exit_status_1_with_new_0(self):
        """Sections 6.1, 10: presented records are not new; the deadline gives new 0, exit 1."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        self.present(c, "b")
        reply = self.unchanged(c, lambda: self.watch(c, "b", 1))
        obj = self.check_watch(self.not_yet(reply))
        self.assertEqual((obj["new"], obj["worklist"]), (0, 1))
        self.assertGreaterEqual(reply.seconds, 0.9)

    def test_satisfied_while_waiting_by_another_process(self):
        """Section 6.1 watch: a record admitted during the wait ends it."""
        c = self.commons("a", "b")
        waiting = Later(0, lambda: self.watch(c, "b", WAIT))
        time.sleep(NUDGE)
        self.admit(c, "a", "b")
        reply = waiting.result()
        obj = self.check_watch(self.ok(reply))
        self.assertEqual((obj["new"], obj["worklist"]), (1, 1))
        self.assertLess(reply.seconds, EARLY_RETURN_LIMIT)

    def test_record_for_another_participant_does_not_end_the_wait(self):
        """G1, section 6.1 watch: only records for the caller count."""
        c = self.commons("a", "b", "c")
        waiting = Later(0, lambda: self.watch(c, "c", 3))
        time.sleep(NUDGE / 2)
        self.admit(c, "a", "b")
        obj = self.check_watch(self.not_yet(waiting.result()))
        self.assertEqual((obj["new"], obj["worklist"]), (0, 0))

    def test_zero_seconds_looks_once(self):
        """Section 6.1: watch --seconds 0 looks once and answers at once, either way."""
        c = self.commons("a", "b")
        reply = self.unchanged(c, lambda: self.watch(c, "b", 0))
        self.assertEqual(self.check_watch(self.not_yet(reply))["new"], 0)
        self.assertLess(reply.seconds, ZERO_WAIT_LIMIT)
        self.admit(c, "a", "b")
        self.assertEqual(self.check_watch(self.ok(self.watch(c, "b", 0)))["new"], 1)

    def test_seconds_at_the_limit_is_accepted_and_beyond_is_refused(self):
        """Section 12: watch waits at most 600 seconds."""
        c = self.commons("a", "b")
        self.admit(c, "a", "b")
        self.check_watch(self.ok(self.watch(c, "b", WAIT_MAX)))
        self.refuse(c, "invalid_argument", "b", "watch", "--seconds", WAIT_MAX + 1)
