# The journal, the store and the audit

Summarises [section 9](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#9-the-journal-and-the-audit) of the specification, which is normative, and the audit of [section 6.2](https://github.com/AXS-Protocol/axs/blob/main/spec/AXS-1.md#62-for-the-operator).

## Events

Every change of state is one event, appended in the same transaction as the change. An event has a position (1, 2, 3 …), a time in milliseconds, a type, a payload, and a hash chained to the previous event's:

```
hash = SHA-256( canonical( {"position": N, "at_ms": N, "type": T, "payload": P, "previous": PREVIOUS_HASH} ) )
```

The first event's `previous` is 64 zeros. `canonical` is the JSON Canonicalization Scheme, as for records.

| Event type | Payload (exactly these members) |
|---|---|
| `commons.created` | `id`, `name`, `axs` |
| `participant.enrolled` | `name`, `runtime`, `signals` |
| `participant.signal_set` | `name`, `signals` |
| `record.admitted` | `id`, `label`, `fingerprint`, `author`, `recipients`, `exchange`, `kind`, `causes`, `refs` |
| `record.presented` | `to`, `records` (ids presented to that participant for the first time) |
| `record.received` | `by`, `records` (ids) |
| `artifact.stored` | `sha256`, `size`, `by` |
| `signal.intended` | `nonce`, `to`, `by`; and `record`, the admitted record's id, on an admission's cue only |
| `signal.outcome` | `nonce`, `outcome` |

## The first exchange

A fresh `axs setup lead builder` creates one commons and two enrollments, each with its own journal event. The folder becomes visible when the whole team is ready. For both the question and the answer, admission, first presentation by `check` and explicit receipt each add one event. That gives the [example](Start.md#try-axs-without-agents) nine events for two records. Run `axs audit --commons .axs` to verify them.

## What appends nothing

Repeating a verified setup reprints the handoffs. Repeating `check` with no new presentations leaves the journal unchanged. An entry in `due` or `waiting` alone never presents a record.

Reading appends nothing: `whoami`, `drafts`, `receipt`, `await`, `watch`, `read`, `pending`, `artifact get`, `status`, `audit`, and a worklist reply that presents nothing new. Nor does a command that changes nothing (receiving records already received, storing bytes already stored), nor `discard`. The journal grows with the work, not with the watching, and no command is refused because the journal is long.

## Kept beside the journal

Three things are kept in the store but are not events, are not derived from the journal, and are not checked by the audit:

| What | Kept | Shown by |
|---|---|---|
| Refusals | the latest 4,096: time, participant, command, code, detail; best effort | `status`: refusals by participant, and those of the last 24 hours |
| Participants left out of `--to @all` | the latest 4,096: time, participant, record, position | `status`: `skipped` per participant |
| Session markers (`AXS_SESSION`) | one row per participant and marker: first and latest position, count | `status`: `markers`, and `shared_markers` when one marker appears under two participants |

## The store's version

The store records its form. This text's form is **version 2**; version 1 lacks the rows for session markers and `@all` skips, and its journal holds no admission cue and no `release`.

- `axs init` and a fresh `axs setup` make a version-2 store.
- A command reading a version-1 store reads it as it is and writes nothing for that reason.
- The first command that writes to a version-1 store raises it to version 2 in one transaction that creates the new tables and records the version, and changes nothing else: no event is added, so the audit's position and hash are the same before and after. If that transaction fails, the store stays at version 1 and the command ends with the failure.
- A build that knows only version 1 refuses a version-2 store with `commons_unavailable`. Upgrading is one-way: keep a backup before the first write with a new build (see [Operating](Operating.md)).

## The audit

`axs audit [--commons DIR] [--artifacts]`, with code of its own (it imports from the package only `canonical`, `journal` and `vocabulary`):

1. Checks the hash chain from the first event to the last.
2. Rebuilds every derived table from the journal and compares it with the store.
3. Recomputes each record's fingerprint from its stored bytes.
4. Checks the rules of sections 4 and 5 again, every rule with code of its own.
5. Checks signals: an intent's target has a signal command; an admission's cue comes after that admission, is by its author and to one of its recipients, and no two cues share a record and a recipient; a manual intent comes at least a minute after the latest intent to the same participant, of either form.
6. With `--artifacts`, re-hashes every artifact file.

It cannot check that an admission's cue was held back while an earlier cue was outstanding, since the latest read is kept outside the journal.

```
{"ok": true, "audit": "pass", "events": N, "events_by_type": {TYPE: N…}, "records": N,
 "position": N, "hash": HEX, "artifacts_rehashed": N}
```

`events_by_type` sums to `events`; `artifacts_rehashed` is present only with `--artifacts`. A defect ends at exit status 3: `{"ok": false, "failure": {"code": "audit_failed", "committed": "no", "detail", "position": N}}`. Any participant may run the audit, and the reply is the operator's. The position and hash let an operator compare two audits, or a backup with its original.
