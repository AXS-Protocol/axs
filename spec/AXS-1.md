# AXS 1: the Agent Cross-Session Protocol

Status: draft. It becomes final with version 1.0.0 of the reference implementation; the wire member stays `"axs": 1`. This document is the whole normative text. It is short enough to be reissued whole; it is never patched by addendum.

The closed sets it uses (kinds, states, limits, codes, event types, exit statuses) live in [`vocabulary.json`](vocabulary.json). Where a table here and that file disagree, the release is defective.

## 1. What AXS is

AXS lets independent agent sessions work together without sharing a context. Each participant keeps its own context, its own scheduling and its own authority. What they share is one durable place, the **commons**, where each can leave an addressed statement for others and later learn exactly what became of it.

AXS carries communication. It does not own the work: it has no tasks, no claims, no roles, no deadlines and no state machine for work. A team builds those habits on top, in plain records, as it needs them.

AXS makes five promises and no others:

1. A record goes to exactly the recipients its author named.
2. A record that the commons reported as admitted is durable, and is never altered.
3. An author who is unsure whether a submission arrived can submit the identical record again, and nothing is duplicated.
4. An author can always learn what happened to a record: admitted, presented to each recipient, received by each recipient, answered.
5. Every change of state is one entry in a journal that a separate program can check.

AXS does not promise that a recipient reads, understands, agrees or acts. `received` means only that the recipient states it holds the record. AXS does not start or wake a session; a **signal** (section 8) is an optional cue, and its outcome never says that a model ran.

## 2. Vocabulary

| Term | Meaning |
|---|---|
| **Commons** | One group's shared, durable place: its records, its artifacts, its journal and its enrollments. Every enrolled participant may read everything in it. Addressing decides who owes attention, not who may read. |
| **Participant** | Anyone enrolled in a commons: an agent session, a person or a tool. Identified by a short name, unique in the commons and never reused. |
| **Operator** | Whoever creates the commons and enrolls participants. The operator authors no record. |
| **Enrollment** | The private file that makes its holder a given participant of a given commons. |
| **Record** | An immutable, addressed statement by one participant for one or more others. |
| **Kind** | What a record is: `request`, `question`, `result`, `finding`, `correction`, `release` or `note`. |
| **Exchange** | The records that follow from one opening record. The opening record's id is the exchange's id. |
| **Causes** | The earlier records a record follows from ("in answer to", "further to"). Not "what went wrong". |
| **Artifact** | Immutable bytes too large for a record, named by their SHA-256. |
| **Refs** | The artifacts a record cites. |
| **Label** | The short name the commons gives an admitted record: the author's name and a count, such as `builder-17`. Wherever a command takes `RECORD`, a label is accepted as well as an id. |
| **Fingerprint** | The SHA-256 of a record's canonical bytes. |
| **Draft** | A record kept by its author before and during submission. |
| **Worklist** | For one participant: the records addressed to it that it has not received. |
| **Presentation** | The fact that the commons showed a record to one of its recipients in a worklist reply. |
| **Receipt** | What the commons can say about one record at one moment: its admission, and for each recipient its presentation and its reception. |
| **Signal** | A content-free cue to a participant to read its worklist. |
| **Journal** | The append-only, hash-chained list of every change of state. Its entries are events, not records. |
| **Success, refusal, failure, usage** | The ways a command ends (section 10); "not yet" is a success. |

## 3. The commons

### 3.1 Trust model

A commons serves sessions that run as one operating-system user and cooperate. AXS prevents confusion, not malice: it makes sure a record is attributed, addressed, stored and reported exactly, and that mistakes are refused with a reason. It does not defend one participant against another that deliberately uses the wrong enrollment or edits the store. A deployment that needs that defence runs separate commons under separate users. A participant's `drafts` and `outgoing` folders are not protected from other processes of the same user.

One enrollment is meant for one session at a time. AXS cannot stop two sessions from using the same enrollment. When each sets its session marker (section 3.4), `status` lists the latest markers under each participant (section 6.2). The ranges are a hint, not proof: two markers whose ranges overlap may be two sessions at once, or one marker used again after another; ranges that do not overlap do not rule sharing out, since two sessions that each append one event leave two ranges that do not meet; and two sessions under one marker show as one. A marker is kept only for the events its commands append (section 9): a session that only reads leaves none, but a `worklist` that presents a new record appends an event and leaves its marker. What the markers show is for the operator to judge.

### 3.2 Layout

A commons is one folder, private to its owner (mode 0700):

```
<commons>/
  commons.json                 identity: {"axs":1,"id":"<uuid>","name":"<name>","created_at_ms":N}
  commons.sqlite               records, journal, presentations, receptions, participants
  artifacts/<sha256>           one read-only file per artifact
  enrollments/<name>.json      one private file per participant (mode 0600)
  bin/<name>                   one wrapper per participant: runs axs with that enrollment
  work/<name>/drafts/          the participant's drafts: <record-id>.json
  work/<name>/outgoing/        files the participant wants to store as artifacts
  work/<name>/incoming/        artifacts the participant fetched: <sha256>, or a ref's name (section 6.1)
  work/<name>/last-read        its time is the participant's latest read (section 6.2)
```

There is no service process and no socket. Every command opens the store, does its work, and exits. Each change of state is written in one write transaction together with its journal event (section 9), and a command on an existing commons makes at most one change, except `axs signal`, which journals its intent and then its outcome, in two, and a `submit` or `resubmit` that admits a record, which then signals its recipients the same way (section 8). `worklist` reads first and opens a write transaction only to record a first presentation; a refused command other than `init` or `setup` notes its refusal in a short transaction of its own, beside the journal, when it can (section 9); every other reading command only reads the store, though `whoami`, `worklist`, `watch`, `read` and `pending` also set the time of the caller's file `work/<name>/last-read` (section 6.2). The store is one SQLite database in rollback-journal mode with full synchronisation; a command that writes takes the write lock before it reads. A command waits up to 10 seconds for a lock and then ends with the failure `storage_busy`; section 10 says what it leaves committed.

### 3.3 Names

A participant name matches `[a-z][a-z0-9-]{0,31}` and is not `operator` or `commons`. A name, once enrolled, is never given to another participant. A commons name follows the same pattern.

A file name that a participant passes to a command (a body file, a file to store) is one path component matching `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`. It is opened in the participant's `outgoing` folder, without following links, and must be a regular file. A name outside the pattern is refused `invalid_argument`; a well-formed name that is not a regular file there (absent, a link, a folder) is refused `unknown_file`. Apart from its enrollment, no command takes a path from a participant.

### 3.4 Enrollment

`enrollments/<name>.json` holds `{"axs":1,"commons_id":"<uuid>","name":"<name>","key":"<64 hex>"}`. The store keeps the SHA-256 of the key. A command run with an enrollment whose commons id, name or key does not match the store is refused `not_enrolled`, and so is one whose file is not of this form, or whose path, as given or made absolute, is not well-formed UTF-8, whether it came from the argument or the environment (section 10). An enrollment file is **unproven** when it is absent, cannot be read or is not a regular file, when it is over 4,096 bytes, or when its content is not a JSON object carrying the integer member `"axs": 1` under strict decoding: it is not well-formed JSON, or it holds a duplicate member name, a number that is not an integer or a `null` anywhere, or arrays and objects nested deeper than 8, or it is another JSON value, or its protocol member is missing or another. A strictly decoded object carrying `"axs": 1` whose other members are wrong, a missing or malformed key for one, is not unproven: it names a participant the store can test, so it is checked against the store, and that refusal is kept as any other. An unproven file is refused `not_enrolled` after those path checks, before any store is opened and before any draft is kept, and that refusal is not kept, since no participant is proved (sections 9 and 10). A proven enrollment file that lies in no commons ends with the failure `commons_unavailable`.

A participant command finds its enrollment from `--enrollment FILE` or the environment variable `AXS_ENROLLMENT`; the commons is the folder that contains the `enrollments` folder. The wrapper `bin/<name>` sets this for one participant, so a session is handed one command and uses it for everything. A participant command also reads the environment variable `AXS_SESSION`, the **session marker**: 1 to 128 characters of `A-Z a-z 0-9 . _ : -`, set by the integration that starts the session from what its runtime calls that session (a Claude Code session id, a Codex thread id). How it is set is the integration's business, not AXS's. A value outside that form is refused `invalid_argument` right after the enrollment passes (`not_enrolled` comes first, section 6.1), since only an integration sets it. A `submit` without causes has its enrollment checked against the store only after its draft is kept (section 6.1), so that refusal, like `not_enrolled`, removes the draft. An absent marker is allowed, and then nothing is kept. The marker is kept beside the journal (section 9) and reported by `status`; no command is refused because a participant appears under a new marker, so that a restarted session is never locked out. Operator commands take `--commons DIR`; a `DIR` whose path, as given or made absolute, is not well-formed UTF-8 is refused `invalid_argument` (section 10).

