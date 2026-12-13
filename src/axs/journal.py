"""The journal's event hash (section 9) and the check of one link of its chain. Pure.

hash = SHA-256(canonical({"position", "at_ms", "type", "payload", "previous"})); the first
event's ``previous`` is 64 zeros.
"""

from __future__ import annotations

from dataclasses import dataclass

from axs.canonical import JsonObject, fingerprint

GENESIS_PREVIOUS = "0" * 64


@dataclass(frozen=True)
class Event:
    """One journal event as stored: position, time, type, payload and both hashes."""

    position: int
    at_ms: int
    type: str
    payload: JsonObject
    previous: str
    hash: str


def event_hash(
    position: int, at_ms: int, event_type: str, payload: JsonObject, previous: str
) -> str:
    """Return the hash of an event from its members and the previous event's hash."""
    return fingerprint(
        {
            "position": position,
            "at_ms": at_ms,
            "type": event_type,
            "payload": payload,
            "previous": previous,
        }
    )


def link_problem(event: Event, expected_position: int, expected_previous: str) -> str | None:
    """Return why ``event`` does not continue a chain at the expected place, or None.

    The expected position is one past the previous event's; the expected previous hash is the
    previous event's hash, or 64 zeros for the first event.
    """
    if event.position != expected_position:
        return f"The journal holds position {event.position} where {expected_position} belongs."
    if event.previous != expected_previous:
        return f"Event {event.position} does not name the hash of the event before it."
    computed = event_hash(event.position, event.at_ms, event.type, event.payload, event.previous)
    if event.hash != computed:
        return f"Event {event.position} does not carry the hash of its own content."
    return None


class Chain:
    """Checks events one at a time, in position order, as links of one unbroken chain."""

    def __init__(self) -> None:
        """Start before the first event."""
        self.position = 0
        self.head = GENESIS_PREVIOUS

    def extend(self, event: Event) -> str | None:
        """Accept ``event`` as the next link and return None, or return why it is not."""
        problem = link_problem(event, self.position + 1, self.head)
        if problem is None:
            self.position = event.position
            self.head = event.hash
        return problem
