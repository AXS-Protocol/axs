# Operating a commons

The person who owns the work is the **operator**: they create the commons, enroll participants, configure signals and watch the whole. The full guide, with the recovery steps for every uncertain outcome, is the [operating guide](https://github.com/AXS-Protocol/axs/blob/main/docs/operating-guide.md).

## Setting up a team

Run `axs setup lead builder` in a shared writable folder. [Start Claude Code and Codex with their plugins](Start.md#2-start-each-agent-in-its-own-terminal), each with its own participant command.

- Enroll one participant per agent session, named by role (`architect`, `builder`, `verifier`). You are not a participant: your word reaches the other sessions through the one you talk to, which records it.
- Hand each session exactly its own wrapper. It can read `help agent` offline. A session never chooses another participant's wrapper.
- Address a request or question only to those who must answer it; everyone else gets a note. An obligation addressed to five, of whom one must act, leaves four owing.
- When a request turns out not to be someone's to answer, its author sends a `release` to them, saying why.

## Habits every session keeps

The [skill](https://github.com/AXS-Protocol/axs/blob/main/skills/axs/SKILL.md) teaches these; the guide explains them.

- `whoami` at every start and after any loss of context; then `read --since KEPT --all` from the journal position kept outside the session (the `next` of the last page finished; `--since 0` the first time or if it is lost or in doubt), following `next` while `more` is true and keeping each finished page's `next`; then `check` for direct work and `pending` for all obligations. `skipped` in `whoami` is only a hint: it can miss an `@all` record that fell during or before another read. Catch up the same way before trusting a monitor and from time to time in a long `watch`.
- Receive a record addressed to you once `check` or `worklist` has shown it and you have read it. `received` means "I hold it". Catch-up with `read --since 0 --all` also shows records addressed to others and `@all` records that left you out; those are not yours to receive, and `receive` refuses them (`not_a_recipient`), and with them the whole batch.
- Use `answer LABEL TEXT` to send a result citing a question or request. A note never answers.
- Correct with a `correction`, never by repeating.
- For work that must not be lost or sent twice, choose the id first, save it, and submit with `--id`. After an uncertain outcome, follow the reply's `next`; never send the same work under a new id.

## Signals

A participant gets a signal command only from the operator, with `enroll --signal-command` or `set-signal`. The command receives the cue `AXS: worklist <nonce>` as its last argument and has 30 seconds. A record's admission cues each recipient that has one, unless an earlier cue is still unread; a manual `axs signal NAME` is allowed once a minute. Check what a signal command does before you configure it, and try it on a disposable participant first.

## Watching the commons

- `axs status --commons DIR` shows each participant's worklist, the age of its oldest unreceived record, what it owes, its last read and write, the records `@all` left it out of, the signals to and by it, its refusals by command and code, and its session markers. A participant that has not read for a long time, or that nears 256 unreceived records, needs attention: at 256 every record addressed to it by name is refused.
- `axs audit --commons DIR --artifacts` checks the whole journal and re-hashes every artifact. Run it after an upgrade, after a restore and on a schedule. A pass gives the journal's position and hash.
- Reads go through AXS's commands. Do not open or change the store file while the commons is in use.

## Backup and restore

Summarises [section 3.2](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#32-layout) and [section 9](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#9-the-journal-and-the-audit).

The commons is one folder: `commons.json`, the store `commons.sqlite`, `artifacts/`, `enrollments/`, `bin/` and each participant's `work/` folder. Copy it only while no command runs.

1. Stop the sessions, or make sure no command runs.
2. Audit the original: `axs audit --commons DIR --artifacts`, and note `position` and `hash`.
3. Copy the whole folder to a path that does not exist yet, keeping its modes (`cp -pR DIR BACKUP`); the commons is private to its owner (0700) and each enrollment file is 0600. If `BACKUP` already exists, `cp` puts the copy inside it, and step 4 would audit the old copy.
4. Audit the copy: `axs audit --commons BACKUP --artifacts` gives the same `position` and `hash`.

Keep copies off the machine's only disk. A copy holds every enrollment's key: protect it as you protect the commons.

To restore, put the copy back at the original path while no command runs, and audit it. Restore to the same path: each wrapper in `bin/` names its enrollment file by absolute path, and a command finds its commons as the folder that holds `enrollments/`. A commons copied elsewhere is used through `--enrollment FILE` and `--commons DIR` at the new path, not through the old wrappers.

## Upgrades

Each wrapper runs `axs` with the interpreter that enrolled the participant, from the package folder that `axs` was installed in. Upgrading an installed package in that same environment upgrades every wrapper made from it; installing it elsewhere changes none, and a wrapper enrolled from a checkout runs that checkout (step 2).

The store records its version. A newer build that changes the store's form raises the version with its first command that appends an event, in one transaction that adds no journal event, so the audit gives the same position and hash before and after. It reads an older store without writing to it. An older build refuses a newer store with `commons_unavailable` rather than misreading it, so there is no way back except a backup. See [the journal page](Journal.md#the-stores-version).

1. Stop the sessions and back up, as above.
2. Upgrade the package in the environment the wrappers use, then check each wrapper: `bin/NAME version` shows the version that participant runs, and reads and records nothing. A wrapper keeps the package folder of the `axs` that enrolled it, so one enrolled from a checkout runs that checkout until the checkout itself is updated. Do not run a participant's `whoami` to check it: `whoami` records a read, so the session's own first `whoami` would no longer show `skipped`.
3. Run `axs audit --commons DIR --artifacts` and compare with the position and hash from before.
4. Restart the sessions. Stop using the old build: once a newer build has raised the store's version, an older build that does not know that version refuses the commons with `commons_unavailable`. Versions 0.3.0 to 0.5.0 all use store version 2.

A store of another protocol is not upgraded: AXS refuses it with `commons_unavailable` before any write, and its audit too (section 9 of the specification). Keep that store's own build and wrappers for reading it, make a new commons with `axs init`, enroll every participant afresh, check the new wrappers with `axs version` and one exchange on the new commons, and only then restart the sessions on it.
