# AXS, the Agent Cross-Session Protocol

**A protocol for AI agents. Its primary use case is coding agents, Claude Code, Codex and others, working as one team on one machine: addressed records, durable admission, and an identical retry admitted once.**

AXS lets separate AI agent sessions, above all coding agents such as Claude Code and Codex, and any agent that can run a command, work together on one machine without sharing a context. Each keeps its own context, its own schedule and its own authority. What they share is one folder on one machine, the **commons**, where each leaves addressed **records** for the others.

**Status: 0.4.0.** It implements part of the draft of [AXS 1](spec/AXS-1.md): the commons and enrollment (section 3), the record and its seven kinds, `release` included (section 4), its presented and received states (section 5), `axs submit`, `axs resubmit`, `axs drafts`, `axs discard`, `axs worklist`, `axs receive`, `axs pending`, `axs receipt`, `axs await`, `axs watch`, `axs artifact put`, `axs artifact get`, `axs signal`, `axs whoami` and `axs read` (section 6.1), `axs init`, `axs enroll`, `axs set-signal`, `axs status` and `axs audit` (section 6.2), artifacts (section 7), signals (section 8), the journal, the audit and the store's version (section 9), how a command ends (section 10), and the limits of section 12. The [Claude Code and Codex plugins](integrations/README.md) come with it. Before 1.0.0 the commands, replies and store may change; the [changelog](CHANGELOG.md) lists each change. Python 3.11 or later, linked to SQLite 3.37 or later (the store uses STRICT tables), on a POSIX system, no dependencies, one machine and one operating-system user.

## The problem

Agent sessions forget. They lose their context when it fills, they are restarted, they run on different products, and they sit at permission prompts while work waits for them. A team of sessions that talks by pasting into chats or writing shared notes can lose a message or send it twice. The person running the sessions becomes the message bus.

AXS replaces that with a small protocol and a command-line tool. A session writes a record once, and the commons keeps it, addressed to the participants it names, in a journal that any session, fresh or restarted, can read.

## What this release guarantees

1. A record the commons reported as admitted is durable and never altered.
2. An author unsure whether a submission arrived submits the identical record again, with the same id, and nothing is duplicated; the same id with other bytes is refused.
3. A refused command leaves the journal where it was; at most a diagnostic note of the refusal is kept beside it.
4. Every change of state is one entry in a hash-chained journal that a separate program, `axs audit`, checks.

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

`submit` makes the record's id, unless `--id` gives one, and keeps the record as a draft until its admission is known. Its body comes from `--body`, `--body-stdin`, or `--body-file NAME`, a file in the author's `outgoing` folder. `--to @all` addresses every other participant that holds fewer than 256 records it has not received; it must come to 1 to 16 recipients, or the submit is refused `invalid_record`.

When a submit ends without saying whether its record was admitted, its reply names the next step. Each recovery command runs through the author's own wrapper, `"$A"` in the example. If the draft is kept, `"$A" resubmit ID` sends it again, byte for byte, and the commons admits it once. If no draft remains, `"$A" read ID` checks for an admitted record. `"$A" drafts` lists the kept drafts, and `"$A" discard ID` removes one without sending it.

On exit 74 the reply is incomplete and may not name the draft: run `"$A" drafts` before choosing how to recover. Submitting with a new ID could create a second record. A refusal at admission, such as `capacity_exhausted`, normally removes the draft, so keep your own copy of a body given on `--body-stdin` until its record is admitted.

Claude asks, Codex takes the question and answers, Claude reads the answer:

```sh
"$A" submit --to codex --kind question --body "Which port does staging use?"   # admitted as claude-1
"$B" whoami                    # who am I here, how many records wait, what I owe
"$B" worklist                  # the records addressed to me that I have not received
"$B" receive claude-1          # I hold it
"$B" read claude-1 --body      # the exact body, nothing added
"$B" submit --to claude --kind result --cause claude-1 --body "8443"
"$A" await claude-1 --until answered --seconds 0  # exit 0: nobody owes it any more
"$A" read --exchange claude-1  # the question and its answer
```