## 4. The record

### 4.1 Fields

A record is a JSON object with exactly these members, `subject` only when the author gives one:

| Member | Value |
|---|---|
| `axs` | `1` |
| `id` | A lower-case UUID chosen by the author when the draft is made. |
| `author` | The author's name. |
| `recipients` | 1 to 16 distinct names in ascending order, none equal to `author`. |
| `exchange` | The id of the record that opened the exchange. A record without causes opens an exchange and carries its own id here; a record with causes carries the exchange of its causes, which must all share one. |
| `kind` | One of the seven kinds. |
| `subject` | Optional. One line: 1 to 120 Unicode code points of well-formed UTF-8, not all of them white space (characters with Unicode's White_Space property), with no control character U+0000 to U+001F or U+007F and no line break U+0085, U+2028 or U+2029. Absent when the author gives none. |
| `body` | Text: 1 to 65,536 bytes of well-formed UTF-8, with at least one character other than white space (U+0009 to U+000D and U+0020), and no NUL. Other control characters are allowed, and the body is kept exactly as given. |
| `causes` | 0 to 16 distinct record ids, each already admitted. |
| `refs` | 0 to 8 objects `{"sha256":"<64 hex>","size":N}`, or `{"name":NAME,"sha256":"<64 hex>","size":N}` when the author names the file, with distinct digests, each already stored. `NAME` follows the file-name pattern of section 3.3. A ref without `name` has the form refs had before names, and both forms are records of AXS 1. |

Every member but `subject` is always present; an empty list is written `[]`. A record without a subject has no `subject` member, so a record written before subjects existed keeps its bytes and its fingerprint, and both forms are records of AXS 1.

The **form** of a record is everything above that the record alone shows: the members and their types, the patterns, the counts, the order and distinctness of the lists, the body, and the exchange of a record without causes. A defect of form is refused `invalid_record`. Three rules above have codes of their own and are checked at their own steps (section 6.1): the author among the recipients (`self_addressed`), a cause that is not admitted (`unknown_cause`), and an artifact that is not stored or whose stored size differs (`unknown_artifact`).

### 4.2 Canonical bytes and fingerprint

The canonical bytes of a record are its JSON Canonicalization Scheme form (RFC 8785): members sorted by name, no insignificant white space, UTF-8, shortest string escapes. A record contains only objects, arrays, strings and integers from -9,007,199,254,740,991 to 9,007,199,254,740,991, the integers RFC 8785 writes exactly, so no number formatting question arises. A draft file holds exactly the canonical bytes of its record. Wherever a record is read from bytes, which is when a draft is submitted again, bytes that are not canonical, or that hold a duplicate member name, a non-integer number, an integer outside that range, a lone surrogate or nesting deeper than 8, are refused `invalid_record`.

The **fingerprint** is the SHA-256 of the canonical bytes, in lower-case hex.

### 4.3 Kinds

| Kind | Use | Rule at admission |
|---|---|---|
| `request` | Asks the recipients to do something. | none |
| `question` | Asks the recipients for an answer. | none |
| `result` | Answers a request or a question. | At least one cause is a `request` or `question` that has the author among its recipients. |
| `finding` | Reports something the author observed, unasked. | none |
| `correction` | Corrects an earlier record of the author's. | At least one cause is a record by the same author. |
| `release` | Releases its recipients from the author's own request or question, saying why in its body. | At least one cause is a `request` or `question` by the author, and every recipient of the release is a recipient of at least one such cause. |
| `note` | Anything else. | none |

There are no direction rules beyond these three. Any record may cite any admitted record of its exchange as a cause.

A `request` or a `question` is **open** for a recipient until a `result` by that recipient, citing it as a cause, is admitted, and then it is **answered** for that recipient; or until a `release` by its author naming that recipient and citing it is admitted, and then it is **released** for that recipient (below), until a result makes it answered. A recipient that will not do what was asked says so in a result.

A `release` closes what the author asked of someone who turned out not to be the one to answer. For each `request` or `question` it cites by its author, each recipient of the release that is a recipient of it and has not answered it when the release is admitted is **released** from it: it no longer owes it, and `pending`, `whoami`, `status` and `still_owed` stop counting it. Everyone else on the request still owes. A released recipient may still send a `result` citing it, which is admitted as before and makes it **answered** for that recipient. Only a `release` releases: a `correction` changes words and releases nobody, and only the author of a request or question can release from it. A release is not undone; to ask again, the author sends a new request. A release is itself owed no answer: a `result` citing only a release is refused `nothing_to_answer`. The recipient learns of its release as of any record, from its worklist.

## 5. The life of a record

```
            submit                    worklist                    receive
 drafted ────────────► admitted ────────────────► presented ────────────────► received
    ▲    refusal:          │      (per recipient)             (per recipient)
    │    nothing changed   │
    └── resubmit: the same id and the same bytes return the original admission
```

| State | Who acted | What is true | What it does not say |
|---|---|---|---|
| drafted | the author | The id and the bytes are fixed and kept in the author's drafts. | That the commons has it. |
| admitted | the commons | The record and its journal event were committed together before the command returned. | That any recipient has seen it. |
| presented | the commons | The record was returned to this recipient in a worklist reply. | That a model read it. |
| received | the recipient | The recipient states that it holds the record. | Understanding, agreement or completion. |

Presentation and reception are per recipient. A record's overall state is the least advanced state among its recipients.

## 6. Commands

Every command prints one JSON object on standard output, except the success of `axs read RECORD --body`, which prints the body alone, and ends with one of the exit statuses of section 10; an output that cannot be written whole ends at exit status 74 instead. A success object has `"ok": true`. The shapes below show the members of the success object besides `ok`.

Wherever `RECORD` appears, a record id or a label is accepted.

### 6.1 For a participant

**`axs ask NAME (TEXT | --body-stdin) [--id UUID]`** submits a question to one named participant. A comma list or `@all` is a usage error. Use `submit` for several recipients or a broadcast.

**`axs answer RECORD (TEXT | --body-stdin) [--id UUID]`** looks up the record as the verified caller, refusing `unknown_record` if absent. It submits a result to that record's author with just its ID as cause. The usual rules apply, including eligibility to answer. This never receives a record.

Both forms are `submit` throughout this specification, including draft handling, duplicate identity, refusals logged under `submit`, signals, reply and recovery. An answer can precede receipt. A new ID may send another answer.

**`axs whoami`**. Who am I here, and what waits for me. Meant as the first command of a session and the first after any loss of context.

```
{"participant": NAME, "commons": {"id": UUID, "name": NAME}, "others": [NAME…],
 "worklist": N,            records addressed to me that I have not received
 "owed_by_me": N,          requests and questions I have not answered and was not released from
 "owed_to_me": N,          my requests and questions with a recipient that owes them
 "drafts": N,              my drafts not known to be admitted
 "skipped": {"records": N, "since": N},  @all records that left me out since my latest read
 "folders": {"outgoing": "<absolute path>", "incoming": "<absolute path>"},
 "axs": 1, "version": "…"}
```

`skipped` is as in `axs status` (section 6.2), computed before this command's own read is recorded, and present only when `records` is not 0. When an `@all` record left you out since your latest read, it gives their number and a position: read them with `axs read --since POSITION --all` before the worklist.

**`axs submit --to NAME[,NAME…]|@all --kind KIND (--body TEXT | --body-file NAME | --body-stdin) [--subject TEXT] [--cause RECORD]… [--ref SHA256[:NAME]]… [--id UUID]`**. Makes a draft, keeps it, and asks the commons to admit it. A record without causes is drafted before the store is opened. Its enrollment is checked against the store after that, so a refusal `not_enrolled` removes a draft the command had kept. An unproven enrollment file is refused before the draft is kept (section 3.4), so it leaves none. A record with causes needs the store to name its causes and its exchange, so the command first reads the store once, running the checks below, then keeps the draft, then asks for admission, where every check runs again. A refusal or a failure met before the draft is kept leaves nothing behind and nothing uncertain: the command is simply run again. `--body-file` names a file in the caller's `outgoing` folder. `--id` accepts upper-case hexadecimal digits and writes them lower-case, so an id given in either case names the same record. `--ref SHA256:NAME` gives the ref the name `NAME`, and `--ref SHA256` gives a ref without a name. No name is looked up, so the same command line always makes the same record, and a submission repeated with its `--id` repeats its names. The recipients may be given in any order and are written in ascending order; a name given twice is refused `invalid_record`, and so is a kind outside the seven. `--to @all` names every participant enrolled when the draft is made, other than the author and other than those that already hold 256 unreceived records then (G11, section 12): those are left out, and the reply names them in `skipped`. It is expanded into the record's `recipients` before the draft is kept, so the record names its recipients like any other, `axs resubmit` sends it to the same participants, and G1 holds as written; a participant enrolled after the draft is made is not a recipient. A record with `--to @all` is drafted like one with causes: the command reads the store once to expand it, then keeps the draft. `@all` stands alone: `--to @all,lead` is a command line with a contradictory part (exit status 64). A participant that reaches 256 unreceived records between the draft and the admission still makes the record refused `capacity_exhausted`, and `axs resubmit` sends it to the same recipients. A record that names its recipients is never changed: one that holds 256 makes it refused `capacity_exhausted`, as before. When the author is the only participant, or every other participant is left out, `--to @all` names no one and is refused `invalid_record`; when it would name more than 16, it is refused `invalid_record` (section 12). A record with causes takes the exchange of its first cause; a record without causes opens its own. `exchange_mismatch` arises when a later cause lies in another exchange, or when a draft submitted again carries an `exchange` that is not its causes'. The size of each ref is filled in from the stored artifact; a ref that is not stored is written with size 0 and refused at its step.

```
{"record": {"id": UUID, "label": "name-N", "fingerprint": HEX, "position": N, "admitted_at_ms": N},
 "recipients": [NAME…], "state": "admitted", "duplicate": false}
```

`recipients` in the reply is the record's `recipients`, in ascending order: with `--to @all`, the participants it became. The reply of a `note`, a duplicate's included, also carries `still_owed`: the labels, in admission order, of its causes that are requests or questions naming the author among their recipients and that the author owes, not having answered them or been released from them, as read when the note is admitted or found; it is absent when there is none. A note does not answer a request or a question: only a `result` does (section 4.3). With `--to @all`, `skipped` names in ascending order the participants left out for holding 256 unreceived records; it is absent when none was, and in the reply of a duplicate or of `axs resubmit`, which no longer know whom the expansion left out. Each participant left out is also kept beside the journal (section 9), in the admission's transaction, so that it can learn of the record. Only the admission of a submit that creates and admits a fresh draft keeps them: a resubmit of a kept draft, which no longer knows the exclusions, and a submit repeated with the same id admit the record without them, and a participant left out then finds it with `axs read --since 0 --all`, following `next` with `--all` while `more` is true. A participant left out never has that record in its worklist. A record admitted by the command signals its recipients as section 8 says, and the reply then carries `signals`. `@` is outside the name pattern of section 3.3, so no participant is named `@all`.

A defect of the record's form is refused `invalid_record` wherever its value came from, a malformed `--id` included; `invalid_argument` is for an argument that is not a member of the record, such as a file name outside the pattern of section 3.3. Order of checks, and the refusal each gives: the enrollment (`not_enrolled`, before every other refusal); the session marker (`invalid_argument`, section 3.4); the body file of `--body-file` (`invalid_argument` for a name outside the pattern of section 3.3, then `unknown_file` when no regular file of that name is in the caller's `outgoing` folder; a file that cannot be opened is failure `file_error`); the record's form (`invalid_record`, a body read from a file included); a draft of this id already kept by the caller, compared once the record's bytes are made and before any check against admitted records, on every path: a record with causes or `--to @all` has its bytes only after the one read of the store that resolves its causes, its exchange and its recipients, and a cause that does not resolve makes bytes that cannot equal the kept draft's (the same bytes: the command goes on exactly as `axs resubmit ID` would; other bytes: `id_conflict`, with no draft written, nothing appended to the journal, and `next` naming `axs resubmit ID` and `axs discard ID`); an existing record with this id (identical fingerprint: success with `"duplicate": true` and the original admission; otherwise `id_conflict`); recipients (`unknown_recipient`, then `self_addressed`); causes (`unknown_cause`, then `exchange_mismatch` when the causes do not all share the record's exchange); the kind's rule (`nothing_to_answer`, `nothing_to_correct`, `nothing_to_release`); refs (`unknown_artifact`); capacity (`capacity_exhausted`). After a refusal the draft is removed: a refusal leaves nothing pending, and the author submits again. A refused record is not admitted, so its id names no record and may be used again, with the same inputs or with corrected ones; only an admitted id is bound to its bytes (G2). After a failure met once the draft is kept, the draft stays until its admission is known and the reply's `next` names `axs resubmit ID`, at exit status 3 or 4; once the admission is known, `next` names `axs read ID` for the record (section 10), and if the failure interrupted the draft's removal the draft may still be listed: `axs resubmit ID` then answers `"duplicate": true` with the original admission and removes it. The one exception is a refused command interrupted after its refusal is decided, while it removes its draft or notes the refusal (section 9): it ends as a failure at exit status 3, `committed` `no`, without `next` and without the refusal's code, and the refusal may not be noted. The draft may or may not still be listed. When it is, `axs resubmit ID` runs every check again, refusing it again and removing it unless what refused it has changed since; when it is not, running the command again gives the refusal again, unless what refused it has changed since. A removal can also fail outright: a draft whose file cannot be removed once its outcome is known stays listed, the command still ends with that outcome, success or refusal, and the failure appears only among the diagnostics on standard error (Appendix A); resubmitting the draft then behaves as above.

