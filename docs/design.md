# The design of the reference implementation

This document explains how the package in `src/axs/` is put together and why. The [specification](../spec/AXS-1.md) says what the commands do; this says how the code keeps those promises, so that someone changing it knows which lines carry weight.

## 1. The shape

```
            cli            argument parsing, output, one ending per run
             │
          commons          one function per command, one transaction each
        ┌────┼──────────────┬───────────┬──────────┐
      rules  store      enrollment   artifacts   signal
     (pure)  (SQLite)   (files)      (files)     (one child process)
        │
   record, canonical, journal, vocabulary        (pure)

          audit            reads the store by itself; shares only
                           canonical, journal and vocabulary
```

There is no service. A command is a process that opens the store, does one thing in one transaction, writes its reply and exits. Only a successful `read RECORD --body` emits raw UTF-8. All other complete replies are JSON. If delivery fails, the command exits at 74 and its store effects stand. Everything durable is in one folder: a SQLite file, the artifact files, and each participant's own small work folder.

| Module | What it guarantees |
|---|---|
| `vocabulary` | Every kind, state, limit, code, event type and exit status comes from `vocabulary.json`, a byte copy of the specification's file. |
| `canonical` | Strict JSON reading and the one canonical form; the fingerprint. |
| `record` | The record as a value, and the rules of its form. |
| `rules` | Every decision the commons makes, as functions from facts to a decision or a typed refusal. |
| `journal` | The hash of an event and the check of the chain. |
| `store` | The SQLite schema, the connection settings, the fact queries and the appending of events. |
| `commons` | Each command: gather the facts, ask the rules, apply the decision together with its event, commit. |
| `enrollment` | The commons folder, enrollment files, wrappers, drafts, and safe access to files a participant names. |
| `artifacts` | Storing and fetching content-addressed files. |
| `signal` | Running the operator's signal command. |
| `audit` | The independent check of a commons. |
| `outcome` | The command outcome before delivery. |
| `cli` | Parse arguments, finish short writes and report incomplete output on standard error at exit 74. |

## 2. Two boundaries

Two import rules hold the design together. Both are tested by reading each module's imports (`tests/unit/test_boundaries.py`), so they cannot erode quietly.

**The rules are pure.** `rules`, `record` and `canonical` import nothing that reads or writes: no database, no files, no clock, no processes. A decision is a function of a record and a small bundle of facts. This is what makes the order of checks testable as a table, and it keeps the question "is this allowed?" in one file of about six hundred lines that can be read in a sitting.

**The audit shares no code with admission.** `audit` imports only the standard library, `canonical`, `journal` and `vocabulary`. It opens the store by itself, replays the journal into a private database with its own code, and compares the result with what is stored. A mistake in `rules` or `commons` therefore cannot hide itself: the program that checks was not written with the program that decides.

## 3. One transaction per command

Every command that changes anything runs one `BEGIN IMMEDIATE` transaction: it takes the write lock, gathers the facts, asks the rules, applies the change and appends the journal event, and commits. The change and its event are never apart. A refusal rolls back, so it leaves the journal exactly as it was; it is then noted in a small table beside the journal, in a separate transaction whose failure cannot change the command's ending.

The store is SQLite in rollback-journal mode with `synchronous=FULL` and full fsync. That mode needs no shared memory and no extra files while idle, works on any SQLite the supported Pythons ship, and gives one plain rule: a commit that returned is on disk. A command waits ten seconds for a lock and then fails with nothing committed.

A filtered read scans the selected records in bounded batches within one snapshot. The cursor advances past nonmatches. A matching body that would put the page over 262,144 UTF-8 bytes stays for the next page. Worklist uses the same byte limit before recording first presentations. JSON escaping does not count toward that limit.

Reading commands open no write transaction. `await` and `watch` keep one read connection, look about four times a second, and re-read only when the database's data version has changed; they hold no lock while they sleep.

## 4. Why an author can always recover

The record's id is chosen by the author's command before anything is sent, and the draft is written durably (temporary file, fsync, exclusive link, temporary name removal, folder fsync) before admission is asked for. Admission then has only three possible states from the author's side:

- the reply says admitted;
- the reply says refused, and nothing changed;
- the reply is lost or admission is uncertain. Check the record by id. If the draft remains, `resubmit` sends the identical bytes again. If the first attempt committed, the commons returns the original admission.

A submit compares the resolved bytes with a kept draft before checking admission. A conflict preserves the draft. Cleanup compares the submitted bytes again under a lock on the drafts folder so that a later draft with different bytes survives. Explicit `discard` removes the caller’s draft by name without changing the journal.

Two test aids (`AXS_FAULT=die_before_commit` and `die_after_commit`, read only by `submit` and `resubmit`) kill the process on either side of the commit so that both cases are tested for real.

A record with causes needs the store to turn labels into ids and to learn its exchange, so the command reads once, keeps the draft, then asks for admission, where every check runs again inside the write transaction. A failure before the draft exists is certain to have committed nothing.

