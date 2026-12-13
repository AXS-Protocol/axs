# Vocabulary

Every closed set of AXS 1, as [`spec/vocabulary.json`](https://github.com/AXS-Protocol/axs/blob/main/spec/vocabulary.json) holds it. The implementation loads that file, and a test checks that the tables of the [specification](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md) say the same. This page is the file in tables; where they differ, the file is right.

## Kinds

| Kind | Meaning |
|---|---|
| `request` | Asks the recipients to do something. Open until each recipient answers with a result. |
| `question` | Asks the recipients for an answer. Open until each recipient answers with a result. |
| `result` | Answers a request or a question that was addressed to the author. |
| `finding` | Reports something the author observed, unasked. |
| `correction` | Corrects an earlier record by the same author. |
| `release` | Releases its recipients from the author's own request or question, which they then no longer owe. Owed no answer. |
| `note` | Anything else: progress, information, a pointer. |

The admission rule of each kind is in [section 4.3](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#43-kinds) and on the [Record](Record.md) page.

## States

| Set | Values |
|---|---|
| Record states, per recipient | `drafted`, `admitted`, `presented`, `received` |
| Answer states, per recipient of a request or question | `open`, `answered`, `released` |
| Signal outcomes | `queued`, `failed`, `unknown` |
| Outcomes in a submit's `signals` reply | `queued`, `failed`, `unknown`, `skipped`, `not_sent` |

## Limits

| Name | Value |
|---|---|
| `name_pattern` | `[a-z][a-z0-9-]{0,31}` |
| `file_name_pattern` | `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` |
| `body_bytes` | `65536` |
| `reply_body_bytes` | `262144` |
| `subject_characters` | `120` |
| `recipients` | `16` |
| `causes` | `16` |
| `refs` | `8` |
| `unreceived_per_recipient` | `256` |
| `artifact_bytes` | `8388608` |
| `worklist_default` | `8` |
| `worklist_max` | `64` |
| `read_max` | `64` |
| `wait_seconds_max` | `600` |
| `signal_min_interval_seconds` | `60` |
| `signal_timeout_seconds` | `30` |
| `refusals_kept` | `4096` |
| `skips_kept` | `4096` |

The [Limits](Limits.md) page says what each one means for a team.

## Refusals (exit status 2)

| Code | Meaning |
|---|---|
| `not_enrolled` | The enrollment does not match a participant of this commons. |
| `invalid_record` | The record is not well formed. The detail names the field. |
| `invalid_argument` | An argument is not well formed. The detail names it. |
| `id_conflict` | A record with this id and different bytes was already admitted. |
| `unknown_recipient` | A recipient is not enrolled in this commons. |
| `self_addressed` | The author is among the recipients. |
| `unknown_cause` | A cause is not an admitted record of this commons. |
| `exchange_mismatch` | A cause belongs to another exchange than the record. |
| `nothing_to_answer` | A result must follow from a request or a question addressed to its author. |
| `nothing_to_correct` | A correction must follow from an earlier record by the same author. |
| `nothing_to_release` | A release must cite a request or question by the same author, and each of its recipients must be a recipient of one. |
| `unknown_artifact` | A ref names an artifact that is not stored, or states another size. |
| `capacity_exhausted` | A recipient already has the maximum number of records it has not received. |
| `unknown_record` | No admitted record has this id or label. |
| `not_a_recipient` | The caller is not a recipient of this record. |
| `not_presented` | The record has not been presented to the caller; read the worklist first. |
| `unknown_draft` | No draft with this id is kept for the caller. |
| `unknown_participant` | No participant with this name is enrolled. |
| `name_taken` | A participant with this name is already enrolled. Names are never reused. |
| `artifact_too_large` | The file is larger than the artifact limit. |
| `unknown_file` | No regular file with this name is in the caller's outgoing folder. |
| `signal_unsupported` | The participant has no signal command. |
| `signal_too_soon` | The participant was signalled less than the minimum interval ago. |
| `commons_exists` | The folder already holds a commons or is not empty. |

## Failures (exit status 3 or 4)

| Code | Meaning |
|---|---|
| `commons_unavailable` | The commons cannot be opened or is not a commons of this version. |
| `storage_busy` | The store stayed locked longer than the wait limit. |
| `storage_error` | The store reported an error. |
| `draft_error` | The draft could not be written or read. |
| `file_error` | A file could not be read or written. |
| `unsupported_platform` | The platform or its SQLite lacks something AXS needs. |
| `audit_failed` | The audit found a defect in the commons; only the audit ends this way. |

## Journal event types

`commons.created`, `participant.enrolled`, `participant.signal_set`, `record.admitted`, `record.presented`, `record.received`, `artifact.stored`, `signal.intended`, `signal.outcome`. Their payloads are on the [Journal](Journal.md) page.

## Exit statuses

| Status | Meaning |
|---|---|
| 0 | success |
| 1 | not yet: a watch or an await reached its deadline; nothing is wrong |
| 2 | refusal: a typed no; the commons' state and journal are unchanged |
| 3 | failure: nothing was committed |
| 4 | failure: whether a commit happened is unknown |
| 64 | usage: the command line itself is wrong |
| 74 | output: the output could not be written whole to standard output; what the command changed stays changed |