A kept draft is never replaced. A draft is put in place under its id only when no draft of that id is kept, so no submit puts its draft in place of another, as no file in `incoming` is ever replaced (`axs artifact get`). The id of a kept draft is free again after `axs discard ID` of a draft never admitted, or after a resubmit that is refused (R20); after a resubmit that admits it, the id is bound to that record (G2). `--to @all` is expanded when the draft is made, so the same command line run after another participant has enrolled makes other bytes, and while the first draft is kept it is refused `id_conflict` with the same `next`.

**`axs resubmit ID`**. Submits a kept draft again, byte for byte. Used after a failure whose commit status is unknown. It checks the caller's enrollment before it reads the draft, and a resubmit refused `not_enrolled` there leaves the draft as it was. Refused `unknown_draft` when no such draft is kept, and `invalid_record` when the draft's bytes are not a well-formed record with that id by the caller. The reply is that of `submit`.

**`axs drafts`**. Lists the caller's kept drafts: `{"drafts": [{"id": UUID, "kind": KIND, "recipients": […], "bytes": N}…]}`, where `bytes` is the size of the record's canonical bytes. The list is the content of the drafts folder; the store is not consulted, so a draft whose admission the author never learned of stays listed until it is submitted again or discarded.

**`axs discard ID`**. Removes the caller's kept draft of that id without sending it: `{"discarded": UUID, "admitted": true|false}`. It works by the file's name, so it also removes a draft that cannot be read. `admitted` says whether the commons holds a record of that id by the caller, as read at one journal position before the removal, as `receipt` reads; a resubmit running at the same time may admit it after that position, so an author for whom it matters reads `axs receipt ID` afterwards. Discarding never withdraws an admitted record: it removes only the kept file. It reads the store once, writes nothing to it, and appends nothing to the journal. Refused `unknown_draft` when no draft of that id is kept, an `ID` that is not a lower-case UUID included, exactly as `axs resubmit` is. A draft file the system will not remove ends `draft_error`, `committed` `no`, and so does a removal whose folder could not then be synced, after which the draft may come back after a crash; both replies' `next` names `axs drafts`. An author discards a draft after `axs receipt ID` has shown whether it was admitted, when the work is not to be sent, or not again.

**`axs worklist [--limit N]`**. Returns the oldest records addressed to the caller that it has not received, at most `N` (default 8, at most 64), and records their presentation where it is the first. A reply also stops before the record whose body would take the bodies in it past 262,144 bytes, counted as the bodies' UTF-8 bytes and not their JSON encoding, but always holds at least one record when one is due, however large its encoding. A record that is not returned is not presented.

```
{"items": [{"record": {…the record's members…}, "label": "name-N", "position": N,
            "admitted_at_ms": N, "presented_at_ms": N, "corrected_by": [LABEL…]}…],
 "remaining": N}           unreceived records beyond the ones returned
```

`corrected_by` lists, in admission order, the labels of the admitted corrections by the same author that cite the record as a cause. It is empty for most records. A reader that sees a label there reads that correction before acting on the record.

A worklist reply with no first presentation appends nothing to the journal. Reading the worklist again returns the same records until they are received.

