"""Command outcomes before delivery to standard output (section 10).

Each ending knows its exit status. Only a successful body extraction prints raw text.
"""

from __future__ import annotations

import errno
from dataclasses import dataclass

from axs import vocabulary
from axs.canonical import JsonObject

COMMITTED_NO = "no"
COMMITTED_UNKNOWN = "unknown"


def exception_cause(error: BaseException) -> str:
    """Name the exception and any known errno without its message or filenames."""
    name = type(error).__name__
    if isinstance(error, OSError) and isinstance(error.errno, int):
        symbol = errno.errorcode.get(error.errno)
        if symbol:
            return f"{name}, {symbol}"
    return name


@dataclass(frozen=True)
class Success:
    """A command that did what it says; ``not_yet`` marks a watch or await at its deadline."""

    reply: JsonObject
    not_yet: bool = False

    def exit_status(self) -> int:
        """Return 1 for a deadline reached, else 0."""
        return vocabulary.EXIT_NOT_YET if self.not_yet else vocabulary.EXIT_SUCCESS

    def document(self) -> JsonObject:
        """Return the object printed for this ending."""
        return {"ok": True, **self.reply}


@dataclass(frozen=True)
class Refusal:
    """A typed no: nothing was changed."""

    code: str
    detail: str
    next: str | None = None

    def __post_init__(self) -> None:
        """Refuse a code that is not in the vocabulary."""
        if self.code not in vocabulary.REFUSALS:
            raise ValueError(f"{self.code} is not a refusal code")

    def exit_status(self) -> int:
        """Return the refusal exit status."""
        return vocabulary.EXIT_REFUSAL

    def document(self) -> JsonObject:
        """Return the object printed for this ending."""
        refusal: JsonObject = {"code": self.code, "detail": self.detail}
        if self.next is not None:
            refusal["next"] = self.next
        return {"ok": False, "refusal": refusal}


@dataclass(frozen=True)
class Failure:
    """Something outside the rules went wrong; ``committed`` says whether a commit happened."""

    code: str
    committed: str
    detail: str
    next: str | None = None
    position: int | None = None

    def __post_init__(self) -> None:
        """Refuse a code or commit status outside the vocabulary."""
        if self.code not in vocabulary.FAILURES:
            raise ValueError(f"{self.code} is not a failure code")
        if self.committed not in (COMMITTED_NO, COMMITTED_UNKNOWN):
            raise ValueError(f"{self.committed} is not a commit status")

    def exit_status(self) -> int:
        """Return 3 when nothing was committed, 4 when that is unknown."""
        if self.committed == COMMITTED_NO:
            return vocabulary.EXIT_FAILURE
        return vocabulary.EXIT_UNKNOWN

    def document(self) -> JsonObject:
        """Return the object printed for this ending."""
        failure: JsonObject = {
            "code": self.code,
            "committed": self.committed,
            "detail": self.detail,
        }
        if self.next is not None:
            failure["next"] = self.next
        if self.position is not None:
            failure["position"] = self.position
        return {"ok": False, "failure": failure}


@dataclass(frozen=True)
class Usage:
    """The command line itself is wrong."""

    text: str

    def exit_status(self) -> int:
        """Return the usage exit status."""
        return vocabulary.EXIT_USAGE

    def document(self) -> JsonObject:
        """Return the object printed for this ending."""
        return {"ok": False, "usage": self.text}


@dataclass(frozen=True)
class Body:
    """The exact text requested by read RECORD --body."""

    text: str

    def exit_status(self) -> int:
        return vocabulary.EXIT_SUCCESS


Ending = Success | Body | Refusal | Failure | Usage


class RefusalError(Exception):
    """Carries a refusal out of the code that found it."""

    def __init__(self, code: str, detail: str, *, next: str | None = None) -> None:
        """Build the refusal; the code must be in the vocabulary."""
        super().__init__(detail)
        self.refusal = Refusal(code, detail, next)


class FailureError(Exception):
    """Carries a failure out of the code that met it."""

    def __init__(
        self,
        code: str,
        committed: str,
        detail: str,
        position: int | None = None,
        *,
        next: str | None = None,
    ) -> None:
        """Build the failure; the code must be in the vocabulary."""
        super().__init__(detail)
        self.failure = Failure(code, committed, detail, next=next, position=position)


@dataclass(frozen=True)
class Publication:
    """The target folder and staged commons ID for an init whose rename may have taken effect."""

    target: str
    commons_id: str


@dataclass
class Progress:
    """What a running command has done so far, for ending it correctly after an exception.

    ``draft_id`` names a retryable draft. Set ``admitted_id`` before clearing ``draft_id``.
    ``publication`` identifies the store that init may have made visible by rename.
    """

    commit_attempted: bool = False
    draft_id: str | None = None
    draft_bytes: bytes | None = None
    publication: Publication | None = None
    admitted_id: str | None = None
    diagnostics: list[str] | None = None