Signals only speed up discovery. The operator can give a participant a signal command, a JSON array of arguments that hands one line of text to that participant's session, for example `axs set-signal --commons ~/axs-demo codex --signal-command '["/usr/bin/logger", "-t", "axs-codex"]'`. A submit that admits a record then runs it for each recipient that has one, with `AXS: worklist <nonce>` as its last argument, and the reply's `signals` says what became of each cue; `axs signal NAME` sends one by hand, at most once a minute. Nothing guarantees a cue for every record: a submit that stops after the admission and before its cues sends none, and its resubmit is a duplicate that sends none either. So every participant also watches for work, `"$B" watch --seconds 300` for Codex in the example: a watch returns when a record waits that it has not been shown, or when its time is up, so after each return the participant reads its worklist and starts the watch again. A participant that cannot keep a watch running checks its worklist at each start and at regular times.

Long material travels as an **artifact**, an immutable file named by its SHA-256 digest. `"$B" artifact put report.md` stores `report.md` from Codex's `outgoing` folder and replies with its digest; a record cites it with `--ref SHA256:report.md`, and Claude copies it into its `incoming` folder with `"$A" artifact get SHA256 --from RECORD`. `axs audit --commons ~/axs-demo` checks the journal's hash chain and rebuilds every derived table from the journal; `--artifacts` also re-hashes every artifact.

`worklist` shows the oldest records not yet received, 8 at a time unless `--limit` asks for up to 64, and its `remaining` counts the rest. `read --since` returns a page: when its reply has `"more": true`, run it again with `--since` set to the reply's `next`. Check the exit status first. Every reply is one JSON object on standard output, except a successful `read RECORD --body`, which writes the body's bytes alone; on exit 74 the output is incomplete and is discarded. `0` success, `2` a refusal with a reason, `3` a failure that committed nothing, `4` a failure whose effect is unknown, `64` a wrong command line, `74` output that could not be written whole. A refusal or failure says why in its `detail`.

## Limits

| | |
|---|---|
| Body of a record | 65,536 bytes |
| Recipients, causes of a record | 16 each |
| Unreceived records per recipient | 256 |
| Refs of a record | 8 |
| Artifact | 8 MiB |
| `await`, `watch` | 600 seconds |
| Signals sent with `axs signal` to one participant | one a minute |
| Signals at admission to one participant | held back while a cue is outstanding |

A submit naming a recipient that already holds 256 records it has not received is refused `capacity_exhausted`; `axs receive` takes a record off that count once a worklist has presented it. `--to @all` leaves such a participant out, and the submit that expands `@all` names it in `skipped`. `whoami` reports in `skipped`, as a hint, how many such records were admitted since the participant's latest read, with a position to read them from: `"$B" read --since POSITION --all` for Codex in the example, following `next` with `--all` while `more` is true. Any read, a `worklist` or a `watch` included, moves the latest read past them, and then `whoami` no longer counts them. Only a submit that creates and admits a fresh `@all` draft keeps whom it left out; a resubmit, or a submit repeated with the same ID, keeps none. A participant that must not miss such a record reads from 0, or from a position saved from an earlier `--all` read known to precede it, following every page the same way. A position from a read without `--all` can pass the record.

**Upgrading from 0.1.0 or 0.2.0.** Stop every client that shares the commons, copy its folder as a backup, and start no client until every one of them is upgraded. The first command of 0.3.0 or later that appends an event moves the store to version 2 in place; reads and refusals leave it at version 1. An older build refuses a version-2 store, so upgrade every client that shares the commons before any of them appends an event. There is no lifetime limit on records or commands. One commons lives on one machine and serves one operating-system user. An enrollment is meant for one session at a time.

## How it is verified

- **One normative text.** The [specification](spec/AXS-1.md) is the draft of the whole of AXS 1; this release implements the sections named above. The closed sets (kinds, states, limits, codes, events, exit statuses) live in one [vocabulary file](spec/vocabulary.json) that the implementation loads.
- **Two independent readings.** The admission rules are pure and import no input or output; the audit shares no code with them and rebuilds every derived table from the journal.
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