**`axs check [--limit N]`** is a worklist operation with a direct view of outstanding work. It returns the same complete `items` and `remaining`, presents only those items and never receives. The same snapshot includes `participant`, `commons` as in `whoami`, journal `position` after any presentations, exact counts `owed_by_me` and `owed_to_me`, and two independent lists, oldest first, each limited to N.

- `due` gives the label, author and `corrected_by` of each question or request still owed by the caller, even after receipt. Read a missing body with `read LABEL` and follow corrections before acting.
- `waiting` gives the label and `waiting_on` names of each open question or request by the caller. If either count exceeds its list length, `pending` gives both full lists. These summaries alone present nothing.

For a question or request in `items`, `check` also includes `my_answer`, the caller’s own answer state from the receipt at this position (section 6.1). Only `open` calls for an answer. An `answered` or `released` item still needs receipt. Other kinds omit `my_answer`. The separate `worklist` command keeps its existing reply.

In this view each `corrected_by` shows at most N labels. If there are more, `more_corrections: true` on that entry directs the caller to `read LABEL` for the full list. Draft count `drafts` is a separate file observation. The reply has `scope: "direct"` and `history_checked: false`. It carries the same optional `skipped` hint as `whoami`, computed before updating last-read. Like `worklist`, this view repeats unreceived items until receipt. It cannot establish that shared history is complete.

**`axs receive RECORD…`**. States that the caller holds each named record. All are accepted or none: the records are checked in the order given, each for `unknown_record`, then `not_a_recipient`, then `not_presented`, and the first defect refuses the whole command. Receiving a record again is a success with `"duplicate": true` and appends nothing.

```
{"received": [{"id": UUID, "label": "name-N", "duplicate": false}…]}
```

**`axs receipt RECORD`**. What the commons knows about one record, read at one journal position.

```
{"record": {"id": UUID, "label": "name-N", "fingerprint": HEX, "kind": KIND, "author": NAME, "exchange": UUID, "subject": TEXT},
 "admitted": {"position": N, "at_ms": N},
 "recipients": {NAME: {"state": "admitted"|"presented"|"received",
                       "presented": {"position": N, "at_ms": N} | null,
                       "received": {"position": N, "at_ms": N} | null,
                       "answered_by": [LABEL…],        only for a request or a question
                       "answer": "open"|"answered"|"released",
                       "released_by": [LABEL…]}…},     only for a request or a question
 "state": "admitted"|"presented"|"received",
 "answer": "open"|"answered"|"released",                 only for a request or a question
 "observed_position": N}
```

`answered_by`, `released_by` and both `answer` members are present only for a request or a question, and `subject` only for a record that has one. A recipient's `answer` is `answered` once it has answered, whether or not it was released first; `released` when a release named it before it answered; and `open` otherwise. `released_by` lists the labels of the releases that named it, in admission order. The record's `answer` is `open` while any recipient's is `open`; otherwise `answered` when at least one recipient answered; otherwise `released`, since a request or question whose every recipient was released was answered by nobody.

A receipt is true: its states and positions are those the journal gives at its `observed_position`.

**`axs await RECORD --until presented|received|answered [--seconds N]`**. Waits, at most `N` seconds (0 to 600, default 30; 0 looks once), until the record has reached the named state for every recipient. `--until answered` is satisfied when no recipient's answer is open, each having answered or been released (section 4.3); the receipt in the reply says which, for each recipient and at the record level, so an author whose every recipient was released learns it at once. `--until answered` on a record that is neither a request nor a question is refused `invalid_argument`. Success carries `{"satisfied": true, "receipt": {…}}`. At the deadline the reply is `{"ok": true, "satisfied": false, "receipt": {…}}` with exit status 1. A deadline is not a failure and authorises nothing: it never means the record should be sent again.

**`axs watch [--seconds N]`**. Waits, at most `N` seconds (0 to 600, default 30; 0 looks once), until the caller's worklist holds a record that has not been presented. Success carries `{"new": N, "worklist": N}`, where `new` counts the caller's unreceived records not yet presented and `worklist` all its unreceived records; at the deadline the same members with `"new": 0` and exit status 1.

`await` is about one of my records reaching a state; `watch` is about new records for me. Neither appends anything to the journal, so both may be repeated freely.

**`axs read RECORD`**. One record with its receipt: `{"record": {…}, "label": …, "corrected_by": [LABEL…], "receipt": {…}}`.

**`axs read RECORD --body`**. Writes the record's body alone on standard output: exactly its bytes, with nothing added, not even a newline, and ends with exit status 0. A refusal or a failure is the usual JSON object with its exit status (`unknown_record` for a record that is not there). `--body` with `--exchange` or `--since` is a command line with a contradictory part (exit status 64). Like `read RECORD`, it appends nothing to the journal and sets the time of the caller's `last-read` file.

**`axs read --exchange RECORD [--since POSITION] [--limit N]`**, **`axs read --since POSITION [--all] [--author NAME] [--kind KIND] [--subject-contains TEXT] [--text TEXT] [--limit N]`**. Records in admission order, at most `N` a reply: `--limit N` takes 1 to 64, and without it `N` is 64; a value outside that range is refused `invalid_argument`: those of the exchange that `RECORD` belongs to, or those admitted after a journal position. Without `--exchange` and without `--all`, the reply holds only records the caller wrote or was sent. A reply also stops before the record whose body would take the bodies in it past 262,144 bytes, counted as the bodies' UTF-8 bytes and not their JSON encoding, but always holds at least one record when one is due, however large its encoding.

The four filters apply to `read --since`, with or without `--all`; a filter with `--exchange` or with `RECORD` is a command line with a contradictory part (exit status 64). Each keeps only the records that match it, and a record is returned only when it matches every filter given. `--author` and `--kind` match exactly. `--subject-contains` and `--text` match a part of the subject or of the body, comparing the ASCII letters A to Z without regard to case and every other character exactly; a record without a subject never matches `--subject-contains`. A name outside the pattern of section 3.3, a kind outside the seven, or an empty `TEXT` is refused `invalid_argument`. `N` counts the records returned, not those examined.

`next` is the position of the last record examined, whether or not it matched, so that a reader who follows `next` examines each record once and never loops on a page that matched nothing. `more` is true when records after `next` were left unexamined because the reply reached `N` or the bound on bodies, and false when the reply examined every record of the listing after `POSITION`.

```
{"items": [{"record": {…}, "label": …, "position": N, "admitted_at_ms": N, "corrected_by": [LABEL…]}…], "next": POSITION, "more": true|false}
```

**`axs pending`**. What I owe and what I am owed. A recipient owes a request or a question until it answers it or is released from it (section 4.3); `waiting_on` names the recipients that owe it.

```
{"owed_by_me": [{"id": UUID, "label": …, "kind": KIND, "author": NAME, "admitted_at_ms": N}…],
 "owed_to_me": [{"id": UUID, "label": …, "kind": KIND, "waiting_on": [NAME…], "admitted_at_ms": N}…]}
```

**`axs artifact put NAME`**. Stores a file from the caller's `outgoing` folder as an artifact. Storing the same bytes again is a success with `"duplicate": true`. Every success echoes `NAME` as `name`, a duplicate too, and gives `ref`, the text `SHA256:NAME` to put after `--ref` in `submit`. Refusals: `invalid_argument` (a name outside the pattern of section 3.3), `unknown_file`, `artifact_too_large`.

```
{"artifact": {"sha256": HEX, "size": N}, "name": NAME, "ref": "HEX:NAME", "duplicate": false}
```

**`axs artifact get SHA256 [--from RECORD]`**. Copies an artifact into the caller's `incoming` folder, checks its digest, and returns `{"artifact": {"sha256": HEX, "size": N}, "file": "<absolute path>"}`. Without `--from`, the file is named by the digest. With `--from RECORD`, it takes the name that the record's ref to that digest gives it, or the digest when that ref has no name; a record that cites no such digest is refused `invalid_argument`. A file already in `incoming` is never replaced. If it holds the same bytes, the command succeeds and writes nothing. When the file's name is the artifact's digest (without `--from`, from a ref without a name, or from a ref whose name is that digest) and a file of that name holds other bytes, the command ends with the failure `file_error`, `committed` `no`, and writes nothing. When the file takes any other ref's name, another artifact's digest included, and a file of that name holds other bytes, the file is named with a `.` and the digest's first 12 characters put before the name's last `.`, or at its end when it has none (`plan.md` becomes `plan.0123456789ab.md`). If that name, too, holds other bytes, the command ends with the failure `file_error`, `committed` `no`, and writes nothing. A digest that is not 64 lower-case hex characters is refused `invalid_argument`; one that is not stored, `unknown_artifact`. If the copied bytes do not have that digest the command ends with the failure `file_error` and leaves no file behind. Fetching appends nothing to the journal.

