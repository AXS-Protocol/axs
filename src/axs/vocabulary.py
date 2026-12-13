"""The closed sets of AXS 1, read from the vocabulary file shipped beside this module.

Every kind, state, limit, code, event type and exit status the package uses is defined here,
and each constant is checked against the file when the module loads.
"""

from __future__ import annotations

import json
import re
from importlib import resources
from typing import Final

PROTOCOL: Final = 1


def _load() -> dict[str, object]:
    """Return the vocabulary file as a dictionary."""
    text = resources.files("axs").joinpath("vocabulary.json").read_text(encoding="utf-8")
    loaded: object = json.loads(text)
    if not isinstance(loaded, dict) or loaded.get("axs") != PROTOCOL:
        raise RuntimeError("vocabulary.json is not the AXS 1 vocabulary")
    return loaded


def _names(value: object) -> tuple[str, ...]:
    """Return the names of a closed set written as an object or as a list."""
    if not isinstance(value, dict | list):
        raise RuntimeError("vocabulary.json holds a closed set of the wrong shape")
    return tuple(str(name) for name in value)


def _limits(value: object) -> dict[str, object]:
    """Return the limits object."""
    if not isinstance(value, dict):
        raise RuntimeError("vocabulary.json holds limits of the wrong shape")
    return {str(name): item for name, item in value.items()}


def _limit(name: str) -> int:
    """Return one integer limit by name."""
    value = _LIMITS[name]
    if not isinstance(value, int) or isinstance(value, bool):
        raise RuntimeError(f"vocabulary.json limit {name} is not an integer")
    return value


def _member(name: str, closed_set: tuple[str, ...]) -> str:
    """Return ``name`` once it is known to belong to ``closed_set``."""
    if name not in closed_set:
        raise RuntimeError(f"vocabulary.json does not define {name}")
    return name


def _status(status: int) -> int:
    """Return ``status`` once it is known to be one of the exit statuses."""
    if status not in EXIT_STATUSES:
        raise RuntimeError(f"vocabulary.json does not define exit status {status}")
    return status


_RAW: Final = _load()
_LIMITS: Final = _limits(_RAW["limits"])

KINDS: Final = _names(_RAW["kinds"])
RECORD_STATES: Final = _names(_RAW["record_states"])
ANSWER_STATES: Final = _names(_RAW["answer_states"])
REFUSALS: Final = _names(_RAW["refusals"])
FAILURES: Final = _names(_RAW["failures"])
EVENTS: Final = _names(_RAW["events"])
SIGNAL_OUTCOMES: Final = _names(_RAW["signal_outcomes"])
ADMISSION_SIGNAL_OUTCOMES: Final = _names(_RAW["admission_signal_outcomes"])
EXIT_STATUSES: Final = tuple(int(status) for status in _names(_RAW["exit_statuses"]))

KIND_NOTE: Final = _member("note", KINDS)
KIND_REQUEST: Final = _member("request", KINDS)
KIND_QUESTION: Final = _member("question", KINDS)
KIND_RESULT: Final = _member("result", KINDS)
KIND_CORRECTION: Final = _member("correction", KINDS)
KIND_RELEASE: Final = _member("release", KINDS)
ASKING_KINDS: Final = (KIND_REQUEST, KIND_QUESTION)

STATE_ADMITTED: Final = _member("admitted", RECORD_STATES)
STATE_PRESENTED: Final = _member("presented", RECORD_STATES)
STATE_RECEIVED: Final = _member("received", RECORD_STATES)
ANSWER_OPEN: Final = _member("open", ANSWER_STATES)
ANSWER_ANSWERED: Final = _member("answered", ANSWER_STATES)
ANSWER_RELEASED: Final = _member("released", ANSWER_STATES)

OUTCOME_QUEUED: Final = _member("queued", SIGNAL_OUTCOMES)
OUTCOME_FAILED: Final = _member("failed", SIGNAL_OUTCOMES)
OUTCOME_UNKNOWN: Final = _member("unknown", SIGNAL_OUTCOMES)
OUTCOME_SKIPPED: Final = _member("skipped", ADMISSION_SIGNAL_OUTCOMES)
OUTCOME_NOT_SENT: Final = _member("not_sent", ADMISSION_SIGNAL_OUTCOMES)

