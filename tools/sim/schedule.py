from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from uuid import UUID


@dataclass(frozen=True)
class Operation:
    participant: str | None
    command: list[str]
    fault: str | None = None
    batch: int | None = None
    stdin: str = ""

    def document(self) -> dict:
        return asdict(self)


KINDS = ("request", "question", "result", "finding", "correction", "note")
ARTIFACT = b"seeded history artifact\n"
DIGEST = hashlib.sha256(ARTIFACT).hexdigest()


class Choices:
    def __init__(self, seed: int):
        self.seed = seed
        self.counter = 0

    def getrandbits(self, bits: int) -> int:
        self.counter += 1
        digest = hashlib.sha256(f"{self.seed}:{self.counter}".encode()).digest()
        return int.from_bytes(digest, "big") >> (256 - bits)

    def choice(self, values):
        return values[self.getrandbits(64) % len(values)]

    def sample(self, values, count):
        remaining = list(values)
        result = []
        for _ in range(count):
            selected = self.choice(remaining)
            result.append(selected)
            remaining.remove(selected)
        return result

    def choices(self, values, weights):
        weighted = [
            value for value, weight in zip(values, weights, strict=True) for _ in range(weight)
        ]
        return [self.choice(weighted)]


class Generator:
    def __init__(self, seed: int, participants: int):
        self.random = Choices(seed)
        self.names = [f"peer-{index}" for index in range(participants)]
        self.records: list[tuple[str, str, str]] = []
        self.operations: list[Operation] = []

    def identity(self) -> str:
        return str(UUID(int=self.random.getrandbits(128), version=4))

    def add(self, actor: str | None, command: list[str], **options) -> None:
        self.operations.append(Operation(actor, command, **options))

    def submit(self, actor: str, recipient: str, kind: str, **options) -> str:
        identity = self.identity()
        args = ["submit", "--to", recipient, "--kind", kind, "--id", identity, "--body", "hello"]
        self.add(actor, [*args, *options.pop("extra", [])], **options)
        self.records.append((identity, actor, recipient))
        return identity

    def setup(self) -> None:
        self.add(None, ["init", "--commons", "${COMMONS}", "--name", "simulation"])
        for name in self.names:
            self.add(None, ["enroll", "--commons", "${COMMONS}", name])
            self.add(name, ["artifact", "put", "sample.txt"])
        self.add(
            None,
            [
                "set-signal",
                "--commons",
                "${COMMONS}",
                self.names[1],
                "--signal-command",
                "${SIGNAL_COMMAND}",
            ],
        )
        first, second = self.names[:2]
        opening = self.submit(first, second, "request")
        self.add(second, ["worklist"])
        self.add(second, ["receive", opening])
        self.submit(second, first, "result", extra=["--cause", opening])
        self.submit(first, second, "correction", extra=["--cause", opening])
        for kind in ("question", "finding", "note"):
            self.submit(first, second, kind, extra=["--ref", DIGEST])
        unseen = self.submit(first, second, "note")
        self.add(second, ["receive", unseen])
        self.add(second, ["worklist", "--limit", "64"])
        self.add(second, ["receive", opening, unseen])
        self.add(second, ["receive", opening, unseen])
        self.add(second, ["artifact", "get", DIGEST])
        self.add(first, ["signal", second])
        self.add(first, ["signal", second])
        for fault in ("die_before_commit", "die_after_commit"):
            record = self.submit(first, second, "note", fault=fault)
            self.add(first, ["resubmit", record])
        for index in range(2):
            self.submit(
                self.names[index], self.names[(index + 1) % len(self.names)], "note", batch=1
            )
        for body in ("stdin body", "\0"):
            self.add(
                first,
                [
                    "submit",
                    "--to",
                    second,
                    "--kind",
                    "note",
                    "--body-stdin",
                    "--id",
                    self.identity(),
                ],
                stdin=body,
            )
        for size in (8192, 8193):
            self.add(
                first,
                [
                    "submit",
                    "--to",
                    second,
                    "--kind",
                    "note",
                    "--body",
                    "x" * size,
                    "--id",
                    self.identity(),
                ],
            )

        for extra in (
            ["--cause", self.records[0][0], "--cause", self.records[3][0]],
            ["--ref", "0" * 64],
        ):
            self.submit(first, second, "note", extra=extra)
        for flag, values in (
            ("--to", [f"other-{i}" for i in range(17)]),
            ("--cause", [self.identity() for _ in range(17)]),
            ("--ref", [hashlib.sha256(str(i).encode()).hexdigest() for i in range(9)]),
        ):
            args = ["submit", "--kind", "note", "--body", "bounds", "--id", self.identity()]
            args += ["--to", ",".join(values)] if flag == "--to" else ["--to", second]
            if flag != "--to":
                for value in values:
                    args += [flag, value]
            self.add(first, args)

    def valid_choice(self) -> None:
        actor, other = self.random.sample(self.names, 2)
        identity, author, recipient = self.random.choice(self.records)
        choice = self.random.choices(
            ("submit", "worklist", "receive", "receipt", "pending", "read", "artifact", "status"),
            weights=(8, 5, 4, 2, 2, 3, 2, 1),
        )[0]
        if choice == "submit":
            kind = self.random.choice(KINDS)
            extra = []
            if kind in ("result", "correction"):
                identity, author, recipient = self.records[0]
                actor = recipient if kind == "result" else author
                other = author if kind == "result" else recipient
                extra = ["--cause", identity]
            self.submit(actor, other, kind, extra=extra)
        elif choice == "receive":
            self.add(recipient, ["receive", identity])
        elif choice == "receipt":
            self.add(actor, ["receipt", identity])
        elif choice == "read":
            self.add(actor, ["read", "--since", "0", "--all", "--limit", "4"])
        elif choice == "artifact":
            verb = self.random.choice(("put", "get"))
            self.add(actor, ["artifact", verb, "sample.txt" if verb == "put" else DIGEST])
        elif choice == "worklist":
            self.add(actor, ["worklist", "--limit", "4"])
        else:
            self.add(actor, [choice])

    def refusal_choice(self) -> None:
        actor, other = self.random.sample(self.names, 2)
        unknown = self.identity()
        base = ["submit", "--to", other, "--kind", "note", "--body", "refusal", "--id", unknown]
        candidates = [
            ["receive", unknown],
            ["resubmit", unknown],
            ["worklist", "--limit", "0"],
            ["artifact", "get", "0" * 64],
            ["signal", "absent"],
            [*base, "--cause", self.identity()],
            [*base, "--ref", "0" * 64],
            ["submit", "--to", actor, "--kind", "note", "--body", "self", "--id", unknown],
            ["submit", "--to", "absent", "--kind", "note", "--body", "who", "--id", unknown],
            ["submit", "--to", other, "--kind", "result", "--body", "no cause", "--id", unknown],
            ["submit", "--to", other, "--kind", "note", "--body", " ", "--id", unknown],
        ]
        self.add(actor, self.random.choice(candidates))


class GeneratedSchedule(list[Operation]):
    generator = "tools.sim.schedule.generate"


def generate(seed: int, participants: int, commands: int) -> GeneratedSchedule:
    generator = Generator(seed, participants)
    generator.setup()
    if len(generator.operations) > commands:
        raise ValueError("command budget is smaller than the setup history")
    if len(generator.operations) < commands:
        opening, author, _ = generator.records[0]
        generator.add(author, ["receipt", opening])
    while len(generator.operations) < commands:
        if len(generator.operations) % 5 == 0:
            generator.refusal_choice()
        else:
            generator.valid_choice()
    return GeneratedSchedule(generator.operations)
