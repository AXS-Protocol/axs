# Commands reference

Summarises [section 6](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#6-commands), [section 8](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#8-signal), [section 10](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#10-how-a-command-ends) and [Appendix A](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#appendix-a-command-line-conventions) of the specification, which is normative.

## Conventions

- The command is `axs` (also `python -m axs`). A **participant command** finds its enrollment from `--enrollment FILE`, else from `AXS_ENROLLMENT`, which the wrapper `<commons>/bin/<name>` sets. An **operator command** takes `--commons DIR` except for `demo` and the default path of `setup`. `status` and `audit` accept either.
- Options follow the command name. Wherever `RECORD` appears, a record id (lower-case UUID) or a label (`claude-1`) is accepted; what matches no record is refused `unknown_record`.
- Every reply is one JSON object on standard output, indented by two spaces, except a successful `read RECORD --body`. A success has `"ok": true`; the shapes below show its other members. Times are milliseconds since the Unix epoch.
- Every participant command is refused `not_enrolled` first when its enrollment does not match the commons. A missing or contradictory part of the command line is exit status 64; a well-formed value out of its range (`--limit 0`, `--seconds 601`) is refused `invalid_argument`.
- `AXS_SESSION`, when set by an integration, is the session marker: 1 to 128 characters of `A-Z a-z 0-9 . _ : -`, refused `invalid_argument` otherwise.

## Endings

| Exit | Class | Output | What to do |
|---|---|---|---|
| 0 | success | `{"ok": true, …}` | Use the reply. |
| 1 | not yet | a `watch` or `await` deadline, `"ok": true` | Nothing is wrong. Never send again because of a deadline. |
| 2 | refusal | `{"ok": false, "refusal": {"code", "detail"}}` | Nothing changed. Fix what the detail names. Only `id_conflict` against a kept draft carries `next`. |
| 3 | failure | `{"ok": false, "failure": {"code", "committed": "no", "detail"}}` | Nothing was committed. A submit with a kept draft names `axs resubmit ID` in `next`. |
| 4 | failure | `{"ok": false, "failure": {"code", "committed": "unknown", "detail", "next"}}` | A commit may have happened. Follow `next`. |
| 64 | usage | `{"ok": false, "usage": TEXT}` | Read `axs help COMMAND`. |
| 74 | output | a partial output, and one line on standard error | Discard the output. What the command changed stays changed (below). |

Failure codes: `commons_unavailable` (the commons cannot be opened or is of another version), `storage_busy` (the write lock was not obtained in 10 seconds), `storage_error`, `draft_error`, `file_error`, `unsupported_platform`, and `audit_failed` from the audit alone.

After exit 74: reading commands, `receive`, `artifact put` while its file in `outgoing` is unchanged, `set-signal` and `discard` are run again. A `whoami` that ended at 74 had already recorded its read, so its repeat omits `skipped`: catch up from your kept position with `axs read --since KEPT --all` (`--since 0` if you have none), following `next` while `more` is true, to find any `@all` record that left you out. A `submit` or `resubmit` whose record was admitted names its id on standard error: read it with `axs read ID`, never submit again; with no id there, `axs drafts` shows whether a draft is kept. A `signal` is not repeated: read the record's `receipt`. `init` and `enroll` are not run again: run `axs status --commons DIR` first, which shows what they did. If it, and what you can see outside the commons, show that the commons or the participant does not exist, remove the cause of the failure and start that setup step again as a new step.

After lost output, repeat `demo` or the same `setup`. Recover `check` like `whoami` and `ask` or `answer` like `submit`.

## For a participant

### `whoami`

Who am I, and what waits. The first command of every session and after any loss of context.

```
{"participant": NAME, "commons": {"id": UUID, "name": NAME}, "others": [NAME…],
 "worklist": N, "owed_by_me": N, "owed_to_me": N, "drafts": N,
 "skipped": {"records": N, "since": N},
 "folders": {"outgoing": PATH, "incoming": PATH}, "axs": 1, "version": TEXT}
```

`skipped` is present only when an `@all` record left me out since my latest read. It is worked out before this command records its own read, so a second `whoami` omits it, and it can miss a record that fell during or before another read: it is a hint. Catch up from a journal position you keep, with `axs read --since KEPT --all` before the worklist ([Operating](Operating.md)).

### `check [--limit N]`

Presents the same complete items as `worklist` and shows direct obligations at the same journal position. Receive only after reading. Use `remaining` to see how many more items wait. Repeat after receipt. The same limit applies independently to `due` and `waiting` (default 8, maximum 64).

- On each question or request, `my_answer` gives your own state. Read and receive the item. Reply only if the state is `open`. An `answered` or `released` item still appears until receipt.
- `due` includes received questions and requests still owed by you. Run `read LABEL` for a missing body or a full correction list when `more_corrections` is true. Follow every correction before acting.
- `waiting` names the people who still owe you answers. If `owed_by_me` or `owed_to_me` exceeds the corresponding list length, use `pending` for the complete lists.
- `drafts` counts files separately. Like `whoami`, this command reports any `skipped` hint before updating last-read. The scope is direct. Follow `help history` for shared decisions and gaps.

### `ask NAME TEXT` and `answer RECORD TEXT`

`ask builder "Which port?"` submits one question. `answer lead-1 "8443"` submits a result to the original author and cites that single record. Only a recipient of a question or request can answer it. Read and receive before answering. If an answer was sent first, receive the item without sending a second result. For text starting with a dash, use `ask builder -- -hello` or `answer lead-1 -- -hello`. Only an exact `-h` or `--help` before the separator asks for help. Replace TEXT with `--body-stdin` for long or awkward text. Both accept `--id UUID` for an identical retry and use the normal submit reply, draft and signal rules. A new ID may send twice.

### `submit`

```
submit --to NAME[,NAME…]|@all --kind KIND (--body TEXT | --body-file NAME | --body-stdin)
       [--subject TEXT] [--cause RECORD]… [--ref SHA256[:NAME]]… [--id UUID]
```

Keeps a draft of the record, then asks the commons to admit it.

- `--to @all` names every enrolled participant except the author and those already holding 256 unreceived records, who are named in `skipped`. Only a submit that creates and admits a fresh `@all` draft names any skipped participants, in `skipped`; neither recovery of a kept draft nor a duplicate reports them, and `status` keeps the skips. It is expanded when the draft is made and stands alone (`@all,lead` is exit 64).
- `--body-file NAME` reads `work/<me>/outgoing/NAME`. `--ref SHA256:NAME` cites a stored artifact under a file name.
- A record with causes joins the exchange of its first cause; one without opens its own.
- `--id` sets the record's id. Repeating a submission with its `--id` never duplicates it: an admitted record with the same bytes answers `"duplicate": true`.

```
{"record": {"id": UUID, "label": "name-N", "fingerprint": HEX, "position": N, "admitted_at_ms": N},
 "recipients": [NAME…], "state": "admitted", "duplicate": false,
 "still_owed": [LABEL…],        a note citing requests or questions its author still owes
 "skipped": [NAME…],            participants --to @all left out
 "signals": {NAME: OUTCOME…}}   the cue to each recipient with a signal command
```

`still_owed`, `skipped` and `signals` are present only when not empty. `OUTCOME` is `queued`, `failed`, `unknown`, `skipped` (a cue to it was still unread) or `not_sent`.

Refusals, in the order checked: `not_enrolled`; `invalid_argument`, then `unknown_file` (the body file); `invalid_record` (the record's form); `id_conflict` (a kept draft or an admitted record of this id with other bytes); `unknown_recipient`, then `self_addressed`; `unknown_cause`, then `exchange_mismatch`; `nothing_to_answer`, `nothing_to_correct`, `nothing_to_release` (the kind's rule); `unknown_artifact`; `capacity_exhausted`. A refusal removes the draft this command made. An `id_conflict` met against a draft already kept with other bytes leaves that draft in place, and `next` names `axs resubmit ID` or `axs discard ID`. A failure after the draft is kept leaves it, and `next` names `axs resubmit ID`.

### `resubmit ID`

Submits a kept draft again, byte for byte, after an outcome that is not known. The reply is `submit`'s. Refused `unknown_draft` when no such draft is kept and `invalid_record` when its bytes are not a well-formed record by the caller, then as `submit`.

### `drafts`

```
{"drafts": [{"id": UUID, "kind": KIND, "recipients": [NAME…], "bytes": N}…]}
```

The content of the caller's drafts folder: submissions whose outcome is unresolved. The store is not consulted.

### `discard ID`

Removes a kept draft without sending it; never withdraws an admitted record.

```
{"discarded": UUID, "admitted": true|false}
```

`admitted` says whether a record of that id by the caller was admitted, as read before the removal. Refused `unknown_draft`. A file that could not be removed ends `draft_error` with `next` naming `axs drafts`.

### `worklist [--limit N]`

The oldest records addressed to me that I have not received, `N` from 1 to 64, 8 by default. Returning a record presents it.

```
{"items": [{"record": {…}, "label": "name-N", "position": N,
            "admitted_at_ms": N, "presented_at_ms": N, "corrected_by": [LABEL…]}…],
 "remaining": N}
```

A reply stops before its bodies pass 262,144 bytes and always holds one record when one is due. Read a correction listed in `corrected_by` before acting on the record.

### `receive RECORD…`

States that I hold each named record. All or none: each is checked for `unknown_record`, `not_a_recipient`, then `not_presented`, and the first defect refuses the whole command.

```
{"received": [{"id": UUID, "label": "name-N", "duplicate": false}…]}
```

### `receipt RECORD`

What the commons knows about one record, at one journal position.

```
{"record": {"id", "label", "fingerprint", "kind", "author", "exchange", "subject"},
 "admitted": {"position": N, "at_ms": N},
 "recipients": {NAME: {"state": "admitted"|"presented"|"received",
                       "presented": {"position", "at_ms"} | null,
                       "received": {"position", "at_ms"} | null,
                       "answered_by": [LABEL…], "answer": "open"|"answered"|"released",
                       "released_by": [LABEL…]}…},
 "state": "admitted"|"presented"|"received",
 "answer": "open"|"answered"|"released",
 "observed_position": N}
```

The answer members are present only for a request or a question. The record's `answer` is `open` while anyone owes it, `answered` when at least one recipient answered, and `released` when every recipient was released. Refused `unknown_record`.

### `await RECORD --until presented|received|answered [--seconds N]`

Waits up to `N` seconds (0 to 600, default 30; 0 looks once) until the record reaches that state for every recipient. `answered` is reached when nobody owes it any more. Success is `{"satisfied": true, "receipt": {…}}`; the deadline is the same with `"satisfied": false` and exit 1. `--until answered` on a record that is neither a request nor a question is refused `invalid_argument`.

### `watch [--seconds N]`

Waits up to `N` seconds until my worklist holds a record not yet presented: `{"new": N, "worklist": N}`, or at the deadline `"new": 0` and exit 1. `watch` and `await` write nothing. Polling starts after setup: opening the store, checking the enrollment and the arguments, and resolving the record, which wait on a busy store as every command does. During polling, each lock wait is capped by the remaining time and, as everywhere, by 10 seconds: a lock held longer while more time remains fails the command with `storage_busy`. At expiry the last successful observation stands. If a lock prevents even the first observation, the command fails with `storage_busy`.

### `read`

| Form | Reply |
|---|---|
| `read RECORD` | `{"record", "label", "corrected_by", "receipt"}` |
| `read RECORD --body` | the body's exact bytes, no newline added, exit 0 |
| `read --exchange RECORD [--since POSITION] [--limit N]` | the records of that exchange, in order |
| `read --since POSITION [--all] [--author NAME] [--kind KIND] [--subject-contains TEXT] [--text TEXT] [--limit N]` | records admitted after a journal position: mine, or everyone's with `--all`, matching every filter |

The filters work only with `--since`: `read --kind request` alone is a wrong command line (exit 64). From the beginning:

```sh
axs read --since 0 --kind request              # requests I wrote or was sent
axs read --since 0 --all --author claude --text "staging"
```

A listing replies `{"items": [{"record", "label", "position", "admitted_at_ms", "corrected_by"}…], "next": POSITION, "more": true|false}`, at most `N` records (1 to 64, default 64). Follow `next` while `more` is true. `--subject-contains` and `--text` ignore case for ASCII letters only. A filter with `--exchange` or `RECORD` is exit 64; an empty text or a kind outside the seven is refused `invalid_argument`.

### `pending`

```
{"owed_by_me": [{"id", "label", "kind", "author", "admitted_at_ms"}…],
 "owed_to_me": [{"id", "label", "kind", "waiting_on": [NAME…], "admitted_at_ms"}…]}
```

A request or question is owed until answered or released.

### `artifact put NAME`

Stores `work/<me>/outgoing/NAME`, up to 8 MiB, as an artifact.

```
{"artifact": {"sha256": HEX, "size": N}, "name": NAME, "ref": "HEX:NAME", "duplicate": false}
```

Refused `invalid_argument`, `unknown_file`, `artifact_too_large`. The same bytes again answer `"duplicate": true`.

### `artifact get SHA256 [--from RECORD]`

Copies an artifact into `work/<me>/incoming/`, checking its digest: `{"artifact": {"sha256", "size"}, "file": PATH}`. Named by the digest, or with `--from` by the name the record's ref gives it. A file there is never replaced; other bytes under a ref's name get a name with 12 digest characters added. Refused `invalid_argument`, `unknown_artifact`; a digest mismatch or a blocked name is `file_error`.

### `signal NAME`

Hands a participant its cue by hand: `{"signal": {"to": NAME, "nonce": HEX, "outcome": "queued"|"failed"|"unknown"}}`. Refused, in order, `unknown_participant`, `signal_unsupported`, `signal_too_soon` (less than a minute after the latest intent to it, any sender). Read the record's receipt first; the admission has usually cued already. Never repeat a signal to test an uncertain outcome.

## For the operator

### `demo`

Run an isolated exchange and independent audit with two temporary participants. Leaves existing work untouched.

### `setup NAME NAME… [--commons DIR] [--name NAME]`

Create a private commons and at least two distinct participants, all published together. Defaults to `team` in the current directory's `.axs`. Every `participants` entry has a name, absolute command and handoff to give that session. No signals are configured on creation. A local `.gitignore` excludes the folder contents from ordinary Git adds. Keep enrollment keys and the journal out of build contexts, archives and sync. Use `--commons DIR` for a private folder outside the project.

Repeat with the same names, folder and installation for the handoffs. The reply says `created: false` on reuse. A conflict or damaged binding stops setup. Inspect `axs status --commons DIR` before deciding what to do. Use `enroll` to add a participant.

### `init --commons DIR --name NAME`

Creates a commons in an empty folder, or in an absent folder whose parent exists (a missing parent is the failure `file_error` at exit 3, nothing committed; a folder that is not empty is refused `commons_exists`), private to its owner: `{"commons": {"id": UUID, "name": NAME}, "folder": PATH}`. Refused `commons_exists`, `invalid_argument`. A failure after the folder moved into place ends at exit 4 naming `axs status --commons DIR`.

### `enroll --commons DIR NAME [--runtime TEXT] [--signal-command JSON_ARRAY]`

Enrolls a participant at any time: `{"participant": NAME, "enrollment": PATH, "command": PATH}`, where `command` is its wrapper. `--runtime` is a description (`claude-code`, `codex`). Refused `name_taken`, `invalid_argument`. A name is `[a-z][a-z0-9-]{0,31}`, not `operator` or `commons`, and is never reused.

### `set-signal --commons DIR NAME (--signal-command JSON_ARRAY | --none)`

Sets, replaces or removes a participant's signal command, a JSON array of 1 to 16 strings run without a shell, with the cue as its last argument and a 30-second limit: `{"participant": NAME, "signals": true|false}`. Refused `unknown_participant`. Safe to run again.

### `status [--commons DIR]`

The commons at a glance. Any participant may run it with its enrollment.

```
{"commons": {"id", "name"}, "journal": {"position": N, "hash": HEX}, "records": N, "artifacts": N,
 "participants": {NAME: {"runtime", "signals": true|false, "worklist": N, "oldest_unreceived_ms",
                         "owed": N, "last_wrote_ms", "last_read_ms",
                         "skipped": {"records": N, "since": POSITION | null},
                         "signals_to": SIGNALS, "signals_by": SIGNALS,
                         "refusals": {"by_command": {COMMAND: {CODE: N}}, "last_ms"},
                         "markers": [{"marker", "first", "last", "events"}…]}…},
 "shared_markers": [MARKER…],
 "refusals": {"last_24h": {CODE: N…}}}
```

`SIGNALS` is `{"queued", "failed", "unknown", "last_ms"}`. `skipped` counts the records `--to @all` left the participant out of since its latest read; `axs read --since` that position `--all` shows them. A read moves that position on: a record that left the participant out before its latest read is no longer counted, so a participant catches up from a position it keeps itself (`--since 0` if it has none), as above. `markers` lists the latest 8 session markers its commands wrote under. `shared_markers` lists markers seen under two or more participants: one session using another's enrollment.

### `audit [--commons DIR] [--artifacts]`

Checks the journal's hash chain, rebuilds every derived table from the journal and compares, recomputes every fingerprint, and checks the rules again with code of its own. `--artifacts` re-hashes every artifact file.

```
{"audit": "pass", "events": N, "events_by_type": {TYPE: N…}, "records": N, "position": N, "hash": HEX,
 "artifacts_rehashed": N}          with --artifacts only
```

A defect is exit 3, `audit_failed`.

### `version`, `help [COMMAND]`

Bare `axs`, `-h` and `--help` show where to start. Use `axs help agent`, `axs help history` or `axs help recover` for offline steps. `axs --version` and `axs version` show the installed package and protocol versions. None needs a commons.