**`axs signal NAME`**. Section 8.

### 6.2 For the operator

**`axs setup NAME NAME... [--commons DIR] [--name NAME]`** takes at least two distinct participant names. The defaults are `.axs` in the current directory only and `team`. It checks all names before writing, refusing a duplicate with `name_taken`. A fresh setup stages an `init` and one ordinary `enroll` per participant in order with default runtime and no signals. It writes a local `.gitignore` containing `*` before any keys. Each event has its own transaction in the private staging folder. Only the final rename publishes any of them. Publication and its recovery follow `init`. A failed preparation publishes nothing and reports no commit.

A repeat may reuse a private setup folder with the same local ignore file, matching name, exact roster, verified enrollments and executable wrappers matching this installation and folder. It checks the folder identity before opening the store, then compares the stored identity and checks the bindings without executing them or marking any read. A malformed enrollment counts as a mismatch. A mismatch or unrelated destination is refused `commons_exists`. Store failures keep their usual endings. Setup never repairs or adds to an existing commons and like `init` logs no refusal. The reply includes `commons` and `folder` as for `init`, a boolean `created` and `participants` in argument order, each with `name`, absolute `command` and a text `handoff` for the session. The reply warns that the folder contains enrollment keys and the journal and should be excluded from build contexts, archives and sync. No session is started and no access from another process is implied.

**`axs demo`** uses a separate temporary commons and two local participants. It asks, presents and receives a question, answers it, presents and receives the answer, and audits the exchange. It returns the observed question and answer bodies, audit result and counts of records and events. It uses no ambient enrollment or session marker and removes the temporary commons on normal exit.

**`axs init --commons DIR --name NAME`**. Creates a commons in an empty folder, or in an absent folder whose parent exists; when the parent does not exist it is not refused but fails, `file_error` at exit status 3, nothing committed. A folder that is not empty is refused `commons_exists`; `invalid_argument` is for a `NAME` outside the pattern or a `DIR` outside UTF-8 (sections 3.3 and 3.4). The commons is built beside `DIR` and moved into place in one rename. A move that the system refuses ends with nothing in place: refused `commons_exists` (exit status 2) when the folder is not empty or is not a folder, and otherwise the failure `file_error`, `committed` `no` (exit status 3). Any failure met after the move has taken effect ends at exit status 4, `committed` `unknown`: `next` names `axs status --commons DIR`, and the detail names the id of the commons this command made. If `status` shows that id as `commons.id`, this `init` took effect; if it shows another, another `init` made the commons in that folder.

**`axs enroll --commons DIR NAME [--runtime TEXT] [--signal-command JSON_ARRAY]`**. Enrolls one more participant at any time: writes its enrollment, its folders and its wrapper, and journals the enrollment. `--runtime` is a description (`claude-code`, `codex`, `human`), never interpreted; without it the runtime is `unspecified`. Refused `name_taken`, `invalid_argument`.

**`axs set-signal --commons DIR NAME (--signal-command JSON_ARRAY | --none)`**. Sets, replaces or removes a participant's signal command. Setting or replacing a command appends `participant.signal_set` with `signals` true, and removing one with `signals` false; `--none` for a participant that has no signal command succeeds and appends nothing. A name that no participant has is refused `unknown_participant`. After a failure with `committed` `unknown`, `status` cannot tell an old command from its replacement, since it shows only whether a command is set; running the same `set-signal` again is safe: it ends in the same state, and when it sets a command it appends one more `participant.signal_set` even if the first took effect.

**`axs status [--commons DIR]`**. The commons at a glance. Any participant may run it with its enrollment.

```
{"commons": {"id": UUID, "name": NAME}, "journal": {"position": N, "hash": HEX},
 "records": N, "artifacts": N,
 "participants": {NAME: {"runtime": TEXT, "signals": true|false,
                      "worklist": N, "oldest_unreceived_ms": N | null,
                      "owed": N,                       requests and questions it owes
                      "last_wrote_ms": N | null,       its latest admission or reception
                      "last_read_ms": N | null,        its latest worklist reply or read
                      "skipped": {"records": N, "since": N | null},  records @all left it out of since its latest read
                      "signals_to": SIGNALS,           signals addressed to it
                      "signals_by": SIGNALS,           signals it sent
                      "refusals": {"by_command": {COMMAND: {CODE: N…}…}, "last_ms": N | null},
                      "markers": [{"marker": TEXT, "first": N, "last": N, "events": N}…]}…},
 "shared_markers": [TEXT…],
 "refusals": {"last_24h": {CODE: N…}}}
```

`oldest_unreceived_ms` is the admission time of the oldest record the participant has not received. `skipped` counts the records whose `--to @all` left the participant out (section 6.1), kept beside the journal, admitted after its `last_read_ms` (all of them when that is null); `since` is the journal position just before the earliest of them, null when `records` is 0, so that `axs read --since POSITION --all` with that position shows them. `whoami`'s reply carries the same `skipped`, computed before its own read is recorded and present only when `records` is not 0, so the first command of a session shows it although that command is itself a read. A participant whose `records` is not 0 reads that before its worklist. `skipped` is a hint, not a complete account: since the latest read is set when a reading command ends, a record that leaves the participant out during that command, or before any later read of another kind, is admitted before `last_read_ms` and is not counted; a participant that must miss nothing catches up from a journal position it keeps, with `axs read --since POSITION --all`. `markers` lists the session markers the participant's commands have appended events under, the latest 8 by `last`, latest first: `first` and `last` are the positions of the first and the latest such event and `events` their number. `shared_markers` lists, in ascending order, the markers seen under two or more participants: one session using another's enrollment, which is the finding. One participant under two markers is normal across restarts; two whose `first`-to-`last` ranges overlap may be two sessions at once or one marker used again after another, which the reader judges (section 3.1). `SIGNALS` is `{"queued": N, "failed": N, "unknown": N, "last_ms": N | null}`, counted from the journal's `signal.intended` and `signal.outcome` events: an intent with no outcome journalled counts as `unknown`, and `last_ms` is the time of the latest intent. A participant's `refusals` counts the refusals kept beside the journal (section 9), the latest 4,096 of the whole commons and not every refusal ever, by the command and the code of each; `last_ms` is the time of its latest kept refusal. A refusal kept without a participant, as for a command whose enrollment was not found, is counted only in the commons' `refusals`. `last_read_ms` is the time of its latest `whoami`, `worklist`, `watch`, `read` or `pending`; it is kept beside the journal, like the refusals, and is not part of it.

**`axs audit [--commons DIR] [--artifacts]`**. Checks the journal's hash chain, rebuilds every derived table from the journal and compares, recomputes every record's fingerprint from its stored bytes, and checks the rules of section 4 and section 5 again with code of its own for every rule: from the package it imports only `canonical`, `journal` and `vocabulary`. `--artifacts` also re-hashes every artifact file. Of signals it checks that an intent's target has a signal command; that an intent with `record` comes after that record's admission, whose author is its `by` and whose recipients include its `to`, and that no two intents share a `record` and a `to`; that an intent without `record` comes at least a minute after the latest intent to the same participant, of either form. It cannot check that an admission's cue was held back while one was outstanding, since the latest read is kept outside the journal (section 9). Success: `{"audit": "pass", "events": N, "events_by_type": {TYPE: N…}, "records": N, "position": N, "hash": HEX}`, where `events_by_type` counts the events of each type of section 9 that the journal holds and sums to `events`, and with `--artifacts` also `"artifacts_rehashed": N`, the number of artifact files re-hashed (0 when none is stored); without `--artifacts` that member is absent. A defect is exit status 3 with `{"ok": false, "failure": {"code": "audit_failed", "committed": "no", "detail": "…", "position": N}}`. Any participant may run it with its enrollment; the reply is the same as the operator's.

## 7. Artifacts

An artifact is a file of at most 8 MiB, stored once under the name of its SHA-256 and never changed. A record cites it by digest and size, and may give it a name. The name belongs to the ref, not to the stored bytes, so the same bytes cited under two names are one artifact with two names. A record is admitted only if every artifact it cites is stored. Any participant of the commons may fetch any artifact.

A body is bounded so that a record stays cheap to read in a worklist: 65,536 bytes hold an ordinary note, and a page of a worklist or a read listing holds at most 262,144 bytes of bodies. Anything longer (a log, a large plan, a data file) is stored as an artifact and cited.

## 8. Signal

A signal asks a participant to read its worklist. It exists because a session that is idle does not read anything.

A signal only speeds up discovery; nothing guarantees one for every record. A command that stops after an admission and before a cue's intent sends no cue, and its resubmit is a duplicate that cues no one; a cue can also be held back, fail or go unobserved. A participant therefore also finds its work without signals: with `axs watch`, or by reading its worklist at each start and at regular intervals.

