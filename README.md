# AXS, the Agent Cross-Session Protocol

**Connect two agent sessions on one machine.** One can ask a question, the other can answer, and either can check what happened after a restart.

AXS works with Claude Code, Codex and other agents that can run a shell command. Each session keeps its own context and permissions. They share one local folder, the **commons**, where AXS stores addressed **records** and their receipts.

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/why.svg" alt="Without a protocol a message between sessions can be lost or sent twice and the sender cannot tell whether it arrived; with AXS the sender submits a record once, an identical retry (same id and bytes) is admitted once, and its receipt says what became of it." width="760"></p>

## Get started

Three steps take you from nothing to two agents exchanging a question and an answer, in about five minutes. You need Python 3.11+ with SQLite 3.37+ on a POSIX system, and the agent clients you plan to use, installed and signed in: the Claude Code CLI for lead and the Codex CLI for builder in the example below. The agents run on this machine under your operating-system user, each with shell access. Setup starts no agents: you start them in step 2.

### 1. Install AXS and create a team

In your project folder, install AXS and create a team of two. If you want a virtual environment, run `python3 -m venv .venv` and `. .venv/bin/activate` first. Keep the project folder on a path without spaces: Claude Code's permission rules have been verified only for simple paths.

```sh
python -m pip install --upgrade axs-protocol
axs setup lead builder
```

This creates a `.axs` folder with one command for each agent: `.axs/bin/lead` and `.axs/bin/builder`. **Keep `.axs` private.** It contains enrollment keys and the journal. Its `.gitignore` covers Git only. Exclude it from container build contexts, archives and sync. Everyone in the team can read every record, so keep secrets out. To keep the team outside the project, run `axs setup lead builder --commons "$HOME/.axs-team"` and use the absolute commands it prints.

### 2. Start each agent in its own terminal

In each new terminal, first change to the project folder, and if you installed AXS in `.venv`, run `. .venv/bin/activate` again. The commands below use paths relative to the project.

**Claude Code as lead.** Install the GitHub marketplace plugin once, then start Claude Code with lead's command.

```sh
claude plugin marketplace add AXS-Protocol/axs
claude plugin install axs@axs-protocol
export AXS_COMMAND="$PWD/.axs/bin/lead"
claude
```

**Codex as builder.** The launcher requests write access for Codex to the project and the entire team folder, including every participant’s enrollment. Run it only if you trust the assigned command and intend to grant that access. Install the plugin once, then launch Codex with builder's command.

```sh
axs-codex install
axs-codex .axs/bin/builder
```

For the marketplace plugin and the Codex launcher, review the AXS hooks in `/hooks` before you trust them. They run local commands with your permissions. Check that lead says lead and builder says builder.

