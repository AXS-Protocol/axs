# Run monitor

`tools/monitor/read.py` reads the evidence folder of a real round, after a phase or after the round. It writes `monitor/monitor.jsonl` and `monitor/report.md` inside that folder and nothing else. It opens no commons and no enrollment file, and it runs no command.

```sh
python -I -B tools/monitor/read.py [--each-phase] <evidence folder>
```

By default every phase folder is read as one commons: the journal chain, its growth, the counts against `status` and `audit`, the cues and the session markers run across all calls in time order, as for a round whose phases continue one journal. With `--each-phase` each phase folder is its own commons and those checks stay inside it, whatever `phase` its entries carry; use it when the phases are separate commons, such as copies of one commons whose journals share their first positions and then part. The report's tables still list every phase.

It exits 0 when no call is flagged, 1 when at least one is, and 2 when the evidence is incomplete. On exit 2 it prints `monitor: incomplete: <what>` on standard error and writes nothing.

## What it reads

Every call file directly in `rounds/<phase>/`, one JSON object per file. Subfolders such as `reports/` are not read. An entry has:

| key | type | |
|---|---|---|
| `participant` | string | who ran the call |
| `argv` | list of strings | the full command line, the issued wrapper first |
| `start_ms`, `end_ms` | integer | host Unix milliseconds |
| `start_ns`, `end_ns` | integer, optional | used for ordering and overlap when both are present |
| `exit` | integer or null | null marks a gap: the call's ending was not observed |
| `stdout`, `stderr` | string or null | what the call printed |
| `command` | string, optional | the axs command; otherwise the first element of `argv` that is one |
| `source` | string, optional | `worker`, `observer`, `check` or `operator` (an operator write such as `enroll` or `set-signal`); otherwise `observer` when `observer` is true, else `worker` |
| `phase` | string, optional | the default is the phase folder's name |
| `session` | string or null, optional | the `AXS_SESSION` the call ran under, null when none was set; absent in older evidence, and then the call's marker is unknown |

`commit`, if present, is quoted in the report.

## What it writes

`monitor.jsonl` has one object per call in format 1 (ordered by start time, in nanoseconds where recorded); a call whose file has `session` carries it too. `report.md` has the findings, the journal heads, a table per participant, refusals by code, the drafts still listed, the timings, and every line printed on standard error.

## Findings

