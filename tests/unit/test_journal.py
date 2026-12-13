"""The journal's event hash (section 9) and the check of its chain."""

from __future__ import annotations

import dataclasses
import hashlib
import unittest

from axs.journal import GENESIS_PREVIOUS, Chain, Event, event_hash


def chain_of(count: int) -> list[Event]:
    """Return ``count`` correctly linked events."""
    events: list[Event] = []
    previous = GENESIS_PREVIOUS
    for position in range(1, count + 1):
        payload = {"n": position, "flag": position % 2 == 0}
        digest = event_hash(position, 1000 + position, "record.received", payload, previous)
        events.append(
            Event(position, 1000 + position, "record.received", payload, previous, digest)
        )
        previous = digest
    return events


class EventHash(unittest.TestCase):
    """hash = SHA-256(canonical({position, at_ms, type, payload, previous}))."""

    def test_formula(self) -> None:
        expected_bytes = (
            b'{"at_ms":7,"payload":{"by":"bob","records":["x"]},"position":1,'
            b'"previous":"' + b"0" * 64 + b'","type":"record.received"}'
        )
        digest = event_hash(
            1, 7, "record.received", {"records": ["x"], "by": "bob"}, GENESIS_PREVIOUS
        )
        self.assertEqual(digest, hashlib.sha256(expected_bytes).hexdigest())

    def test_genesis_previous_is_64_zeros(self) -> None:
        self.assertEqual(GENESIS_PREVIOUS, "0" * 64)


class ChainCheck(unittest.TestCase):
    """A chain accepts linked events and names the first broken link."""

    def test_accepts_a_valid_chain(self) -> None:
        chain = Chain()
        for event in chain_of(5):
            self.assertIsNone(chain.extend(event))
        self.assertEqual(chain.position, 5)

    def damaged_at(self, events: list[Event]) -> int | None:
        chain = Chain()
        for event in events:
            if chain.extend(event) is not None:
                return chain.position + 1
        return None

    def test_names_the_first_broken_link(self) -> None:
        events = chain_of(5)
        missing = events[:2] + events[3:]
        self.assertEqual(self.damaged_at(missing), 3)
        changed = list(events)
        changed[2] = dataclasses.replace(events[2], payload={"n": 99, "flag": False})
        self.assertEqual(self.damaged_at(changed), 3)
        rehashed = list(changed)
        rehashed[2] = dataclasses.replace(
            changed[2],
            hash=event_hash(
                3, changed[2].at_ms, changed[2].type, changed[2].payload, changed[2].previous
            ),
        )
        self.assertEqual(self.damaged_at(rehashed), 4)
        swapped = [events[0], events[2], events[1], events[3]]
        self.assertEqual(self.damaged_at(swapped), 2)
        timed = list(events)
        timed[0] = dataclasses.replace(events[0], at_ms=1)
        self.assertEqual(self.damaged_at(timed), 1)


if __name__ == "__main__":
    unittest.main()