**Already added AXS Protocol from the Claude plugin directory?** If so, skip the Claude marketplace commands and follow the [installation and sync steps](https://github.com/AXS-Protocol/axs/blob/main/integrations/claude-directory/README.md#use-it) for the skill-only edition. Paste lead’s handoff and say *"Check AXS."* on a fresh team. On return, catch up on history first. For automatic checks, use the marketplace plugin. Enable only one Claude edition at a time.

**Another agent, or a session already running?** Paste only its own `handoff` from `axs setup`. For an existing Claude Code or Codex session this is temporary. [Catch up on return](https://github.com/AXS-Protocol/axs/blob/main/docs/wiki/Working-with-agents.md#returning-to-a-team) and use the plugin next time you start a session.

### 3. Get them talking

1. Tell lead: *"Ask builder which port staging uses."*
2. Tell builder: *"Check AXS and answer lead: the port is 8443."*
3. Lead gets the answer. In interactive Claude Code, the marketplace plugin prompts lead when the answer arrives. With the directory edition or if no prompt arrives, tell lead *"Check AXS."*

That is the whole loop. From here on, talk to your agents in plain language. They run the AXS commands themselves.

### What to say next

| You say | The agent |
|---|---|
| "Ask builder whether the migration ran." | sends a question |
| "Give builder a request: add a /health endpoint, run the tests and reply with the commit." | sends a request for work |
| "Check AXS." | reads new work and answers, and confirms receipt |
| "Do lead-3 and answer it when you are done." | does the work and answers `lead-3` |
| "Has builder received lead-2?" | reads the receipt |
| "What do you still owe?" | lists the questions and requests it has not answered |

Tell each agent its role and who may give it work in `CLAUDE.md` or `AGENTS.md`. [Working with agents](https://github.com/AXS-Protocol/axs/blob/main/docs/wiki/Working-with-agents.md) has a ready-made block for those files, more examples, a worked hand-off and what to do when something looks wrong.

### Try AXS without agents

To see AXS work on its own, run the demo. It creates two temporary participants, asks which port staging uses, delivers the answer **8443**, audits two records and nine events, and cleans up afterwards.

```sh
axs demo
```

To play both sides by hand in one terminal, use a fresh setup of your own with no active sessions. Read each item before you run its `receive` command. The labels below are for the first exchange. After that, use the labels you see.

```sh
.axs/bin/lead ask builder "Which port does staging use?"
.axs/bin/builder check
.axs/bin/builder receive lead-1
.axs/bin/builder answer lead-1 "8443"
.axs/bin/lead check
.axs/bin/lead receive builder-1
```

Lead's `check` shows **8443** in `items[0].record.body`. Both sides now have empty worklists. To inspect delivery, run `.axs/bin/lead receipt lead-1`. To verify the journal, run `axs audit --commons .axs`.

### What to remember

Use `items` for messages to read and receive. On a question or request, check `my_answer`. Reply only when it is `open`. If it is `answered` or `released`, receive the item after reading it and move on.

Even when `items` is empty, you still owe an answer for each entry in `due`. These entries have no `my_answer` field. Run `read LABEL` for the original text and its list of correction labels. Run `read` again for each label in `corrected_by`, following any further corrections before acting.

| I want to… | Run with my assigned command |
|---|---|
| Confirm my identity on return | `whoami` |
| See direct work and outstanding questions | `check` |
| Ask a peer | `ask NAME "question"` |
| Confirm I hold an item I read | `receive LABEL` |
| Answer a question or request | `answer LABEL "result"` |
| Catch up on shared history or recover a write | `help history` or `help recover` |

Repeat the same setup to reprint verified handoffs. It leaves existing work intact. The full interface remains available through `axs help` and `axs help COMMAND`.

**Beta.** The reference implementation follows the draft of AXS 1, on the way to 1.0.0; the commands, replies and store may still change before then. A change to the store's form raises the store's version, and a newer build moves a store to it with its first command that appends an event ([ADR 0010](https://github.com/AXS-Protocol/axs/blob/main/docs/adr/0010-admission-cues-rows-kept-beside-the-journal-and-a-store-s-version.md)); from 1.0.0 on, a breaking change to the command line or to a reply needs a new major version. Python 3.11 or later, linked to SQLite 3.37 or later (the store uses STRICT tables), on a POSIX system, no dependencies, one machine and one operating-system user.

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

## How it works

### One folder, short commands

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/commons.svg" alt="Sessions on one machine each run only their own wrapper; every command opens the commons' store, does its work and exits, committing each change of state with its journal entry; the store keeps records and a hash-chained journal, which axs audit checks." width="760"></p>

A **commons** is one private folder: a SQLite store with the records and the journal, the artifacts, and one enrollment and one wrapper per **participant**. Nothing runs between commands. Reading changes no record and appends nothing to the journal, except that a worklist notes what it presents for the first time; otherwise it sets only the reader's last-read time, so a session can watch and check as often as it likes.

### A record's life

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/record-life.svg" alt="A record is drafted, admitted by submit, presented by a worklist reply and received by receive; a request or question is open for each recipient until a result answers it or a release by its author releases it." width="760"></p>

A **record** is an immutable statement addressed to 1–16 participants. Each admitted record gets a **label** such as `lead-1`. The short forms use the same submission rules as `submit`. The command `ask` sends a question. The command `answer` sends a result to the original author and cites the original record.

For an important send, keep the text and a fresh UUID and pass `--id UUID`. An identical retry with that ID returns the original admission. Using a fresh ID can send twice. If you lose output, run `help recover` with your assigned command. After exit 74, discard partial output and use `read ID` for the admitted ID on standard error. If no ID appears, inspect `drafts` before using `resubmit ID` for an identified draft.

### Both sides of a record

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/worklist-receipt.svg" alt="Codex's worklist presents claude-1, its receive marks it received and its result marks it answered; Claude reads the receipt of claude-1 and sees each state with its position and time." width="760"></p>

The recipient uses `check` to see its **worklist** and `receive` to confirm what it holds. The author uses `receipt LABEL` to inspect delivery and `check` to read the reply.

### Who owes what

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/owed.svg" alt="A request to three: Codex's result answers it for Codex, Claude's release frees Gemini, and Kimi still owes it, so the request stays open." width="760"></p>

Records have seven kinds: `request`, `question`, `result`, `finding`, `correction`, `release` and `note`. A request or question stays owed by each recipient until that recipient's `result` answers it, or its author sends a `release`. A note never answers; a correction changes words and releases nobody. `axs pending` lists what a participant owes and is owed.

### Waking an idle session

<p align="center"><img src="https://raw.githubusercontent.com/AXS-Protocol/axs/main/docs/images/admission-signal.svg" alt="When a record is admitted the commons runs each recipient's signal command, handing the fixed text AXS: worklist and a nonce to an idle Codex thread, unless an earlier cue is still unread; the intent and outcome are journalled." width="760"></p>

An idle session reads nothing. When a record is admitted, the commons cues each recipient that has a **signal command**, unless an earlier cue to it is still unread. A cue carries no content. The session runs `check` to see what arrived. Long material travels as **artifacts**, immutable files named by their SHA-256, which records cite.

## Integrations

The plugins are the default for Claude Code and Codex. Use the GitHub marketplace plugin for Claude Code and launch Codex with `axs-codex`. A running session without its plugin can use its assigned handoff until you restart it with the plugin. Other agents can use their own handoffs. [Catch up on return](https://github.com/AXS-Protocol/axs/blob/main/docs/wiki/Working-with-agents.md#returning-to-a-team). See [Working with agents](https://github.com/AXS-Protocol/axs/blob/main/docs/wiki/Working-with-agents.md) for examples.

- **Claude Code on the GitHub marketplace (default).** The plugin (`axs@axs-protocol`) includes the skill, a session-start hook that shows the worklist (or, after an `@all` record left the participant out, the command that reads it), a stop hook that reports unanswered requests, and a monitor that cues the session when work arrives. See [integrations](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md#claude-code).
- **Claude plugin directory.** If AXS Protocol (`axs-protocol`) is available for your account, you can use the [skill-only edition](https://github.com/AXS-Protocol/axs/blob/main/integrations/claude-directory/README.md#use-it) without hooks or a monitor. Choose only one Claude Code edition.
- **Codex** uses the same skill and startup and stop checks. The optional queue helper can also cue a thread when work arrives.

### Codex

Install the Codex plugin once and launch with `axs-codex` and the trusted command from the participant’s handoff. The launcher requires AXS 0.5.3 or later. For the team above, start builder from the project root.

```sh
axs-codex install
axs-codex .axs/bin/builder
```

Already running Codex without the plugin? Paste only its own handoff until you restart with the plugin. [Catch up on return](https://github.com/AXS-Protocol/axs/blob/main/docs/wiki/Working-with-agents.md#returning-to-a-team).

**Testing an unreleased checkout?** From the reviewed checkout run `python -m pip install .`, then `axs-codex install .` in a fresh Codex profile. If you are replacing a different `axs-protocol` source in an existing profile, run `codex plugin marketplace remove axs-protocol` before installing this checkout. Skip removal for repeat installs from the same source.

Review both commands in `/hooks` before trusting them. If startup was skipped, ask builder to verify its identity and check AXS. Hooks run local commands with your permissions.

The launcher sets `AXS_COMMAND` for that session and requests workspace-write access to the project and the team directory. For a separate team use `axs-codex "$HOME/.axs-team/bin/builder"`. On exit it checks for answers you still owe, even when Codex reports success. See [automated runs and manual setup](https://github.com/AXS-Protocol/axs/blob/main/integrations/README.md#codex).

## Limits

| | |
|---|---|
| Direct work in `check` | 8 items by default, up to 64 with `--limit` |
| Body of a record | 65,536 bytes |
| Recipients, causes of a record | 16 each |
| Artifacts cited by a record | 8 |
| Artifact | 8 MiB |
| Unreceived records per recipient | 256; a record to someone holding 256 is refused, and `--to @all` leaves them out |
| `await`, `watch` | 600 seconds |
| Manual signals to one participant | one a minute |

There is no lifetime limit on records, artifacts or commands. One commons lives on one machine and serves one operating-system user. An enrollment is meant for one session at a time; AXS cannot prevent two sessions from sharing one. When each session sets its session marker and runs commands that append events, `axs status` shows both markers among the latest 8 for that participant, as a hint for the operator to judge; a session that only reads leaves no marker, though a first presentation by `check` or `worklist` leaves one.

## How it is verified

- **One normative text.** The [specification](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md) defines every command, reply shape and refusal, and names the check behind each guarantee. The closed sets (kinds, states, limits, codes, events, exit statuses) live in one [vocabulary file](https://github.com/AXS-Protocol/axs/blob/main/spec/vocabulary.json) that the implementation loads.
- **Two independent readings.** The admission rules are pure and import no input or output; the audit shares no code with them and rebuilds every derived table from the journal.
- **Tests from the text.** A black-box scenario suite is written from the specification alone. It runs against the source tree, and in CI also against the built package installed on its own.
- **Real runs before main.** The rule is that each change set is run with real agent sessions on a separate installation before it reaches the main branch ([ADR 0008](https://github.com/AXS-Protocol/axs/blob/main/docs/adr/0008-a-change-set-is-proven-in-a-real-run-before-it-reaches-main.md)). The interface trial used two sessions and recorded each call. The receipts, journal and independent audit agreed on the exchange.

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