| code | on the call where |
|---|---|
| `chain_back` | the journal position is lower than one read by a call that ended before this call started (overlapping calls may read in either order) |
| `chain_hash_moved` | the hash differs from the one first seen at that position |
| `chain_hash_stuck` | the position grew and the hash did not change |
| `audit_failed` | an audit reported a defect |
| `exit_mismatch` | the exit status does not match the reply (0 or 1 for `ok`, 2 refusal, 3 or 4 failure, 64 usage) |
| `unreadable` | standard output is not one JSON reply (except a successful `read --body`, which prints the body itself) |
| `unknown_outcome` | a failure whose commit is unknown |
| `signal_unknown` | a signal whose outcome is `unknown` |
| `draft_after_read` | a `drafts` reply lists a record that a `read` or `receive` had already returned |
| `stderr` | the call printed on standard error |
| `usage` | the command line was refused |
| `output_lost` | the command could not write its whole output and ended at exit 74; whatever it printed is not read as a reply, the store is as the command left it, and its one diagnostic line on standard error is not flagged again as `stderr` (more than one line is) |
| `gap` | the evidence marks the call as a gap (`exit` is null); its outcome is `gap` |
| `open_call` | the call file is empty because the call had not ended when the folder was read (the recorder writes the file when the call ends); its start and participant come from the file name `<start_ns>-<participant>-<32 hex>.json`, its end is unknown (`end_ms` null, outcome `open`), and it leaves the count of every later growth of the journal unknown |
| `journal_unexplained` | on a head whose growth since the previous head differs from what the calls between them account for (a submit or `artifact put` 1 unless its reply says duplicate, and an admitting submit or resubmit 2 more for each recipient its reply's `signals` lists as `queued` or `failed`, none for `skipped` or `not_sent`, and unknown for `unknown` or any other value, a first presentation by `worklist` 1, a `receive` with any new record 1, a `signal` 2 (its intent and its outcome), a `set-signal` that sets a command, `enroll` or `init` 1, a `set-signal --none` unknown (it appends nothing when no command was set), a refusal, read (a successful `read --body` included), help reply, `artifact get` or `discard` 0; a call that lost its output (exit 74) 0 if it is a read, unknown if it may write, present or receive; one presentation seen by two calls of a participant counts once, and each presentation a call shows that no earlier call of that participant showed counts one; any other writing call, or a counted call that overlaps either head call, makes the count unknown, and nothing is flagged) |
| `journal_invalid` | a status or audit reply whose journal position is not an integer or whose hash is not text; that reply is not used as a head |
| `types_unexplained` | on an `audit` whose `events_by_type` grew, since the previous audit that carried it, other than the calls between them account for by type (an admission `record.admitted` and, per cue sent, `signal.intended` and `signal.outcome`; a first presentation `record.presented`; a new reception `record.received`; a new `artifact put` `artifact.stored`; `axs signal` an intent and an outcome; `init`, `enroll`, `set-signal` their own type); a call overlapping either audit, or one whose count is unknown, leaves that growth unjudged (`?`) |
| `signals_unexplained` | on a `status` whose `signals_to` or `signals_by` (queued, failed, unknown) grew, for some participant since the previous `status` with participants, other than the cues in the replies between them say; an admission's `unknown` cue, a call whose outcome is unknown, or a cue overlapping either status leaves it unjudged |
| `refusals_unexplained` | on a `status` whose participant's `refusals.by_command` grew other than the refused calls between the two replies, counted by participant, command (`artifact put` and `artifact get` apart) and code; a refusal whose call printed that it could not be noted is not expected, nor a `not_enrolled` refusal or an operator command's, which are kept without a participant; refusals are kept for the latest 4,096 of the commons, so a commons past that bound can show this without a defect |
| `skip_unexplained` | on an admitting call whose reply lists a recipient as `queued` or `failed` while the recorded calls show a cue to it outstanding (an intent to it after its latest `whoami`, `worklist`, `watch`, `read` or `pending` that succeeded, a `watch` that found nothing new included, or an intent and no such read), or as `skipped` while they show none; a read or intent overlapping the call, or an `unknown` latest intent or a `signals` that is not a mapping, leaves it undecided; reads and cues outside the recorded calls are not seen |
| `markers_unexplained` | on a `status` whose participant's `markers` grew other than the recorded calls between it and the previous `status` with participants say: per marker, the events that participant's commands appended under it (every event a participant command appends counts, an admission's cue events and a first presentation included; operator commands, those with `--commons`, and calls without a marker count under none), and a grown marker's `first` and `last` between the two journal heads, `first` unchanged once seen; also on a `status` whose `shared_markers` lacks a marker that its own lists, or the recorded calls known to have appended events before it, show under two participants (a call of unknown count, such as a worklist that lost its output, is not taken as one). A call overlapping either status, of unknown count, or without a `session` member in its file leaves that participant's markers unjudged; a marker outside a list already holding 8 is not judged |
| `shared_marker` | on a `status` whose `shared_markers` is not empty: one marker seen under two or more participants, which section 6.2 calls the finding |
| `sessions_overlap` | on a `status` that lists, for one participant, two markers whose `first`-to-`last` ranges overlap, and on a participant call that started while a call of the same participant under another marker was running |

A call file with `stdout_inherited` true (the recorder handed standard output to the next program in a pipe) has no reply to read: its outcome comes from the exit status alone (0 success, 1 not yet, 2 refusal, 3 failure, 4 unknown, 64 usage, 74 lost output, any other `exit_mismatch`), a success counts 0 events if it is a read and unknown if it may write, present or receive, a successful `submit` or `resubmit` is neither admitted nor the start of a timing window (its admission is counted under unknown in the per-participant table), and an empty standard output is not `unreadable`.

The report also lists each growth of the journal between two observed heads with the calls that may have written it, and each command's duration per participant (count, median, maximum).

Cues per recipient: for each recipient, the admission cues its senders' replies list by outcome; the `queued` cues that were redundant, the recipient having been presented the cued record by the time the admitting call ended (from its worklist replies); and the time from each `queued` cue's call end to the recipient's next recorded call, the wake as the recorder sees it (median and maximum). A Codex turn starting and a cue reaching the runtime are not seen.

Counts against status and audit: each growth of `events_by_type` between two audits, and of each participant's `signals_to`, `signals_by`, `refusals` and each session marker's events between two `status` replies, beside what the calls between them account for (`?` when unjudged).

Session markers in the call files: the number of calls per participant and `session` (`(unset)` for none, apart from the marker `null`), and the number of calls whose file has no `session` member.

Timings, per phase: (a) the window, from the end of the first successful `submit` or `resubmit` to the end of the last successful `receive` of that same record; (b) the time from the start of the window through the end of the last observer call; (c) the number of observer calls that overlap the window.
