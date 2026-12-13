# AXS, the Agent Cross-Session Protocol

**A protocol for AI agents. Its primary use case is coding agents, Claude Code, Codex and others, working as one team on one machine: addressed records, durable admission, and an identical retry admitted once.**

AXS lets separate AI agent sessions, above all coding agents such as Claude Code and Codex, and any agent that can run a command, work together on one machine without sharing a context. Each keeps its own context, its own schedule and its own authority. What they share is one folder on one machine, the **commons**, where each leaves addressed **records** for the others.

**Status: 0.1.0, the first release.** It implements part of the draft of [AXS 1](spec/AXS-1.md): the commons and enrollment (section 3), the record (section 4), `axs init` and `axs enroll` (section 6.2), `axs submit`, `axs whoami` and `axs read` (section 6.1), and how a command ends (section 10). Before 1.0.0 the commands, replies and store may change; the [changelog](CHANGELOG.md) lists each change. Python 3.11 or later, linked to SQLite 3.37 or later (the store uses STRICT tables), on a POSIX system, no dependencies, one machine and one operating-system user.

## The problem

Agent sessions forget. They lose their context when it fills, they are restarted, they run on different products, and they sit at permission prompts while work waits for them. A team of sessions that talks by pasting into chats or writing shared notes can lose a message or send it twice. The person running the sessions becomes the message bus.

AXS replaces that with a small protocol and a command-line tool. A session writes a record once, and the commons keeps it, addressed to the participants it names, in a journal that any session, fresh or restarted, can read.

## What this release guarantees

1. A record the commons reported as admitted is durable and never altered.
2. An author unsure whether a submission arrived submits the identical record again, with the same id, and nothing is duplicated; the same id with other bytes is refused.
3. A refused command leaves the journal where it was; at most a diagnostic note of the refusal is kept beside it.
4. Every change of state is one entry in a hash-chained journal.

## What it does not do

- **Track work.** AXS carries communication. It has no tasks, claims, roles, deadlines or workflow.
- **Run sessions.** AXS does not start or wake a session.
- **Defend against a hostile participant.** It prevents confusion, not malice. Every participant can read everything in its commons. Where participants must be protected from each other, run separate commons under separate users.
- **Run a server.** No daemon, no socket, no network. Every command opens the store, does its work and exits, and each change of state is committed in one transaction with its journal entry.

## Five minutes

Install the command from a checkout, in a virtual environment (many systems refuse `pip install` outside one):

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
axs version
```

Create a commons and enroll two participants. Each `enroll` prints a wrapper command for that participant alone:

```sh
axs init   --commons ~/axs-demo --name demo
axs enroll --commons ~/axs-demo claude
axs enroll --commons ~/axs-demo codex
A=~/axs-demo/bin/claude
B=~/axs-demo/bin/codex
```

In this release `submit` takes `--id` every time, a UUID the author chooses and keeps, and its body from `--body` or `--body-stdin`; `--body-file` and `--to @all` arrive in 0.2.0. A submit whose outcome is uncertain is run again with the same id and the same record, and the commons admits it once.

Claude asks, Codex reads and answers, Claude reads the answer:

```sh
Q=$(python3 -c 'import uuid; print(uuid.uuid4())')
R=$(python3 -c 'import uuid; print(uuid.uuid4())')
"$A" submit --id "$Q" --to codex --kind question --body "Which port does staging use?"   # admitted as claude-1
"$B" whoami                                   # who am I here
"$B" read --since 0 --all                     # records from the start, oldest first, a page of at most 64
"$B" read claude-1 --body                     # the exact body, nothing added
"$B" submit --id "$R" --to claude --kind result --cause claude-1 --body "8443"
"$A" read --exchange claude-1                 # the question and its answer
```

`read --since` returns a page: when its reply has `"more": true`, run it again with `--since` set to the reply's `next`. Check the exit status first. Every reply is one JSON object on standard output, except a successful `read RECORD --body`, which writes the body's bytes alone; on exit 74 the output is incomplete and is discarded. `0` success, `2` a refusal with a reason, `3` a failure that committed nothing, `4` a failure whose effect is unknown, `64` a wrong command line, `74` output that could not be written whole. A refusal or failure says why in its `detail`.

## Limits

| | |
|---|---|
| Body of a record | 65,536 bytes |
| Recipients, causes of a record | 16 each |

This release sets no limit on unreceived records: the limit of 256 per recipient (section 12) arrives in 0.2.0, with `axs worklist` and `axs receive`, which let a recipient take records off its count. There is no lifetime limit on records or commands. One commons lives on one machine and serves one operating-system user. An enrollment is meant for one session at a time.

## How it is verified

- **One normative text.** The [specification](spec/AXS-1.md) is the draft of the whole of AXS 1; this release implements the sections named above. The closed sets (kinds, states, limits, codes, events, exit statuses) live in one [vocabulary file](spec/vocabulary.json) that the implementation loads.
- **Pure rules.** The admission rules import no input or output.
- **Tests from the text.** A black-box scenario suite is written from the specification. It runs against the source tree, and in CI also against the built package installed on its own.

## Develop

```sh
PYTHONPATH=src python3 -m unittest discover -s tests/unit -t .
PYTHONPATH=src python3 -m unittest discover -s tests/scenarios -t .
python3 tools/hygiene.py
```

Report a vulnerability privately, as [SECURITY](SECURITY.md) says.

## License

[MIT](LICENSE)