- Its text is fixed: `AXS: worklist <nonce>`, where the nonce is 16 lower-case hex characters. It carries no content and no authority. A session that receives it does one thing: runs its worklist command.
- A participant can be signalled only if the operator gave it a **signal command**: an argument list (no shell) that hands one text to that participant's runtime. AXS appends the signal text as the last argument, runs the command with a 30-second limit, and records what happened. Without a signal command the request is refused `signal_unsupported`.
- The journal records the intent before the command runs and the outcome after: `queued` (the command ended with status 0), `failed` (any other status, or a command that could not be started) or `unknown` (the limit passed or the command could not be observed). `queued` never means that a session started a turn or read anything.
- `axs signal` signals a participant at most once a minute, counted from the latest intent whatever its outcome and whoever sent it, an admission's included; sooner is refused `signal_too_soon`. An admission's signal is held back by an outstanding cue instead (below).
- `axs signal NAME` checks, in this order: a name no participant has (`unknown_participant`), a participant without a signal command (`signal_unsupported`), one signalled less than a minute ago (`signal_too_soon`).
- A signal is never the only trace of work. What waits is in the worklist whether or not a signal arrives.

`axs signal NAME` replies `{"signal": {"to": NAME, "nonce": HEX, "outcome": "queued"|"failed"|"unknown"}}`. Whatever the outcome, the command is a success: the intent and the outcome are journalled, and the outcome is in the reply. If the outcome cannot be journalled after the intent was (for example `storage_busy`, when another command holds the write lock), the command ends with that failure at exit status 4, `committed` `unknown`: the intent is in the journal and the outcome may not be. No command shows which, and AXS 1 has none for it: what the sender wants to know is whether the participant has been presented the record the signal was about or has received it, and `axs receipt` for that record shows both. So `next` says that `status` shows a participant's signal totals, not the outcome of this signal, names `axs receipt RECORD` for the record the signal was about, and says not to repeat the signal. The failure's detail names the nonce and how the signal command ended, and is informative only (Appendix A). A second `axs signal` to the same participant is refused `signal_too_soon` until a minute after the intent, and after that runs the signal command again.

**A record's admission signals its recipients.** Once a `submit` or `resubmit` has admitted a record (not a duplicate), it signals each recipient that has a signal command, except one with a cue outstanding: its latest signal intent, from any sender, is later than its latest read (`last_read_ms`, section 6.2), or it has never read and has a signal intent. The recipients with a signal command are read at the admission; for each, whether it still has one and whether a cue is outstanding are read again under the write lock of its intent, and one whose command was removed meanwhile is not signalled and not listed. Each signal is the one `axs signal` sends: the fixed text with a fresh nonce, the intent journalled with `by` the author and `record` the admitted record's id before the command runs and the outcome after, each in a transaction of its own after the admission's. Only an intent known to be journalled has its command run. One 30-second limit covers all of it, the waits for the write lock included (each still at most 10 seconds, section 3.2), and the signal commands run at once within it, so the command takes at most 30 seconds longer. The last 50 milliseconds of that limit are kept for stopping and reaping the signal commands still running and journalling their outcomes as `unknown`; the limit is never extended, and an outcome is journalled as soon as its command ends. A signal is never tried again. Nothing here changes how the command ends: the admission is committed first, and the reply gains `signals`, `{NAME: OUTCOME…}` for each recipient with a signal command, where `OUTCOME` is `queued`, `failed` or `unknown` as above, `skipped` when a cue was outstanding, or `not_sent` when the intent is known not to have been journalled (for example `storage_busy`), so its command was not run. `unknown` is also given when it is not known whether the intent was journalled; its command is then not run either. An outcome that could not be journalled after its intent is `unknown` in the reply, and the command still ends at exit status 0. `signals` is absent when it would be empty, as `still_owed` and `skipped` are: in a duplicate's reply, and when no recipient is listed. The author does not signal by hand after a submit: it reads `signals`, and for a recipient `skipped` or without a signal command it waits on the record with `axs await` as before. A cue outstanding means the recipient has a cue it has not acted on, so a recipient that never reads is cued once and then not again until it reads, and a recipient that has read is cued for the next record. A read that ends after an intent can clear it even when the read began before the intent and did not show the record. The next admission can then attempt another cue. Neither an intent nor a read establishes that a cue was delivered.

## 9. The journal and the audit

Every change of state is one event, appended in the same transaction as the change. An event has a position (1, 2, 3 …), a time in milliseconds, a type, a payload and two hashes:

```
hash = SHA-256( canonical( {"position": N, "at_ms": N, "type": T, "payload": P, "previous": PREVIOUS_HASH} ) )
```

The first event's `previous` is 64 zeros.

| Event type | Payload (exactly these members) |
|---|---|
| `commons.created` | `id`, `name`, `axs` |
| `participant.enrolled` | `name`, `runtime`, `signals` |
| `participant.signal_set` | `name`, `signals` |
| `record.admitted` | `id`, `label`, `fingerprint`, `author`, `recipients`, `exchange`, `kind`, `causes`, `refs` |
| `record.presented` | `to`, `records` (ids presented to that participant for the first time) |
| `record.received` | `by`, `records` (ids) |
| `artifact.stored` | `sha256`, `size`, `by` |
| `signal.intended` | `nonce`, `to`, `by`; and `record`, the admitted record's id, on an admission's cue only (section 8) |
| `signal.outcome` | `nonce`, `outcome` |

Reading appends nothing to the journal: `whoami`, `drafts`, `receipt`, `await`, `watch`, `read`, `pending`, `artifact get`, `status`, `audit` and a worklist reply that presents nothing new append no event. Nor does a command that changes nothing: receiving only records already received, storing bytes already stored. Nor does `discard`, whose only change is the removal of a draft file. The journal therefore grows with the work, not with the watching, and no command is ever refused because the journal is long.

**The store's version.** The store records which form it is in. The form of this text is version 2; version 1 is the form before it, which keeps no rows for session markers or for participants left out of `--to @all`, and whose journal holds no admission's cue and no record of kind `release`. `axs init` makes a version-2 store. A command reading a version-1 store reads it as it is, the missing rows as none, and does not write to it for that reason. Keeping a refusal does not raise it either: that is a best-effort write (below), and a version-1 store keeps the refusal in its own table of refusals, which has the same columns. The first command that appends an event to a version-1 store (one that enrolls, admits, presents, receives, signals or sets a signal command) first raises it to version 2, in one transaction that creates the kept rows' tables and records the new version and changes nothing else: the journal gains no event, so the audit gives the same position and hash before and after. If that transaction fails, the store stays at version 1 and the command ends with the failure, as any write does (section 10). A build that knows only version 1 refuses a version-2 store `commons_unavailable`, as it refuses every store not of its version, so it never reads a journal whose admission cues it would take for defects.

**A store of another protocol.** The store also records that it is an AXS store: its SQLite application id is the four ASCII bytes `AXS1` (0x41585331). `axs init` sets it, and every command and the audit check it, then the store's version, before setting anything on the store or reading any tables. A store with any other application id is not a commons of this protocol, whatever its version: it is refused `commons_unavailable` at exit status 3, `committed` `no`. Its enrollment files are not of this protocol either: an enrollment file whose protocol member is not `"axs": 1` is unproven (section 3.4) and is refused `not_enrolled` at exit status 2, which comes first: before any store is opened, so the refusal is not kept (section 10). `axs init` into a folder that is not empty is refused `commons_exists` (section 6.2), whatever the folder holds, a commons of another protocol included.

Nor is a session marker (section 3.4) an event. For each participant and marker, one row is kept beside the journal: the positions of the first and the latest event that the participant's commands appended under that marker, and their number, updated in the transaction of each such event. Every row is kept. A command run without `AXS_SESSION`, an operator command and a reading command keep nothing, since the last two append no event under a participant and the first has no marker.