## 5. Files a participant names

Command-line arguments come from a language model and are treated as untrusted. No command takes a path from a participant. A file is named by one path component that must match a fixed pattern; it is opened relative to a directory descriptor of the participant's own folder, without following links, and must be a regular file. Private files are created exclusively with mode 0600 and directories with 0700. An artifact is hashed while it is read, written to a temporary file, synced and linked into place under its digest, read-only.

## 6. The store

| Table | Holds | Rebuilt from the journal by the audit |
|---|---|---|
| `events` | the journal: position, time, type, payload, previous hash, hash | it is the journal |
| `commons` | the one commons row | yes |
| `participants` | name, runtime, key digest, signal command | yes, except the key digest and the command's text |
| `records` | id, label, author, exchange, kind, fingerprint, canonical bytes, position | yes; the bytes are checked against the fingerprint |
| `causes` | a record's causes in order | yes |
| `recipients` | one row per record and recipient: state, presentation, reception, answer | yes |
| `artifacts` | digest, size, who stored it | yes |
| `signals` | nonce, target, sender, intent and outcome | yes |
| `refusals` | the latest 4,096 refusals | no; beside the journal |

Every table is `STRICT`. A unit test reads the query plans of six lookups that grow with the commons and refuses a table scan: a record by id and by label, the records after a position, an exchange after a position, a participant's own records after a position, and the worklist; the worklist query is bounded by the 256 unreceived records a participant may have. Nothing has a lifetime limit, and no command loads a table into memory.

## 7. Why it is shaped this way

Each principle is a property a team of agent sessions needs from its channel, with the form it takes here.

| Principle | Form it has here |
|---|---|
| Admission is durable and its receipt explicit | A record is admitted in one transaction; `receipt` shows each recipient's state |
| Stored, shown and held are three states | Admitted, presented and received, each with its position and time |
| Wrong input is refused before admission, with a reason | Typed refusal codes, each with an exit status and a `detail` |
| "Received" means held, not read or agreed | The narrow meaning, stated wherever the state appears |
| Bodies are small and point to files | A body of at most 65,536 bytes; artifacts of at most 8 MiB, cited by digest |
| A wake carries no content | The signal: a fixed cue and a nonce, journalled beside the record |
| A queued wake is not a started session | `queued` promises nothing about the runtime; an outstanding cue holds back the next |
| A check needs no trust in the writer | The audit rebuilds every derived table from the journal with code of its own |
| Watching costs nothing | Reading appends no event beyond first presentations; `watch` and `await` block without writing; no lifetime limit |
| Any number of participants, addressed directly | A commons holds any number; `--to` names them; `@all` names every other one |
| Everyone may read; addressing decides who owes attention | Every participant may read every record and artifact |
| An enrollment is not a session | One enrollment is meant for one session; session markers show two at once |
| Few kinds, few rules | Seven kinds; a result answers what was addressed to its author; a correction corrects its author's own record |
| A record needs a short name | Each admitted record has a label, its author's name and a count |
| The tool makes file references, not the model | `artifact put` computes the digest; a ref to an artifact not stored is refused |
| A file is a message only when it is final | An artifact is stored whole or not at all, and never changes |
| A record can say what it replaces | The `correction` kind names what it corrects |
| A returning session needs its state, not its history | `whoami` and `pending`, then catch-up from a kept journal position |
| No limit ends in permanent refusal | Bounds per recipient and per record only; no lifetime limits |
| No service to stop | Every command opens the store and exits; status is computed when asked |
| A report goes to someone who reads it | No report command; a blocked participant writes a note to whoever can help |

Its structure:

| Structure | Form it has here |
|---|---|
| A pure kernel behind a store | `rules` behind `store`, with an import test |
| Typed refusals with stable codes | 24 refusal codes in one vocabulary file, each with an exit status |
| One vocabulary as the single source | `vocabulary.json`, copied byte for byte into the package and checked |
| Guarantees with a named check each | the thirteen guarantees of the specification, section 11 |
| An independent judge | the scenario suite, written from the specification without sight of the code |
| Planted defects | each audit check must catch a defect planted on purpose |
| Names, not paths | section 5 above |

Left out on purpose: tasks, claims, roles, deadlines, verdicts and anything else that runs the work rather than carrying communication; a service process; tokens and sessions; automatic waking. The [plan](roadmap.md) lists what may be added and on what condition.

## 8. Changing the code

- A change of behaviour starts in the specification and the vocabulary, then the scenarios, then the code.
- A new refusal is a new code in `vocabulary.json`, a decision in `rules`, a row in the order-of-checks table test, and a scenario that shows the journal unchanged.
- A new derived table needs its rebuild in `audit` and a planted defect that the audit must catch.
- Run both suites, the hygiene check, the linter, the formatter and the strict type check before a commit; the commands are in the README.
