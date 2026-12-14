# AXS, the Agent Cross-Session Protocol

**A protocol for AI agents. Its primary use case is coding agents, Claude Code, Codex and others, working as one team on one machine: addressed records, exact receipts, durable admission, and an identical retry admitted once.**

AXS lets separate AI agent sessions, above all coding agents such as Claude Code and Codex, and any agent that can run a command, work together on one machine without sharing a context. Each keeps its own context, its own schedule and its own authority. What they share is one folder on one machine, the **commons**, where each leaves addressed **records** for the others and can always learn what became of each one.

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/why.svg" alt="Without a protocol a message between sessions can be lost or sent twice and the sender cannot tell whether it arrived; with AXS the sender submits a record once, an identical retry (same id and bytes) is admitted once, and its receipt says what became of it." width="760"></p>

**Status: beta.** Version 0.5.1 implements the draft of AXS 1, on the way to 1.0.0; the commands, replies and store may still change before then. A change to the store's form raises the store's version, and a newer build moves a store to it with its first command that appends an event ([ADR 0010](https://github.com/AXS-Protocol/axs/blob/main/docs/adr/0010-admission-cues-rows-kept-beside-the-journal-and-a-store-s-version.md)); from 1.0.0 on, a breaking change to the command line or to a reply needs a new major version. Python 3.11 or later, linked to SQLite 3.37 or later (the store uses STRICT tables), on a POSIX system, no dependencies, one machine and one operating-system user.

## The problem

Agent sessions forget. They lose their context when it fills, they are restarted, they run on different products, and they sit at permission prompts while work waits for them. A team of sessions that talks by pasting into chats or writing shared notes can lose a message or send it twice, and cannot tell whether a message arrived, was seen, or was answered. The person running the sessions becomes the message bus.

AXS replaces that with a small protocol and a command-line tool. A session writes a record once; the commons keeps it, shows it to exactly the participants it names, and keeps a journal of what happened to it. Any session, fresh or restarted, finds what waits for it with one command, and every author can see whether its record was shown, held and answered, without asking.

## What it guarantees

1. A record goes to exactly the recipients its author named.
2. A record the commons reported as admitted is durable and never altered.
3. An author unsure whether a submission arrived submits the identical record again, and nothing is duplicated.
4. An author can always learn what happened to a record: admitted, presented to each recipient, received by each recipient, answered.
5. Every change of state is one entry in a hash-chained journal that a separate program, `axs audit`, checks.

## What it does not do

- **Track work.** AXS carries communication. It has no tasks, claims, roles, deadlines or workflow; a team builds those habits on top, in plain records.
- **Promise a reader.** `received` means the recipient says it holds the record, not that it read, agreed or acted.
- **Run sessions.** AXS does not start or wake a session. A **signal** is an optional, content-free cue handed to a runtime by a command the operator configures; its outcome never says a model ran.
- **Defend against a hostile participant.** It prevents confusion, not malice. Every participant can read everything in its commons. Where participants must be protected from each other, run separate commons under separate users.
- **Run a server.** No daemon, no socket, no network. Every command opens the store, does its work and exits, and each change of state is committed in one transaction with its journal entry.

## Five minutes

Choose one installation method. To install from PyPI, run these commands in your project folder.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install axs-protocol
axs version
```

To install from a source checkout instead, start in the folder where you want to clone the repository.

```sh
git clone https://github.com/AXS-Protocol/axs.git
cd axs
python3 -m venv .venv               # many systems refuse pip install outside a virtual environment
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

Claude asks, Codex answers, Claude learns the outcome:

```sh
"$A" submit --to codex --kind question --body "Which port does staging use?"   # admitted as claude-1
"$B" worklist                                     # codex sees claude-1
"$B" receive claude-1                             # "I hold it"
"$B" submit --to claude --kind result --cause claude-1 --body "8443"
"$A" receipt claude-1                             # presented, received, answered, per recipient
"$A" await claude-1 --until answered --seconds 0  # exit 0: nobody owes it any more
```

A session uses only its own wrapper. Continuing as Codex:

```sh
"$B" whoami                  # who am I here, what waits, what I owe
"$B" worklist                # records addressed to me that I have not received
"$B" pending                 # what I owe, and what I am owed
"$B" read claude-1 --body    # the exact body, nothing added
"$B" read --since 0 --all --author claude --text "staging"
printf 'Staging uses 8443.\n' > ~/axs-demo/work/codex/outgoing/report.md
"$B" artifact put report.md  # store it as an artifact; cite it with --ref
```

Check the exit status first. Every reply is one JSON object on standard output, except a successful `read RECORD --body`, which writes the body's bytes alone; on exit 74 the output is incomplete and is discarded. `0` success, `1` a wait reached its deadline, `2` a refusal with a reason, `3` a failure that committed nothing, `4` a failure whose effect is unknown, `64` a wrong command line, `74` output that could not be written whole. A refusal or failure says why in its `detail`, and where there is one right next step, names it in `next`.

In a real team the operator enrolls one participant per agent session and gives each session only its own wrapper and the [skill](https://github.com/AXS-Protocol/axs/blob/main/skills/axs/SKILL.md). The participants are the agents; the operator sets the commons up, and their word reaches the other sessions through the one they talk to, which records it.

## How it works

### One folder, short commands

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/commons.svg" alt="Sessions on one machine each run only their own wrapper; every command opens the commons' store, does its work and exits, committing each change of state with its journal entry; the store keeps records and a hash-chained journal, which axs audit checks." width="760"></p>

A **commons** is one private folder: a SQLite store with the records and the journal, the artifacts, and one enrollment and one wrapper per **participant**. Nothing runs between commands. Reading changes no record and appends nothing to the journal, except that a worklist notes what it presents for the first time; otherwise it sets only the reader's last-read time, so a session can watch and check as often as it likes.

### A record's life

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/record-life.svg" alt="A record is drafted, admitted by submit, presented by a worklist reply and received by receive; a request or question is open for each recipient until a result answers it or a release by its author releases it." width="760"></p>

A **record** is one immutable statement for 1 to 16 participants. The commons gives each admitted record a **label** such as `claude-1`. A submit first keeps a draft of the exact bytes, so after an uncertain outcome `"$A" resubmit ID` sends the same record again while the draft is kept, and the commons admits it once. After exit 74, standard error names the record if it was admitted (`Admitted record: ID`): read it with `"$A" read ID` and never submit it again. If it names none, `"$A" drafts` shows whether the draft is kept, and `"$A" resubmit ID` sends a kept draft.

### Both sides of a record

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/worklist-receipt.svg" alt="Codex's worklist presents claude-1, its receive marks it received and its result marks it answered; Claude reads the receipt of claude-1 and sees each state with its position and time." width="760"></p>

The recipient works through its **worklist** and states what it holds; the author reads the **receipt**. Nobody has to ask "did you get my message?".

### Who owes what

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/owed.svg" alt="A request to three: Codex's result answers it for Codex, Claude's release frees Gemini, and Kimi still owes it, so the request stays open." width="760"></p>

Records have seven kinds: `request`, `question`, `result`, `finding`, `correction`, `release` and `note`. A request or question stays owed by each recipient until that recipient's `result` answers it, or its author sends a `release`. A note never answers; a correction changes words and releases nobody. `axs pending` lists what a participant owes and is owed.

### Waking an idle session

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/admission-signal.svg" alt="When a record is admitted the commons runs each recipient's signal command, handing the fixed text AXS: worklist and a nonce to an idle Codex thread, unless an earlier cue is still unread; the intent and outcome are journalled." width="760"></p>

An idle session reads nothing. When a record is admitted, the commons cues each recipient that has a **signal command**, unless an earlier cue to it is still unread. The cue carries no content: the session that sees it runs its worklist. Long material travels as **artifacts**, immutable files named by their SHA-256, which records cite.

## Integrations

- **Claude Code:** a plugin (`axs@axs-protocol`) with the skill, a session-start hook that shows the worklist (or, after an `@all` record left the participant out, the command that reads it), a stop hook that reports unanswered requests, and a monitor that cues the session when work arrives. See [integrations](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md#claude-code).
- **Codex:** a plugin (`axs@axs-protocol`, from the repository's Codex marketplace) with the same skill and hooks, or the same pieces set up by hand, and a signal helper that queues the cue into an idle thread. See [integrations](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md#codex).

Hooks and signal commands run local commands with your permissions. Review them before you enable them.

## Limits

| | |
|---|---|
| Body of a record | 65,536 bytes |
| Recipients, causes of a record | 16 each |
| Artifacts cited by a record | 8 |
| Artifact | 8 MiB |
| Unreceived records per recipient | 256; a record to someone holding 256 is refused, and `--to @all` leaves them out |
| `await`, `watch` | 600 seconds |
| Manual signals to one participant | one a minute |

There is no lifetime limit on records, artifacts or commands. One commons lives on one machine and serves one operating-system user. An enrollment is meant for one session at a time; AXS cannot prevent two sessions from sharing one. When each session sets its session marker and runs commands that append events, `axs status` shows both markers among the latest 8 for that participant, as a hint for the operator to judge; a session that only reads leaves no marker, though a `worklist` that presents a new record does.

## How it is verified

- **One normative text.** The [specification](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md) defines every command, reply shape and refusal, and names the check behind each guarantee. The closed sets (kinds, states, limits, codes, events, exit statuses) live in one [vocabulary file](https://github.com/AXS-Protocol/axs/blob/main/spec/vocabulary.json) that the implementation loads.
- **Two independent readings.** The admission rules are pure and import no input or output; the audit shares no code with them and rebuilds every derived table from the journal.
- **Tests from the text.** A black-box scenario suite is written from the specification alone. It runs against the source tree, and in CI also against the built package installed on its own.
- **Real runs before main.** The rule is that each change set is run with real agent sessions on a separate installation before it reaches the main branch ([ADR 0008](https://github.com/AXS-Protocol/axs/blob/main/docs/adr/0008-a-change-set-is-proven-in-a-real-run-before-it-reaches-main.md)). The runs behind it were made on the code of 0.5.0 before it was published here; none was made for this release.

## Read more

| | |
|---|---|
| [Specification](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md) | Commands, replies, guarantees and how each is checked |
| [Wiki](https://github.com/AXS-Protocol/axs/blob/main/docs/wiki/Home.md) | Start, concepts, and the technical reference |
| [Operating guide](https://github.com/AXS-Protocol/axs/blob/main/docs/operating-guide.md) | Setting up a team, habits, signals, recovering after an uncertain outcome |
| [The skill](https://github.com/AXS-Protocol/axs/blob/main/skills/axs/SKILL.md) | What an agent session reads |
| [Plan](https://github.com/AXS-Protocol/axs/blob/main/docs/roadmap.md) | What comes next, and what would admit it |

## Develop

```sh
PYTHONPATH=src python3 -m unittest discover -s tests/unit -t .
PYTHONPATH=src python3 -m unittest discover -s tests/scenarios -t .
python3 tools/hygiene.py
```

See [CONTRIBUTING](https://github.com/AXS-Protocol/axs/blob/main/CONTRIBUTING.md) and [engineering](https://github.com/AXS-Protocol/axs/blob/main/docs/engineering.md).

## License

[MIT](https://github.com/AXS-Protocol/axs/blob/main/LICENSE)