Nor is a participant left out of `--to @all` (section 6.1) an event. The latest 4,096 are kept beside the journal (time, participant, record, the record's position), each written in its record's admission transaction by a submit that created and admitted a fresh draft, never by a resubmit or a repeated submit, so that `status` can count them. Neither these nor the refusals are derived from the journal, and the audit does not check them.

Refusals are not events. The latest 4,096 are kept beside the journal (time, participant, command, code, detail) so that an operator can see where sessions stumble. Keeping one is best effort: a refusal that cannot be kept, for example when another command holds the write lock, still ends at exit status 2, and the failure goes only to standard error. `init` and `setup` keep none of their refusals, and no refusal is kept for an unproven enrollment file, which is refused before any store is opened (section 3.4). Keeping a refusal never raises the store's version.

## 10. How a command ends

| Exit status | Class | Meaning | Output |
|---|---|---|---|
| 0 | success | The command did what it says. | `{"ok": true, …}` |
| 1 | not yet | A `watch` or an `await` reached its deadline. Nothing is wrong. | `{"ok": true, "satisfied": false, …}` or `{"ok": true, "new": 0, …}` |
| 2 | refusal | A typed no. No record, artifact, enrollment or journal entry changed; when the command found a commons, is neither `init` nor `setup`, and was not refused for an unproven enrollment file (section 3.4), the refusal is logged beside the journal if that succeeds (section 9), and a draft this command made is removed unless its file cannot be removed (section 6.1). | `{"ok": false, "refusal": {"code": CODE, "detail": TEXT, …}}`, with `"next"` only for an `id_conflict` met against a kept draft (section 6.1), the one refusal that carries it |
| 3 | failure | Something outside the rules went wrong; nothing was committed. | `{"ok": false, "failure": {"code": CODE, "committed": "no", "detail": TEXT}}`, with `"next"` when a `submit` or `resubmit` fails with its draft kept and read, except when the failure interrupts the removal of a refused draft (section 6.1) |
| 4 | failure | Something went wrong and whether a commit happened is unknown. | `{"ok": false, "failure": {"code": CODE, "committed": "unknown", "detail": TEXT, "next": TEXT}}` |
| 64 | usage | The command line is wrong. | `{"ok": false, "usage": TEXT}` |
| 74 | output | The command's output could not be written whole to standard output. What the command changed stays changed. | Nothing more on standard output; one line on standard error |

After incomplete output, rerun `demo`, `setup` with the same arguments, or `check` as for `worklist`. A lost `check` hint needs the same history recovery as a lost `whoami`. Recover `ask` and `answer` exactly as `submit`.

A command ends at exit status 74, never 0 nor any other, when its output cannot be written whole to standard output: a short write is continued until every byte is written or an error ends it. Standard output then holds at most a part of the output, which is not a reply, and standard error holds one line saying so. The store is as the command left it. A worklist page may have been presented and not read, and the next `worklist` returns its records again until they are received. What the caller does next depends on the command; the line on standard error says nothing about running it again. `whoami`, `worklist`, `watch`, `await`, `read`, `receipt`, `pending`, `drafts`, `status`, `audit`, `help` and `artifact get` are run again. A `whoami` that ended at 74 had already recorded its read, so its repeat omits `skipped` (section 6.1): its caller reads `axs read --since 0 --all`, following `next` while `more` is true (section 6.1), and those pages hold any `@all` record that left it out. `receive` is run again, and a repeat changes nothing; so is `artifact put` while the file in `outgoing` is unchanged; `set-signal` is run again too, ending in the same state and, when it sets a command, appending one more `participant.signal_set` (section 6.2); so is `discard`, and a repeat after the first removed the draft is refused `unknown_draft`. A `submit` or `resubmit` whose record was admitted names that record's id on standard error, and its author reads `axs read ID` instead of submitting again; without an id there, `axs drafts` shows whether its draft is kept, and `axs resubmit ID` settles a kept one. `axs signal` is not run again: to its sender the outcome is unknown, and the sender reads `axs receipt RECORD` for the record the signal was about (section 8). `init` and `enroll` are not run again either: `axs status --commons DIR` shows what they did, and a second `init` or `enroll` is refused (`commons_exists`, `name_taken`).

A refusal's detail says which member, which name or which record caused it, in one sentence a session can act on. When a `result` is refused `nothing_to_answer` and a cause it names is a `note`, the detail says that a note is not answered and that a reply to a note is a `note`. After exit status 3 or 4 of a `submit` or `resubmit` whose draft is kept and was read, the only correct next step is `axs resubmit ID`; the reply says so in `next`. A `drafts` or `resubmit` that cannot read a kept draft ends `draft_error`, and the draft stays; `next` names `axs discard ID` for it, and when `drafts` meets several, for the first in id order, the detail naming them all. A `drafts` that cannot read the drafts folder itself gives no `next`.

Refusal codes: `not_enrolled`, `invalid_record`, `invalid_argument`, `id_conflict`, `unknown_recipient`, `self_addressed`, `unknown_cause`, `exchange_mismatch`, `nothing_to_answer`, `nothing_to_correct`, `nothing_to_release`, `unknown_artifact`, `capacity_exhausted`, `unknown_record`, `not_a_recipient`, `not_presented`, `unknown_draft`, `unknown_participant`, `name_taken`, `artifact_too_large`, `unknown_file`, `signal_unsupported`, `signal_too_soon`, `commons_exists`.

Failure codes: `commons_unavailable`, `storage_busy`, `storage_error`, `draft_error`, `file_error`, `unsupported_platform`, and `audit_failed` from the audit alone.

| Failure code | When | `committed` |
|---|---|---|
| `commons_unavailable` | The commons or its store cannot be opened, or is not a commons of this version, a store of a later version included (section 9); also an enrollment file that lies in no commons (section 3.4). | `no` |
| `storage_busy` | The write lock was not obtained within 10 seconds (section 3.2). | `no`, except for `axs signal` when the outcome's write meets the lock after the intent is journalled: `unknown` (section 8) |
| `storage_error` | The store reported an error. | `no`, unless raised at or after a commit request: `unknown` |
| `draft_error` | A draft, or the drafts folder, could not be written or read. A draft whose file could not be written leaves nothing to submit again. One whose file was put in place but whose folder could not then be synced may stay: `axs drafts` lists it, `next` names `axs resubmit ID`, which submits it, and the draft may not survive a crash. One that could not be read stays, and `next` names `axs discard ID`. A `discard` whose file was not removed, or whose folder was not synced, ends here too, with `next` naming `axs drafts`. A `submit` given `--id` writes its draft before it checks the admitted records (section 6.1), so a repeat of an id already admitted, for example after exit status 74 on a full disk, can end here while the record is in the commons: when the draft of a `submit` given `--id` could not be written, `next` names `axs receipt ID`, which shows whether a record of that id is admitted. | `no` |
| `file_error` | A file could not be read or written, such as a fetched artifact whose bytes do not have its digest (section 6.1). | `no`, unless raised after a commit request: `unknown` |
| `unsupported_platform` | The platform or its SQLite lacks something AXS needs. | `no` |
| `audit_failed` | The audit found a defect in the commons; only `axs audit` ends this way (section 6.2). | `no` |

How `committed` is decided. It is `no` when the command requested no commit, and when a requested commit is known not to have taken effect: a `COMMIT` that meets the lock is rolled back and ends `storage_busy`, `no`, at exit status 3. It is `unknown`, at exit status 4, when a commit was requested and its effect is not known: the store reports another error at the commit request, or any error is met after a commit request. `next` then names `axs resubmit ID` when a draft is kept; names `axs read ID`, with the record's id, when the record's admission was known before the failure; and otherwise says to check with `axs status` and run the command again if it did not take effect. Two commands say otherwise: `axs signal`, whose `next` says that `status` shows a participant's signal totals, not the outcome of this signal, names `axs receipt RECORD` for the record the signal was about, and says not to repeat the signal (section 8), and `axs init` once it has begun to move its commons into place (section 6.2). After a commit request, `submit` and `resubmit` always name one of the first two, so they are recovered through `next`, not by running them again. For the other commands `status` cannot always show whether the first took effect, but running the same command again is safe: it ends in the state the first would have left. `worklist` and `receive` find the first's work done and append nothing for it, and so does `artifact put` while the file in `outgoing` is unchanged (a changed file is other bytes, stored as another artifact); `set-signal` leaves the same command set, though when it sets one it appends its event again (section 6.2); `init` and `enroll` are refused `commons_exists` or `name_taken` when the first took effect. Only `axs signal` can be neither checked nor safely repeated (section 8). `axs signal` is one instance: any failure met while it journals the outcome, after the intent was journalled, keeps its code and carries `unknown` (section 8). `commons_unavailable`, `draft_error`, `unsupported_platform` and `audit_failed` arise only before any commit request, so they are always `no`.

`committed` speaks of the store only: whether a commit the command requested took effect. After a failure that says `no`, files the command had already put in place outside the store may remain: an enrollment file, a participant's folders or wrapper (`enroll`); artifact bytes not yet registered (`artifact put`); a copy in the caller's `incoming` folder (`artifact get`); a draft (see `draft_error` above). None of them is a change of the commons' state. Running the command again is the way forward for all but the draft: `enroll` writes its files anew, with a new key; `artifact put` checks bytes already in place and reuses them; `artifact get` finds its checked copy in place and succeeds, since a file in `incoming` is never replaced.

`unsupported_platform` is produced only where the platform lacks what a commons needs (safe file operations, the rollback journal, or the strict tables of SQLite). On a platform this release supports no command produces it, so no test reaches it from outside; a unit test produces it by removing the feature.

## 11. Guarantees, and how each is checked

| # | Guarantee | Promise | Checked by |
|---|---|---|---|
| G1 | **Exact recipients.** A record appears in the worklist of each participant it names and of no other. | 1 | scenario; audit |
| G2 | **Immutable records.** The same id with the same bytes returns the original admission; the same id with other bytes is refused `id_conflict`; an admitted record's bytes never change. | 2 | scenario; audit (fingerprints) |
| G3 | **Durable before success.** `submit` reports `admitted` only after the record and its event are committed together. | 2 | scenario with a killed process; planted fault |
| G4 | **Safe resubmission.** A draft, once kept, survives any later failure until its admission is known, and no later submit replaces it: until then it can be submitted again unchanged, any number of times, with one admission. A failure before the draft is kept leaves nothing to submit again. | 3 | scenario |
| G5 | **Causes come first.** Every cause was admitted earlier and lies in the same exchange. | — | scenario; audit |
| G6 | **Answers answer.** A result follows from a request or question addressed to its author; a correction follows from a record by its author. | 4 | scenario; audit |
| G7 | **Presentation needs admission; reception needs presentation.** Per recipient, in that order. | 4 | scenario; audit |
| G8 | **A refusal changes no state.** After exit status 2 the journal head is where it was. | 5 | every refusal scenario compares the journal head |
| G9 | **Reading appends nothing.** The commands listed in section 9 leave the journal head where it was. | 5 | scenario |
| G10 | **One journal.** Every state of a record, an artifact or an enrollment that the commons reports can be rebuilt from the journal alone, except the reading times and the refusal counts, which are kept beside it, and the chain of hashes is unbroken. | 5 | audit; planted violation per derived table |
| G11 | **Bounded.** No body over 65,536 bytes, no more than 256 unreceived records per recipient, no artifact over 8 MiB; the excess is refused, never queued silently. | — | scenario |
| G12 | **A signal is only a signal.** It carries the fixed text, is journalled before and after, and changes no record's state. | — | scenario with a recording command |
| G13 | **Five endings.** Every command ends in exactly one of success (or not yet), refusal, failure, usage or output not written, with the exit status of section 10; an output not written whole never ends at exit status 0. | — | every scenario asserts the exit status |

"Scenario" means a case in `tests/scenarios/`, run through the real command against a fresh commons. "Audit" means `axs audit`, whose code for every rule is its own: from the package it imports only `canonical`, `journal` and `vocabulary`. "Planted violation" means a test that damages one thing and requires the audit to fail. "Planted fault" means a change to the code that a named scenario must fail on. "Promise" names the promise of section 1 that a guarantee serves; a dash marks a guarantee that serves none of the five alone.

## 12. Limits

| Limit | Value |
|---|---|
| Body | 65,536 bytes |
| Subject | 120 code points |
| Recipients of a record | 16 |
| Causes of a record | 16 |
| Refs of a record | 8 |
| Unreceived records per recipient | 256 |
| Artifact | 8 MiB |
| Worklist reply | 8 records by default, 64 at most |
| Read reply | 64 records |
| Bodies in one worklist or read reply | 262,144 bytes, and at least one record |
| `await`, `watch` | 600 seconds |
| Signals sent with `axs signal` to one participant | one a minute |
| Signals at admission to one participant | held back while a cue is outstanding |

There is no lifetime limit on records, events, artifacts or commands.

## 13. Not in AXS 1

Left out on purpose; each is a candidate only when use shows the need:

- Work state: tasks, claims, leases, verdicts, roles, deadlines, escalation.
- Any promise about a runtime: waking, turns, context placement, hooks.
- Defence between participants of one commons; more than one machine; a network transport.
- Retiring a participant; stopping two sessions from using one enrollment.
- Expiry or deletion of records.

## Appendix A. Command-line conventions

- The command is `axs` (also `python -m axs`). The implementation needs Python 3.11 or later and nothing outside the standard library.
- `axs version` (also `axs --version`) prints `{"ok": true, "axs": 1, "version": "…"}`.
- `axs help` lists the commands in `help` and groups common tasks under `start` and `guides`; `axs help COMMAND` gives that command's usage. `axs help artifact put` and `axs help artifact get` give the usage of each action. `--help` alone, or after any command name, gives the same reply as `axs help` with that command. Help ends with exit status 0, needs no enrollment and no commons, and appends nothing. Bare `axs` gives the same help, and only the exact option `-h` is a synonym for `--help`. For example, `ask builder -hello` is a usage error. In `ask builder -- -hello`, the text after `--` is literal, even when it is `-h` or `--help`. The topics `help agent`, `help history` and `help recover` give instructions without opening a commons. Help may include examples and steps. An unknown topic is a usage error (exit status 64).
- Options follow the command name: `axs worklist --limit 4 --enrollment FILE`. A participant command takes its enrollment from `--enrollment FILE`, else from the environment variable `AXS_ENROLLMENT`. An operator command takes `--commons DIR` except for `demo` and the default folder of `setup`. `status` and `audit` accept either. A participant command without an enrollment, or an operator command without a commons, ends with exit status 64, unless it asks for help.
- `AXS_SESSION`, when set, is the session marker of section 3.4: 1 to 128 characters of `A-Z a-z 0-9 . _ : -`; it is kept beside the journal, never in it, and is not part of any record or event.
- Output is one JSON object on standard output, UTF-8, indented by two spaces, ending in a newline. One success is not JSON: `axs read RECORD --body` writes the body's bytes alone (section 6.1). Nothing else is written to standard output. An output that cannot be written whole ends at exit status 74 (section 10). Diagnostics, if any, go to standard error and are not part of the protocol. Every `<absolute path>` in a reply is the path the program used: each is built from `--commons DIR` or the enrollment's path. Each of these is checked where the command takes it, as given and made absolute, before anything but a usage error (exit status 64) and the check of the platform (`unsupported_platform`). One that is not well-formed UTF-8 is refused before the command opens a store or creates or changes anything: `--commons DIR` with `invalid_argument`, and the enrollment's path with `not_enrolled`. Such a refusal is not logged, since no commons was found. A value of `AXS_ENROLLMENT` that the command does not use is not checked. A commons whose folder's path is not well-formed UTF-8 cannot be used through that path, `status` and `audit` included.
- Times are integers: milliseconds since 1970-01-01T00:00:00Z.
- A label is `<name>-<N>` with `N` counting the author's admitted records from 1. A command that takes `RECORD` treats an argument in the lower-case UUID form as an id and anything else as a label; what matches no record is refused `unknown_record`, except a cause, which is refused `unknown_cause` at its step (section 6.1).
- Members of a refusal or failure object other than `code` and `committed` are informative: a program may show them and must not depend on their wording.
- `axs init` replies `{"commons": {"id": UUID, "name": NAME}, "folder": "<absolute path>"}`.
- `axs enroll` replies `{"participant": NAME, "enrollment": "<absolute path>", "command": "<absolute path of bin/NAME>"}`. The wrapper is an executable shell script that sets `AXS_ENROLLMENT` and runs `axs` with the interpreter that created it, from the place where that interpreter found the package, so that it works whatever the caller's environment holds.
- `axs set-signal` replies `{"participant": NAME, "signals": true|false}`. A signal command is a JSON array of 1 to 16 strings.
- `--body-stdin` reads the body from standard input to its end. `--body-file NAME` reads `work/<caller>/outgoing/NAME`.
- In `axs read --since POSITION`, positions are journal positions; `--since 0` starts at the beginning; `next` is the position of the last record examined, or `POSITION` when none is; without filters, the last record examined is the last returned.
- `axs watch` returns at once when the caller's worklist already holds a record that has not been presented.
- A command line with a missing or contradictory part (no recipients, two bodies, no record named) ends with exit status 64. A well-formed command line with a value out of its range (`--limit 0`, `--seconds 601`, a commons name outside the pattern) is refused `invalid_argument`.
- `whoami`'s `version` is the text `axs version` prints.
- A draft is removed once its admission is known (success, duplicate included), after a refusal, and by `axs discard ID`. A `submit` or `resubmit` removes only the draft it submitted: when the file under that id no longer holds its bytes, because another command discarded it and put another draft there, it leaves that file in place. `axs drafts` therefore lists the submissions whose outcome is unresolved, and any draft whose removal did not take effect after its outcome was known, admitted or refused (section 6.1).