NOT_ENROLLED: Final = _member("not_enrolled", REFUSALS)
INVALID_RECORD: Final = _member("invalid_record", REFUSALS)
INVALID_ARGUMENT: Final = _member("invalid_argument", REFUSALS)
ID_CONFLICT: Final = _member("id_conflict", REFUSALS)
UNKNOWN_RECIPIENT: Final = _member("unknown_recipient", REFUSALS)
SELF_ADDRESSED: Final = _member("self_addressed", REFUSALS)
UNKNOWN_CAUSE: Final = _member("unknown_cause", REFUSALS)
EXCHANGE_MISMATCH: Final = _member("exchange_mismatch", REFUSALS)
NOTHING_TO_ANSWER: Final = _member("nothing_to_answer", REFUSALS)
NOTHING_TO_CORRECT: Final = _member("nothing_to_correct", REFUSALS)
NOTHING_TO_RELEASE: Final = _member("nothing_to_release", REFUSALS)
UNKNOWN_ARTIFACT: Final = _member("unknown_artifact", REFUSALS)
CAPACITY_EXHAUSTED: Final = _member("capacity_exhausted", REFUSALS)
UNKNOWN_RECORD: Final = _member("unknown_record", REFUSALS)
NOT_A_RECIPIENT: Final = _member("not_a_recipient", REFUSALS)
NOT_PRESENTED: Final = _member("not_presented", REFUSALS)
UNKNOWN_DRAFT: Final = _member("unknown_draft", REFUSALS)
UNKNOWN_PARTICIPANT: Final = _member("unknown_participant", REFUSALS)
NAME_TAKEN: Final = _member("name_taken", REFUSALS)
ARTIFACT_TOO_LARGE: Final = _member("artifact_too_large", REFUSALS)
UNKNOWN_FILE: Final = _member("unknown_file", REFUSALS)
SIGNAL_UNSUPPORTED: Final = _member("signal_unsupported", REFUSALS)
SIGNAL_TOO_SOON: Final = _member("signal_too_soon", REFUSALS)
COMMONS_EXISTS: Final = _member("commons_exists", REFUSALS)

COMMONS_UNAVAILABLE: Final = _member("commons_unavailable", FAILURES)
STORAGE_BUSY: Final = _member("storage_busy", FAILURES)
STORAGE_ERROR: Final = _member("storage_error", FAILURES)
DRAFT_ERROR: Final = _member("draft_error", FAILURES)
FILE_ERROR: Final = _member("file_error", FAILURES)
UNSUPPORTED_PLATFORM: Final = _member("unsupported_platform", FAILURES)
AUDIT_FAILED: Final = _member("audit_failed", FAILURES)

EVENT_COMMONS_CREATED: Final = _member("commons.created", EVENTS)
EVENT_PARTICIPANT_ENROLLED: Final = _member("participant.enrolled", EVENTS)
EVENT_SIGNAL_SET: Final = _member("participant.signal_set", EVENTS)
EVENT_RECORD_ADMITTED: Final = _member("record.admitted", EVENTS)
EVENT_RECORD_PRESENTED: Final = _member("record.presented", EVENTS)
EVENT_RECORD_RECEIVED: Final = _member("record.received", EVENTS)
EVENT_ARTIFACT_STORED: Final = _member("artifact.stored", EVENTS)
EVENT_SIGNAL_INTENDED: Final = _member("signal.intended", EVENTS)
EVENT_SIGNAL_OUTCOME: Final = _member("signal.outcome", EVENTS)

EXIT_SUCCESS: Final = _status(0)
EXIT_NOT_YET: Final = _status(1)
EXIT_REFUSAL: Final = _status(2)
EXIT_FAILURE: Final = _status(3)
EXIT_UNKNOWN: Final = _status(4)
EXIT_USAGE: Final = _status(64)
EXIT_OUTPUT: Final = _status(74)

NAME_PATTERN: Final = re.compile(str(_LIMITS["name_pattern"]))
FILE_NAME_PATTERN: Final = re.compile(str(_LIMITS["file_name_pattern"]))
# Section 3.3: a participant name is never one of these.
RESERVED_NAMES: Final = ("operator", "commons")

BODY_BYTES: Final = _limit("body_bytes")
REPLY_BODY_BYTES: Final = _limit("reply_body_bytes")
SUBJECT_CHARACTERS: Final = _limit("subject_characters")
RECIPIENTS_MAX: Final = _limit("recipients")
CAUSES_MAX: Final = _limit("causes")
REFS_MAX: Final = _limit("refs")
UNRECEIVED_MAX: Final = _limit("unreceived_per_recipient")
ARTIFACT_BYTES: Final = _limit("artifact_bytes")
WORKLIST_DEFAULT: Final = _limit("worklist_default")
WORKLIST_MAX: Final = _limit("worklist_max")
READ_MAX: Final = _limit("read_max")
WAIT_SECONDS_MAX: Final = _limit("wait_seconds_max")
SIGNAL_INTERVAL_SECONDS: Final = _limit("signal_min_interval_seconds")
SIGNAL_TIMEOUT_SECONDS: Final = _limit("signal_timeout_seconds")
SKIPS_KEPT: Final = _limit("skips_kept")
REFUSALS_KEPT: Final = _limit("refusals_kept")

# Section 6.2: the runtime of a participant enrolled without --runtime.
RUNTIME_UNSPECIFIED: Final = "unspecified"
# Section 6.1 gives await a default of 30 seconds; watch is given none and takes the same.
WAIT_SECONDS_DEFAULT: Final = 30
# Appendix A: a signal command is a JSON array of 1 to 16 strings.
SIGNAL_COMMAND_MAX: Final = 16
# Section 8: the signal text and its nonce of 16 hex characters.
SIGNAL_TEXT_PREFIX: Final = "AXS: worklist "
SIGNAL_NONCE_HEX: Final = 16


def is_name(text: str) -> bool:
    """Return whether ``text`` is a valid participant name (section 3.3)."""
    return NAME_PATTERN.fullmatch(text) is not None and text not in RESERVED_NAMES


def is_file_name(text: str) -> bool:
    """Return whether ``text`` is a valid file name a participant may pass (section 3.3)."""
    return FILE_NAME_PATTERN.fullmatch(text) is not None
